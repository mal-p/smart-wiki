# Smart Wiki

A simple Retrieval-Augmented Generation (RAG) application for internal [MediaWiki][1] content that provides an AI-powered search and chat interface.

![](screencast.gif)


## Architecture
- **Data Ingestion**: Scrapes MediaWiki pages, processes HTML, and chunks content using [Docling][3].
- **Vector Database**: Stores content with vector embeddings in PostgreSQL + pgvector using [pgai][2].
- **Embedding Generation**: Locally hosted [Ollama][4] with `nomic-embed-text` model.
- **User Interface**: [Streamlit][7] web application.
- **LLM Integration**: [AWS Bedrock][6].


## Installation
### Prerequisites
- Docker and Docker Compose.
- AWS account with Bedrock access.
- 20GB free disk space for Docker images.
- Internal MediaWiki instance.


#### 1. AWS Credentials
Create a `credentials` file at the project root. Add AWS keys that have access to (cross-region) Bedrock models:
```
[default]
aws_access_key_id=YOUR_ACCESS_KEY
aws_secret_access_key=YOUR_SECRET_KEY
region=us-east-1
```

#### 2. Build Docker Images and Start Services
```bash
docker compose build
docker compose up -d
```

#### 3. Install pgai in the Database
Manually [install][5] the pgai vectorizor:
```bash
docker exec -it smart_wiki-vectorizer-worker-1 /bin/bash
python -m pgai install -d postgres://postgres:postgres@db:5432/postgres
```

#### 4. Configure MediaWiki Scraping
Locate the `Special:AllPages` URL for your MediaWiki instance (containing an alphabetical index of all pages for a given namespace).  
Edit `docling/main.py` and update the following line:
```python
wiki_index_url = "http://internal.wiki.acme.com/index.php/Special:AllPages"
```

#### 5. Run the Content Scraper
```bash
docker exec -it smart_wiki-python-docling-1 /bin/bash
python3 main.py
```

#### 6. Monitor Embedding Generation
```bash
docker exec -it smart_wiki-db-1 psql
SELECT * FROM ai.vectorizer_status;
```


## Access the Application
Once data ingestion is complete, visit [http://127.0.0.1](http://127.0.0.1).


## Deployment
Make any required changes to the included systemd service file. Then:
```bash
sudo cp smart-wiki.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now smart-wiki
```


## License
This project is licensed under the MIT License.


[1]: <https://www.mediawiki.org/wiki/MediaWiki> "MediaWiki"
[2]: <https://github.com/timescale/pgai> "GitHub - timescale/pgai"
[3]: <https://docling-project.github.io/docling/> "Docling"
[4]: <https://ollama.com/library/nomic-embed-text> "Ollama - nomic-embed-text"
[5]: <https://github.com/timescale/pgai/blob/main/docs/vectorizer-quick-start.md> "Vectorizer quick start"
[6]: <https://aws.amazon.com/bedrock/> "Amazon Bedrock"
[7]: <https://docs.streamlit.io/> "Streamlit documentation"
