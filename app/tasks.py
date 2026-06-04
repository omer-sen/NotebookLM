import os
import requests
import psycopg2
from pypdf import PdfReader
from app.cel import celery_app

DB_PASSWORD = os.getenv("POSTGRES_PASSWORD", "postgres")
DB_HOST = os.getenv("DB_HOST", "sandbox_postgres")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://sandbox_ollama:11434/api/embeddings")

def get_db_connection():
    """Returns a fresh connection to the PostgreSQL vector database."""
    return psycopg2.connect(
        dbname="task_management_db",
        user="postgres",
        password=DB_PASSWORD,
        host=DB_HOST,
        port="5432"  # Internal Docker network port
    )

def recursive_character_splitter(text, chunk_size=800, chunk_overlap=100):
    """
    Splits long strings by natural structural boundaries (paragraphs, lines, words)
    while enforcing size constraints and overlap safety nets.
    """
    chunks = []
    # Start splitting primarily by paragraphs
    paragraphs = text.split("\n\n")
    current_chunk = ""

    for paragraph in paragraphs:
        if len(current_chunk) + len(paragraph) <= chunk_size:
            current_chunk += paragraph + "\n\n"
        else:
            if current_chunk:
                chunks.append(current_chunk.strip())
            # Handle edge case where a single paragraph is larger than the maximum chunk size
            if len(paragraph) > chunk_size:
                words = paragraph.split(" ")
                sub_chunk = ""
                for word in words:
                    if len(sub_chunk) + len(word) <= chunk_size:
                        sub_chunk += word + " "
                    else:
                        chunks.append(sub_chunk.strip())
                        # Retain overlap from previous chunk
                        sub_chunk = sub_chunk[-chunk_overlap:] + word + " " if chunk_overlap < len(sub_chunk) else word + " "
                current_chunk = sub_chunk
            else:
                current_chunk = paragraph + "\n\n"
                
    if current_chunk:
        chunks.append(current_chunk.strip())
    return chunks

@celery_app.task(name="app.tasks.process_document_pipeline")
def process_document_pipeline(notebook_id, document_id, file_path):
    """
    The Core Asynchronous Worker Task:
    1. Opens PDF and extracts text page-by-page.
    2. Chunks text using recursive structural splitter.
    3. Requests 768-D embeddings from local Ollama container.
    4. Commits text chunks, metadata markers, and vectors to PostgreSQL.
    """
    if not os.path.exists(file_path):
        return f"Error: Target file {file_path} not found on shared container drive."

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # Step 1: Open the PDF and cycle through pages explicitly
        reader = PdfReader(file_path)
        total_chunks_processed = 0

        for page_idx, page in enumerate(reader.pages):
            page_number = page_idx + 1  # Standardize human index starting at page 1
            raw_text = page.extract_text()
            
            if not raw_text or not raw_text.strip():
                continue  # Skip image-only or empty pages safely

            # Step 2: Slice the single page text into semantic subdivisions
            text_chunks = recursive_character_splitter(raw_text, chunk_size=800, chunk_overlap=100)

            for chunk in text_chunks:
                # Step 3: Call local Ollama container for embedding matrix generation
                response = requests.post(
                    OLLAMA_URL,
                    json={
                        "model": "nomic-embed-text",
                        "prompt": chunk
                    }
                )
                response.raise_for_status()
                embedding_vector = response.json().get("embedding")

                if not embedding_vector:
                    continue

                # Step 4: Write metadata tracking envelope and vector directly into PostgreSQL
                cursor.execute(
                    """
                    INSERT INTO notebook_knowledge_chunks 
                    (notebook_id, document_id, page_number, raw_text_content, embedding)
                    VALUES (%s, %s, %s, %s, %s);
                    """,
                    (notebook_id, document_id, page_number, chunk, embedding_vector)
                )
                total_chunks_processed += 1

        # Commit everything to disk once file iteration completes cleanly
        conn.commit()
        return f"Success: Digested file into {total_chunks_processed} metadata-pined vector arrays."

    except Exception as e:
        conn.rollback()
        raise e
    finally:
        cursor.close()
        conn.close()