import os
import json
import shutil
import uuid
import psycopg2
import requests
from fastapi import FastAPI, UploadFile, File, HTTPException, status
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel
from app.tasks import process_document_pipeline

app = FastAPI(title="Stateful Local NotebookLM API Gateway", version="2.0.0")

# Structural Configurations
DB_PASSWORD = os.getenv("POSTGRES_PASSWORD", "postgres")
DB_HOST = os.getenv("DB_HOST", "sandbox_postgres")
OLLAMA_EMBED_URL = os.getenv("OLLAMA_URL", "http://sandbox_ollama:11434/api/embeddings")
OLLAMA_GENERATE_URL = os.getenv("OLLAMA_GEN_URL", "http://sandbox_ollama:11434/api/generate")
UPLOAD_DIR = "/tmp/notebook_storage"
UI_DIR = "/workspace/app/ui"

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(UI_DIR, exist_ok=True)

def get_db_connection():
    return psycopg2.connect(
        dbname="task_management_db", user="postgres", password=DB_PASSWORD, host=DB_HOST, port="5432"
    )

class NotebookCreate(BaseModel):
    title: str

class QueryRequest(BaseModel):
    user_question: str

# --- CORE API ENDPOINTS ---

@app.get("/", response_class=HTMLResponse)
def read_root():
    index_path = os.path.join(UI_DIR, "index.html")
    with open(index_path, "r") as f:
        return f.read()


@app.get("/api/v1/notebooks")
def list_all_notebooks():
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT id, title, created_at FROM notebooks ORDER BY created_at DESC;")
        rows = cursor.fetchall()
        return [{"notebook_id": row[0], "title": row[1], "created_at": str(row[2])} for row in rows]
    finally:
        cursor.close()
        conn.close()


@app.post("/api/v1/notebooks", status_code=status.HTTP_201_CREATED)
def create_notebook(payload: NotebookCreate):
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        notebook_id = str(uuid.uuid4())
        cursor.execute("INSERT INTO notebooks (id, title) VALUES (%s, %s);", (notebook_id, payload.title.strip()))
        conn.commit()
        return {"notebook_id": notebook_id, "title": payload.title, "status": "Workspace Initialized"}
    finally:
        cursor.close()
        conn.close()


@app.delete("/api/v1/notebooks/{notebook_id}")
def delete_notebook(notebook_id: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM notebooks WHERE id = %s;", (notebook_id,))
        conn.commit()
        return {"status": "Success"}
    finally:
        cursor.close()
        conn.close()


# NEW FEATURE: RETRIEVE SOURCE FILES FOR A SPECIFIC NOTEBOOK
@app.get("/api/v1/notebooks/{notebook_id}/documents")
def list_notebook_documents(notebook_id: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT id, file_name, file_size_bytes FROM notebook_documents WHERE notebook_id = %s ORDER BY uploaded_at ASC;", (notebook_id,))
        rows = cursor.fetchall()
        return [{"document_id": row[0], "file_name": row[1], "size": row[2]} for row in rows]
    finally:
        cursor.close()
        conn.close()


# NEW FEATURE: RETRIEVE HISTORIC CHATS FOR A SPECIFIC NOTEBOOK
@app.get("/api/v1/notebooks/{notebook_id}/chats")
def list_notebook_chats(notebook_id: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT sender, message FROM notebook_chats WHERE notebook_id = %s ORDER BY created_at ASC;", (notebook_id,))
        rows = cursor.fetchall()
        return [{"sender": row[0], "message": row[1]} for row in rows]
    finally:
        cursor.close()
        conn.close()


@app.post("/api/v1/notebooks/{notebook_id}/upload", status_code=status.HTTP_202_ACCEPTED)
async def upload_document_to_notebook(notebook_id: str, file: UploadFile = File(...)):
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        document_id = str(uuid.uuid4())
        safe_file_name = f"{document_id}_{file.filename}"
        local_saved_path = os.path.join(UPLOAD_DIR, safe_file_name)

        with open(local_saved_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        cursor.execute(
            "INSERT INTO notebook_documents (id, notebook_id, file_name, file_size_bytes) VALUES (%s, %s, %s, %s);",
            (document_id, notebook_id, file.filename, os.path.getsize(local_saved_path))
        )
        conn.commit()

        process_document_pipeline.delay(notebook_id, document_id, local_saved_path)
        return {"document_id": document_id, "status": "Accepted into Processing Queue"}
    finally:
        cursor.close()
        conn.close()


# 👇 CORE FEATURE: STREAMING RETRIEVAL-AUGMENTED GENERATION ENDPOINT
@app.post("/api/v1/notebooks/{notebook_id}/query/stream")
def query_notebook_knowledge_base_stream(notebook_id: str, payload: QueryRequest):
    """Executes vector match lookups and returns an active Server-Sent Event text token stream."""
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # 1. Log the user prompt permanently to PostgreSQL chat history
        cursor.execute("INSERT INTO notebook_chats (notebook_id, sender, message) VALUES (%s, 'user', %s);", (notebook_id, payload.user_question))
        conn.commit()

        # 2. Vectorize prompt locally
        embed_response = requests.post(OLLAMA_EMBED_URL, json={"model": "nomic-embed-text", "prompt": payload.user_question})
        embed_response.raise_for_status()
        query_vector = embed_response.json().get("embedding")

        # 3. Vector Match Search
        cursor.execute(
            """
            SELECT chunk.raw_text_content, chunk.page_number, doc.file_name 
            FROM notebook_knowledge_chunks chunk
            JOIN notebook_documents doc ON chunk.document_id = doc.id
            WHERE chunk.notebook_id = %s
            ORDER BY chunk.embedding <=> %s::vector LIMIT 4;
            """, (notebook_id, query_vector)
        )
        matched_rows = cursor.fetchall()

        if not matched_rows:
            # Inline fallback generator if notebook is completely empty
            async def empty_generator():
                yield "data: No reference source documents exist in this partition workspace yet. Please upload files.\n\n"
            return StreamingResponse(empty_generator(), media_type="text/event-stream")

        # 4. Context Extraction
        context_accumulator = ""
        for row in matched_rows:
            context_accumulator += f"\n[SOURCE FILE: {row[2]} | PAGE: {row[1]}]\n\" {row[0]} \"\n"

        system_instructions = (
            "You are a secure, source-grounded research assistant. Answer the User Query based ONLY on the "
            "verified Source Documents provided below.\n\n"
            "Strict Constraints:\n"
            "1. Grounding: Do not use outside training knowledge. If the answer cannot be found in the texts, "
            "say 'I cannot find the answer in the uploaded documents.'\n"
            "2. Citations: Every statement you make must end with an explicit bracketed citation pointing "
            "to the file name and page number provided in the source block (e.g., [Document_Name.pdf, Page 4]).\n\n"
            f"--- \nSOURCE DOCUMENTS:\n{context_accumulator}\n"
            f"--- \nUSER QUERY: {payload.user_question}\n\nASSISTANT ANSWER:"
        )

        # 5. Connect to Ollama with stream=True enabled
        ollama_payload = {"model": "llama3", "prompt": system_instructions, "stream": True}
        
        # 6. Define our SSE Text Chunk yield generator
        def token_stream_generator():
            ai_complete_response_accumulator = ""
            
            with requests.post(OLLAMA_GENERATE_URL, json=ollama_payload, stream=True) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if line:
                        decoded_json = json.loads(line.decode("utf-8"))
                        token_snippet = decoded_json.get("response", "")
                        ai_complete_response_accumulator += token_snippet
                        
                        # Pack token inside standard Server-Sent Event (SSE) format
                        yield f"data: {json.dumps({'token': token_snippet})}\n\n"
            
            # Write complete accumulated generation response to chat history once stream completes
            db_write_conn = get_db_connection()
            db_write_cursor = db_write_conn.cursor()
            db_write_cursor.execute("INSERT INTO notebook_chats (notebook_id, sender, message) VALUES (%s, 'ai', %s);", (notebook_id, ai_complete_response_accumulator))
            db_write_conn.commit()
            db_write_cursor.close()
            db_write_conn.close()

        return StreamingResponse(token_stream_generator(), media_type="text/event-stream")

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        cursor.close()
        conn.close()