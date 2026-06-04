-- 1. Activate the pgvector extension within the PostgreSQL engine
CREATE EXTENSION IF NOT EXISTS vector;

-- 2. Create the parent Notebook Workspace tracking layer
CREATE TABLE IF NOT EXISTS notebooks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title VARCHAR(255) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 3. Create the Document Source tracking layer (Relationally pinned to a Notebook)
CREATE TABLE IF NOT EXISTS notebook_documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    notebook_id UUID REFERENCES notebooks(id) ON DELETE CASCADE,
    file_name VARCHAR(255) NOT NULL,
    file_size_bytes INT,
    uploaded_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 4. Create the Core Semantic Matrix table for NotebookLM Retrieval
CREATE TABLE IF NOT EXISTS notebook_knowledge_chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    notebook_id UUID REFERENCES notebooks(id) ON DELETE CASCADE,
    document_id UUID REFERENCES notebook_documents(id) ON DELETE CASCADE,
    page_number INT NOT NULL,
    raw_text_content TEXT NOT NULL,
    -- 768 dimensions explicitly maps the native vector format of nomic-embed-text
    embedding VECTOR(768),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- 5. Inject an HNSW index to make semantic vector matching blindingly fast
CREATE INDEX IF NOT EXISTS hnsw_notebook_chunks_embedding_idx 
ON notebook_knowledge_chunks USING hnsw (embedding vector_cosine_ops);

-- 6. Create the Chat History table to store multi-turn conversations per notebook
CREATE TABLE IF NOT EXISTS notebook_chats (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    notebook_id UUID REFERENCES notebooks(id) ON DELETE CASCADE,
    sender VARCHAR(50) NOT NULL, -- 'user' or 'ai'
    message TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);