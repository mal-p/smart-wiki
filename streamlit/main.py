import boto3
from botocore.exceptions import ClientError
import psycopg
import random
import streamlit as st
import time

def init_db(dsn: str, chunks_table_name: str = "wiki", embedding_table_name: str = "wiki_embedding_store") -> psycopg.Connection | None:
    """Initialize database connection.

    Args:
        dsn: Data Source Name for PostgreSQL connection.
        chunks_table_name: Name of the chunks DB table.
        embedding_table_name: Name of the embedding DB table.

    Returns:
        Psycopg connection object or None if database tables are missing.
    """
    try:
        conn = psycopg.connect(dsn)

        with conn.cursor() as cursor:
            cursor.execute("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = %s);", (embedding_table_name,))
            exists = cursor.fetchone()[0]
            if not exists:
                raise Exception(f"Table '{embedding_table_name}' does not exist.")
            
            cursor.execute("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = %s);", (chunks_table_name,))
            exists = cursor.fetchone()[0]
            if not exists:
                raise Exception(f"Table '{chunks_table_name}' does not exist.")
        
    except Exception as e:
        st.error(f"Error validating database structure: {e}")
        if conn:
            conn.close()
        return None
    
    return conn


def get_context(conn: psycopg.Connection, user_query: str,
                num_results: int = 3,
                chunks_table_name: str = "wiki",
                embedding_table_name: str = "wiki_embedding_store",
                embed_model: str = "nomic-embed-text") -> list:
    """Search the local database for relevant context.

    Args:
        conn: Database connection object.
        user_query: User question.
        num_results: Number of results to return.
        chunks_table_name: Name of the chunks DB table.
        embedding_table_name: Name of the embedding DB table.
        embed_model: Embedding model name.

    Returns:
        list: Context objects containing text chunk and metadata. Empty on error.
    """
    if not isinstance(num_results, int) or num_results < 1 or num_results > 5:
        print("Context results must be an integer between 1 and 5.")
        num_results = 3

    # This query uses a local Ollama instance (in a Docker container)
    #  to generate vector embeddings.
    context_sql = f"""
        WITH closest_matches AS (
            SELECT chunk, id
            FROM {embedding_table_name}
            ORDER BY embedding <=> ai.ollama_embed('{embed_model}', %s)
            LIMIT {num_results}
        )
        SELECT
            {chunks_table_name}.contents            AS text,
            {chunks_table_name}.headings,
            {chunks_table_name}.last_modified,
            {chunks_table_name}.url
        FROM closest_matches
            JOIN {chunks_table_name} ON closest_matches.id = {chunks_table_name}.id;
        """
    try:
        with conn.cursor() as cursor:
            cursor.execute(context_sql, (user_query,))
            results = cursor.fetchall()
            if not results:
                raise Exception("No relevant results found in the knowledge base.")
    except psycopg.DatabaseError as e:
        st.error(f"Database error retrieving context: {e}")
        results = []
    except Exception as e:
        st.error(f"Unexpected error retrieving context: {e}")
        results = []        
    
    contexts = []

    for row in results:
        # Extract text and metadata. Indices to match SQL query ordering.
        text = row[0]
        headings = row[1]
        last_modified = row[2]
        url = row[3]

        contexts.append({
            'text': text,
            'headings': headings,
            'last_modified': last_modified,
            'url': url
        })
    
    return contexts


def merge_contexts(contexts: list) -> str:
    """Merge multiple context objects into a single string.

    Args:
        contexts: List of context objects.

    Returns:
        str: Merged context string. Empty when list length zero.
    """
    merged_context = ""
    for context in contexts:
        text = context['text']
        headings = context['headings']

        merged_context += f"Title: {headings}\n{text}\n\n"
    return merged_context.strip()


def get_chat_response(client: boto3.client, messages: list, context: str) -> str:
    """Get streaming response from Amazon Bedrock LLM with rate limiting.

    Args:
        client: Boto3 Service client instance.
        messages: Chat history elements with shape: {"role": "user", "content": [{"text": "..."}, ...]}
        context: Retrieved context from database.

    Returns:
        str: Model response.
    """
    # Check rate limit before making API call
    current_time = time.time()
    
    # Reset counter if time window has passed
    if current_time - st.session_state.api_last_reset_time > st.session_state.api_rate_window_seconds:
        st.session_state.api_last_reset_time = current_time
        st.session_state.api_call_count = 0
        
    # Check if rate limit exceeded
    if st.session_state.api_call_count >= st.session_state.api_call_limit:
        remaining_time = int(st.session_state.api_rate_window_seconds - 
                          (current_time - st.session_state.api_last_reset_time))
        
        rate_limit_msg = f"Rate limit reached. Please wait {remaining_time} seconds before trying again."
        st.write(rate_limit_msg)
        return rate_limit_msg
    
    # Increment API call counter
    st.session_state.api_call_count += 1
    
    # Update the rate limit display in sidebar
    if "rate_limit_text" in st.session_state and "rate_limit_progress" in st.session_state:
        st.session_state.rate_limit_text.text(f"Calls made: {st.session_state.api_call_count}/{st.session_state.api_call_limit}")
        st.session_state.rate_limit_progress.progress(min(1.0, st.session_state.api_call_count / st.session_state.api_call_limit))

    # Cross-region inference models listed by running `bedrock_client.list_inference_profiles()`
    #   https://docs.aws.amazon.com/bedrock/latest/userguide/inference-prereq.html
    #   https://aws.amazon.com/blogs/machine-learning/getting-started-with-cross-region-inference-in-amazon-bedrock/

    model_id = "us.anthropic.claude-opus-4-1-20250805-v1:0"

    system_prompt = f"""You are a helpful assistant that answers questions based on the provided context.
    Use only the information from the context to answer questions. If you're unsure or the context
    doesn't contain the relevant information, say so.
    
    Context:
    {context}
    """
    try:
        # Debug print
        print("Invoke Bedrock model")
        print(f"Messages length: {len(messages)}")
        for message in messages:
            print(f"Message role: {message['role']}, content: {message['content'][0]['text'][:50]}...")
        
        # Send message to the model
        streaming_response = client.converse_stream(
            modelId=model_id,
            system=[{"text": system_prompt}],
            messages=messages,
            inferenceConfig={"maxTokens": 1024, "temperature": 0.5, "topP": 0.9},
        )

        # Transform the response for Streamlit consumption
        def response_generator():
            full_response = ""
            for chunk in streaming_response["stream"]:
                if "contentBlockDelta" in chunk:
                    text = chunk["contentBlockDelta"]["delta"]["text"]
                    full_response += text
                    yield text
            return full_response
        
        # Use the transformed generator with write_stream
        response_text = st.write_stream(response_generator())
        return response_text

    except (ClientError, Exception) as e:
        print(f"Error: Can't invoke '{model_id}'. Reason: {e}")
        return "I'm having trouble processing your request right now."


def main():
    """Main function to run the Streamlit app.

    Access:
        streamlit run main.py --browser.gatherUsageStats false
    """
    #
    # Initialise database connection
    #
    dsn = "postgres://postgres:postgres@db:5432/postgres"
    conn = init_db(dsn)
    if conn is None:
        st.error("Failed to connect to the database.")
        st.stop()
        return

    #
    # Initialise LLM
    #
    client = boto3.client("bedrock-runtime", region_name="us-east-1")

    #
    # Initialise Streamlit app and session state for chat history.
    #
    st.set_page_config(page_title="Smart Wiki", page_icon="content/images/icon-512.png", initial_sidebar_state="auto")

    if "messages" not in st.session_state:
        st.session_state.messages = []

    # Rate limiting parameters.
    if "api_last_reset_time" not in st.session_state:
        st.session_state.api_last_reset_time = time.time()
    if "api_call_count" not in st.session_state:
        st.session_state.api_call_count = 0
    if "api_call_limit" not in st.session_state:
        st.session_state.api_call_limit = 5  # Max 5 API calls
    if "api_rate_window_seconds" not in st.session_state:
        st.session_state.api_rate_window_seconds = 900  # Per 15 minute window

    #
    # HTML
    #

    # Custom CSS
    with open("content/styles/custom.css") as f:
        custom_css = f.read()
    st.markdown(f"""
        <style>
        {custom_css}
        </style>
    """, unsafe_allow_html=True)

    #
    # Sidebar
    #
    # Branding from content directory
    st.sidebar.image("content/images/dummy_company_logo.png", width=120)

    # Rate limit status
    st.sidebar.subheader("API Rate Limit")
    st.session_state.rate_limit_text = st.sidebar.text(f"Calls made: {st.session_state.api_call_count}/{st.session_state.api_call_limit}")
    st.session_state.rate_limit_progress = st.sidebar.progress(min(1.0, st.session_state.api_call_count / st.session_state.api_call_limit))

    # Example questions
    example_questions = [
        "How do I configure my VPN connection for remote access?",
        "What format does the coding standard prescribe for Bash variable names?",
        "How would I support a customer using Chrome Remote Desktop?",
        "What is the process for reporting a technical issue with my work computer?",
        "What steps should I follow to deploy a new application on the company server?"
    ]
    
    st.sidebar.subheader("Example Questions")
    if "selected_examples" not in st.session_state:
        st.session_state.selected_examples = random.sample(example_questions, 3)
    
    for question in st.session_state.selected_examples:
        if st.sidebar.button(question, key=f"example_{question}"):
            # This will be picked up by the chat input section below
            st.session_state.example_clicked = question
            
    # Knowledge cutoff date at the bottom of the sidebar
    st.sidebar.markdown("<div class='sidebar-version'>Version 0.1<br>Knowledge cutoff date: July 25th 2025</div>", unsafe_allow_html=True)

    
    #
    # Main content div
    #
    # Logo and title
    col1, col2 = st.columns([1, 7])
    with col1:
        # Wrap the image in a div with the logo-container class for alignment
        st.markdown('<div class="logo-container">', unsafe_allow_html=True)
        st.image("content/images/dummy_company_logo.png", width=48)
        st.markdown('</div>', unsafe_allow_html=True)
    with col2:
        st.title("Smart-Wiki")

    # Chat messages
    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            for c in message["content"]:
                # We only support text content
                st.markdown(c["text"])

    # Always display the chat input
    chat_input = st.chat_input("Ask a question of the Lucid knowledge base:")
    
    # Check if we have an example that was clicked or user input
    example_clicked = st.session_state.pop("example_clicked", None)
    prompt = example_clicked or chat_input
    
    if prompt:
        # Display user message
        with st.chat_message("user"):
            st.markdown(prompt)

        # Add user message to chat history
        # https://boto3.amazonaws.com/v1/documentation/api/latest/reference/services/bedrock-runtime/client/converse_stream.html
        st.session_state.messages.append(
            {
                "role": "user",
                "content": [{"text": prompt}],
            }
        )

        # Get relevant context
        with st.status("Searching wiki ...", expanded=False) as status:
            context_chunks = get_context(conn, prompt, 5)
            if not context_chunks:
                st.error("No relevant context found.")
                return
            llm_context = merge_contexts(context_chunks)
            
            st.write("Relevant sections:")
            for chunk in context_chunks:
                text = chunk['text']
                headings = chunk['headings']
                last_modified = chunk['last_modified']
                url = chunk['url']

                last_modified = last_modified.strftime("%Y-%m-%d")

                # Display each context chunk together with metadata.
                st.markdown(
                    f"""
                    <div class="search-result">
                        <details>
                            <summary>{url}</summary>
                            <div class="metadata">{headings}</div>
                            <div class="metadata">Last Updated: {last_modified}</div>
                            <div style="margin-top: 8px;">{text}</div>
                        </details>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

        # Display assistant response.
        with st.chat_message("assistant"):
            # Get model response with streaming
            response = get_chat_response(client, st.session_state.messages, llm_context)

        # Add assistant response to chat history.
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": [{"text": response}],
            }
        )


if __name__ == "__main__":
    main()
