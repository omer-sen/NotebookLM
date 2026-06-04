# Local NotebookLM: Isolated Multi-Tenant Streaming RAG Cluster

A production-grade, secure, fully offline alternative to Google NotebookLM. This architecture leverages a multi-container Docker cluster to partition document processing and semantic search workflows locally on your machine. 

By isolating CPU-bound text extraction and GPU/CPU vectorization from network-bound HTTP serving, the system provides high scalability, strict tenant data privacy boundaries, and ultra-low latency real-time token streaming with inline verification markers.

## 🏗️ Architectural Topology & Component Mapping

The ecosystem is decoupled into five specialized, single-responsibility services connected over an isolated Docker virtual bridge network:

1. **FastAPI Application Gateway (`sandbox_fastapi`)**: Manages stateless client connections, serves the unified single-page responsive dashboard, orchestrates workspace lifecycles, and opens persistent data pipes using Server-Sent Events (SSE).
2. **Celery Worker Pool (`sandbox_celery_worker`)**: An independent background processor that consumes CPU-intensive tasks from the broker. Handles raw PDF binary reading, paragraph structural segmentation, and vector generation pipeline synchronization.
3. **Redis Message Broker (`sandbox_redis`)**: A high-throughput, in-memory data store acting as the system’s distributed transport mailbox layer, safely managing serialization lines.
4. **PostgreSQL with `pgvector` (`sandbox_postgres`)**: The relational database storage engine. Stores notebook states, document lineage maps, and persistent dialogue logs. Utilizes high-dimensional spatial indexing (HNSW) for lightning-fast Cosine Distance (`<=>`) lookups.
5. **Ollama LLM Server (`sandbox_ollama`)**: The localized AI execution runtime. Exposes offline REST entrypoints for generating 768-D matrices via `nomic-embed-text` and processing conversational text generation via `llama3`.

## 🔒 Perfect Workspace Isolation & Data Governance

To prevent data bleeding between different research notebooks, this system implements a strict normalized relational data schema enforced by Foreign Key constraints and cascading constraints (`ON DELETE CASCADE`):

* **Tenant Segregation**: All vector chunks are pinned simultaneously to a `notebook_id` and a `document_id`. The application gateway structures its semantic retrieval lookups with a strict `WHERE chunk.notebook_id = %s` filter. The database engine filters out irrelevant vectors before executing cosine distance math, guaranteeing cross-workspace confidentiality.
* **Deterministic Lineage & Citations**: Instead of relying on the LLM's attention block or imagination to provide citations—which breaks under context compression—the backend architecture intercepts database matches. It streams verified source file definitions and page coordinates as a metadata header to the client browser before the LLM narrative payload begins.

## 🚀 Quickstart: Local Cluster Deployment

### Prerequisites
* Docker & Docker Compose V2 installed on your host machine.
* A minimum of 8GB of free RAM allocated to your Docker Desktop daemon to handle local LLM inference efficiently.

### 1. Provision Your Environment File
Duplicate the public configuration template and initialize your tracking secrets:
```bash
cp .env.example .env
```

(Open .env and alter POSTGRES_PASSWORD to your preferred secure string)

### 2. Orchestrate and Compile the Containers
Boot up the complete 5-container network bridge cluster in detached background mode:
```bash
docker compose up -d --build
```

### 3. Initialize Local AI Weights
Download the specific embedding and generation models into your active local Ollama layer:
```bash
docker exec -it sandbox_ollama ollama pull nomic-embed-text
docker exec -it sandbox_ollama ollama pull llama3
```

### 4. Verify System Health
Verify that the database initialized your schemas perfectly:
```bash
docker exec -it sandbox_postgres psql -U postgres -d task_management_db -c "\dt"
```