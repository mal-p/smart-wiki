from bs4 import BeautifulSoup
from datetime import datetime
from pathlib import Path
import os
import psycopg
import re
import requests

#from docling.chunking import HierarchicalChunker
from docling.chunking import HybridChunker
from docling.document_converter import DocumentConverter

from utils.tokenizer import OpenAITokenizerWrapper

def scrape_all_links(url: str) -> list[str]:
    """
    Scrape the given URL to get all page URLs contained in anchor tags.
    
    Args:
        url: The URL of the MediaWiki page to scrape (typically a Special:AllPages page)
        
    Returns:
        A list of URLs to wiki pages
    """
    
    try:
        response = requests.get(url)
        response.raise_for_status()  # Raise an exception for HTTP errors
        
        soup = BeautifulSoup(response.text, 'html.parser')
        
        content_div = soup.find('div', {'id': 'mw-content-text'})
        
        if not content_div:
            # Fallback to searching all anchors if the content div isn't found
            anchors = soup.find_all('a')
        else:
            anchors = content_div.find_all('a')
        
        # Extract URLs, filter out non-wiki page links
        page_urls = []
        base_url = url.split('/index.php')[0]
        
        for anchor in anchors:
            href = anchor.get('href')
            if href and '/index.php/' in href and not any(x in href for x in ['Special:', 'File:', 'User:', 'Talk:']):
                # Handle relative and absolute URLs
                if href.startswith('/'):
                    full_url = f"{base_url}{href}"
                else:
                    full_url = href
                page_urls.append(full_url)
        
        # Remove duplicates while preserving order
        unique_urls = []
        for url in page_urls:
            if url not in unique_urls:
                unique_urls.append(url)
                
        return unique_urls
        
    except Exception as e:
        print(f"Error scraping URLs: {e}")
        return []


def download_and_process_one_wiki_page(url: str, output_dir: str = "pre_processed_html") -> str:
    """
    Download the HTML content from the given URL and process it.
    
    Args:
        url: The URL of the HTML page to download and process.
        output_dir: Directory to save processed HTML files.
        
    Returns:
        The absolute file path of the processed HTML on the local system.
    """
    output_apadn = Path(output_dir)

    if not os.path.exists(output_apadn):
        raise FileNotFoundError(f"The directory '{output_apadn}' does not exist.")

    if not os.access(output_apadn, os.W_OK):
        raise PermissionError(f"The directory '{output_apadn}' is not writable.")
    
    # Extract the filename from the URL as everything after the last '/'
    # This if fragile.
    filename = url.split('/')[-1]
    output_apafn = Path(f"{output_dir}/{filename}.html")
    
    try:
        response = requests.get(url)
        response.raise_for_status()  # Raise an exception for HTTP errors

        soup = BeautifulSoup(response.text, 'html.parser')

        # Process the HTML content.

        # Remove mediawiki specific elements which generate unwanted chunks.
        #
        print_footer = soup.find('div', class_='printfooter')
        if print_footer:
            print_footer.decompose()
        
        site_sub = soup.find('div', id='siteSub')
        if site_sub:
            site_sub.decompose()
        
        mw_jump = soup.find('div', class_='mw-jump')
        if mw_jump:
            mw_jump.decompose()

        # Many page edits have used the mediawiki formatting ":TEXT" as a quick way to indent TEXT.
        # This generates <dl><dd>TEXT</dd></dl> elements which are ignored by Docling.
        #
        for dd in soup.find_all('dd'):
            # Create a new paragraph element with the same content
            p = soup.new_tag('p')
            p.string = dd.get_text()
            dd.replace_with(p)
        
        # Remove all <dl> tags
        for dl in soup.find_all('dl'):
            dl.unwrap()
        
        # Find all anchor tags and replace them with the link text followed by the URL in parentheses. e.g.
        #   <a rel="nofollow" class="external text" href="https://www.google.com/">Google Home Page</a>
        #   "<pre>Google Home Page (Link https://www.google.com/)</pre>"
        for a in soup.find_all('a', href=True):
            link_text = a.get_text(strip=True)
            href = a['href']

            # Skip internal links
            if href.startswith('#'):
                continue

            replacement_text = ""
            # A redirect from another page.
            if re.search(r"^/", href) and re.search(r"&redirect=no", href):
                replacement_text = ""
            else:
                replacement_text = f"{link_text} (Link - {href})"
            
            # Create a new pre element with the same content (ignored by Docling)
            pre = soup.new_tag('pre')
            pre.string = replacement_text
            a.replace_with(pre)
        
        response_text = str(soup)

        with open(output_apafn, 'w', encoding='utf-8') as file:
            file.write(response_text)
        
        os.chmod(output_apafn, 0o644)
        
        return output_apafn
    except Exception as e:
        print(f"Error downloading HTML: {e}")
        return ""


def extract_last_modified_date(footer_text: str) -> int | None:
    """
    Extract the last modified date from the footer text and convert to epoch seconds.
    
    Example text: 'This page was last modified on 16 January 2025, at 11:21'
    """
    # Regular expression to match the date pattern
    pattern = r'last modified on (\d{1,2} \w+ \d{4}), at (\d{1,2}):(\d{2})'
    match = re.search(pattern, footer_text)
    
    if not match:
        return None
    
    # Extract date and time components
    date_str = match.group(1)
    hour_str = match.group(2)
    minute_str = match.group(3)
    
    # Combine date and time
    datetime_str = f"{date_str} {hour_str}:{minute_str}"
    
    try:
        # Parse datetime string (locale-dependent)
        dt = datetime.strptime(datetime_str, "%d %B %Y %H:%M")
        # Convert to epoch seconds
        epoch_seconds = int(dt.timestamp())
        return epoch_seconds
    except ValueError as e:
        print(f"Error parsing date: {e}")
        return None


def should_keep_chunk(chunk: dict, view_filtered_chunks: bool = False) -> bool:
    """
    Determine if a chunk should be kept based on filtering rules.
    
    Args:
        chunk: Dictionary containing 'text' and 'metadata' with 'headings' key
        view_filtered_chunks: If True, print details about filtered chunks for debugging
    
    Returns:
        True if the chunk should be kept, False if it should be filtered out
    """
    # Text-based filters
    text_filters = [
        # Add text filters here if needed
    ]
    
    # Heading-based filters
    heading_filters = [
        "Navigation menu.",
    ]

    # Final heading filter
    final_heading_filters = [
        "Contents.",
    ]
    
    # Check text filters
    for filter_text in text_filters:
        if filter_text in chunk["text"]:
            if view_filtered_chunks:
                print(f"Filtered out chunk containing '{filter_text}':\n{chunk['text']}\n")
            return False
    
    # Check heading filters if headings exist
    if chunk["metadata"]["headings"] is not None:
        for filter_text in heading_filters:
            if filter_text in chunk["metadata"]["headings"]:
                if view_filtered_chunks:
                    print(f"Filtered out chunk with heading: {chunk['metadata']['headings']}\n")
                return False
            
        # Check final heading filters
        for filter_text in final_heading_filters:
            if chunk["metadata"]["headings"].endswith(filter_text):
                if view_filtered_chunks:
                    print(f"Filtered out chunk with final heading: {chunk['metadata']['headings']}\n")
                return False
    
    return True


def chunk_web_page(file: str, url: str) -> tuple[list[dict], int | None]:
    """
    Chunk a web page and return the chunks.
    
    Args:
        file: The file path of the web page to chunk.
        url: The URL of the original web page before processing.
        
    Returns:
        A tuple containing:
          - list of processed and filtered chunks
          - last modified date in epoch seconds (or None if not found)
    """
    # Validate input file exists
    if not os.path.exists(file):
        print(f"Error: File {file} does not exist")
        return [], None
    
    # Download and extract a single HTML document.
    converter = DocumentConverter()
    result = converter.convert(file)
    
    # Use OpenAI tiktoken tokenizer to calculate counts and hope they're not too far away from Ollama tokenizer.
    tokenizer = OpenAITokenizerWrapper()
    num_tokens = 2048

    # Apply hybrid chunking strategy
    #
    # Error messages such as the following may be safely ignored:
    #     Token indices sequence length is longer than the specified maximum sequence length for this model (605 > 512).
    #     Running this sequence through the model will result in indexing errors
    #
    # https://docling-project.github.io/docling/faq/#hybridchunker-triggers-warning-token-indices-sequence-length-is-longer-than-the-specified-maximum-sequence-length-for-this-model
    chunker = HybridChunker(
        tokenizer=tokenizer,
        max_tokens=num_tokens,
        merge_peers=True,
    )
    
    try:
        # Use the chunker to process the document
        chunk_iter = chunker.chunk(dl_doc=result.document)
    except Exception as e:
        print(f"Error chunking document: {e}")
        return [], None
    
    # chunk_iter = chunker.chunk(dl_doc=result.document)
    chunks = list(chunk_iter)
    
    processed_chunks = [
        {
            "text": chunk.text,
            "metadata": {
                "url": url,
                "headings": '. '.join(heading.rstrip('.') for heading in chunk.meta.headings) + '.' if chunk.meta.headings else None
            },
        }
        for chunk in chunks
    ]

    # Assume footer text is the last chunk and contains the last modified date.
    footer_text = processed_chunks[-1]["text"]
    last_modified_epoch = extract_last_modified_date(footer_text)

    # Filter unwanted content
    filtered_chunks = [chunk for chunk in processed_chunks if should_keep_chunk(chunk)]

    if last_modified_epoch:
        for chunk in filtered_chunks:
            chunk["metadata"]["last_modified"] = last_modified_epoch

    return filtered_chunks, last_modified_epoch


def setup_database(conn: psycopg.Connection, chunks_table_name: str = "wiki"):
    """
    Set up the database by creating the necessary extensions and table.

    Args:
        conn: Psycopg connection object.
        chunks_table_name: Name of the chunks DB table.
    """
    # https://github.com/timescale/pgai/blob/main/docs/vectorizer-quick-start.md
    pgvector = """CREATE EXTENSION IF NOT EXISTS vector"""
    pgai = """CREATE EXTENSION IF NOT EXISTS ai CASCADE"""
    pgvectorscale = """CREATE EXTENSION IF NOT EXISTS vectorscale CASCADE"""
    table = f"""CREATE TABLE IF NOT EXISTS {chunks_table_name}
                (
                    id SERIAL PRIMARY KEY,
                    url TEXT,
                    headings TEXT,
                    contents TEXT,
                    last_modified TIMESTAMPTZ
                );"""
    # https://github.com/timescale/pgai/blob/main/docs/vectorizer/api-reference.md
    #
    # See also:
    #   SELECT * FROM ai.vectorizer_status;
    #   SELECT ai.vectorizer_queue_pending(1);         -- View queued items for vectorizer id=1
    #   SELECT ai.drop_vectorizer(1, drop_all=>true);  -- Drop a vectorizer and all associated table.
    vectorizer = f"""SELECT ai.create_vectorizer(
        '{chunks_table_name}'::regclass,
        loading => ai.loading_column('contents'),
        embedding => ai.embedding_ollama('nomic-embed-text', 768),
        chunking => ai.chunking_character_text_splitter(2048, 0),                  -- 2048 = (512 tokens * 4 chars)
        formatting => ai.formatting_python_template('headings: $headings $chunk'),
        destination => ai.destination_table('{chunks_table_name}_embedding')       -- Creates e.g. table 'wiki_embidding_store'
    );"""
    # View other timescale ai functions:
    #   SELECT routine_name 
    #   FROM information_schema.routines 
    #   WHERE routine_type='FUNCTION' 
    #     AND specific_schema='ai'
    #     AND routine_name LIKE 'chunk%';
    #
    # Query function signature:
    #   \df ai.chunking_character_text_splitter
    #

    try:
        with conn.cursor() as cursor:
            # Install extensions
            cursor.execute(pgvector)
            cursor.execute(pgai)
            cursor.execute(pgvectorscale)
            conn.commit()
            
            # Create table
            cursor.execute(table)
            conn.commit()
            
            # Check if vectorizer already exists to avoid duplicate creation
            cursor.execute(f"SELECT id FROM ai.vectorizer_status WHERE source_table = 'public.{chunks_table_name}'")
            existing_vectorizer = cursor.fetchone()
            
            if existing_vectorizer:
                print(f"Vectorizer for '{chunks_table_name}' table already exists with ID {existing_vectorizer[0]}")
            else:
                # Create vectorizer
                try:
                    cursor.execute(vectorizer)
                    conn.commit()
                    # Verify creation
                    cursor.execute(f"SELECT id FROM ai.vectorizer_status WHERE source_table = 'public.{chunks_table_name}'")
                    result = cursor.fetchone()
                    if result:
                        print(f"Vectorizer created successfully with ID: {result[0]}")
                    else:
                        print("Vectorizer creation didn't return an error but no vectorizer was found")

                except Exception as e:
                    print(f"Error creating vectorizer: {e}")
                    conn.rollback()
    
    except Exception as e:
        print(f"Database setup error: {e}")
        conn.rollback()


def insert_chunks_into_db(conn: psycopg.Connection, chunks_table_name: str, chunks: list, last_modified_epoch: int | None):
    """
    Insert chunks into the database.
    
    Args:
        conn: Psycopg connection object.
        chunks_table_name: Name of the chunks DB table.
        chunks: List of chunks to insert.
        last_modified_epoch: Last modified date in epoch seconds.
    """
    if not chunks:
        print("No chunks to insert")
        return
    
    if last_modified_epoch is None:
        last_modified_epoch = 0
    
    try:
        with conn.cursor() as cur:
            for chunk in chunks:
                cur.execute(
                    f"INSERT INTO {chunks_table_name} (url, headings, contents, last_modified) VALUES (%s, %s, %s, to_timestamp(%s));",
                    (chunk["metadata"]["url"], chunk["metadata"]["headings"], chunk["text"], last_modified_epoch)
                )
            
            conn.commit()
            # print(f"Successfully inserted {len(chunks)} chunks into {chunks_table_name}")
    except Exception as e:
        conn.rollback()
        print(f"Error inserting chunks into database: {e}")


def main():
    # Trial insertion on development machine yielded ~9.25 seconds per chunk.
    INSERT_INTO_DB = True
    chunks_db_table_name = "wiki"
    wiki_index_url = "http://internal.wiki.acme.com/index.php/Special:AllPages"

    sitemap_urls = scrape_all_links(wiki_index_url)
    if not sitemap_urls:
        print("No URLs retrieved.")
        return

    if INSERT_INTO_DB:
        dsn = "postgres://postgres:postgres@db:5432/postgres"
        conn = psycopg.connect(dsn)
        setup_database(conn)

    total_urls = len(sitemap_urls)

    for i, url in enumerate(sitemap_urls):
        print("\n---------------------------------------------------------------")
        print(f"Processing URL {i+1}/{total_urls}: {url}")
        print("---------------------------------------------------------------")
        processed_page_apafn = download_and_process_one_wiki_page(url)

        filtered_chunks, last_modified_epoch = chunk_web_page(processed_page_apafn, url)
        
        print(f"Filtered chunks: {len(filtered_chunks)}")
        if last_modified_epoch:
            human_readable_date = datetime.fromtimestamp(last_modified_epoch).strftime('%Y-%m-%d %H:%M:%S')
            print(f"Last modified: {human_readable_date}")
        print("---------------------------------------------------------------")
        
        # Debug individual chunks
        #for i, chunk in enumerate(filtered_chunks):
        #    print(f"Chunk {i+1}: {chunk['metadata']['headings']}\n")
        #    print(f"{chunk['text']}")
        #    print("---------------------------------------------------------------")
        
        if INSERT_INTO_DB:
            insert_chunks_into_db(conn, chunks_db_table_name, filtered_chunks, last_modified_epoch)

    if INSERT_INTO_DB:
        conn.close()
    
    print("All chunks inserted into DB.")
    print("""View status with:
        ---------------------------------------------------------
        docker exec -it smart_wiki-db-1 psql
            SELECT * FROM ai.vectorizer_status;
            SELECT url FROM wiki GROUP BY url ORDER by url DESC LIMIT 10;
        
        ---------------------------------------------------------
        docker compose logs -f vectorizer-worker
        """)


if __name__ == "__main__":
    main()
