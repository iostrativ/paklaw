"""FastAPI retrieval layer for legal provisions.

Endpoints:
- GET /search?q=... : lexical + vector search.
  * Calls Paranine embedding service to embed the query text.
  * Returns up to 10 provisions with their chunk text and similarity score.
"""

import os
from typing import List, Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import psycopg2
import requests
import urllib.parse
from .answer import router as answer_router

app = FastAPI()

# Allow CORS for the frontend (any origin for development)
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(answer_router)
# Include answer endpoint router

# Load env (same pattern as other scripts)
from pathlib import Path
env_path = Path('.env')
if env_path.exists():
    try:
        from dotenv import load_dotenv
        load_dotenv(dotenv_path=env_path)
    except Exception:
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if '=' in line:
                k, v = line.split('=', 1)
                os.environ[k.strip()] = v.strip()

BASE_URL = os.getenv('PARANINE_BASE_URL')
API_KEY = os.getenv('PARANINE_API_KEY')
EMB_MODEL = os.getenv('PARANINE_EMBEDDING_MODEL') or 'paranine/qwen3-embedding'

DB_URL = os.getenv('DATABASE_URL', 'postgresql+psycopg://legal:local_dev_password@localhost:5432/legal_rights')
parsed = urllib.parse.urlparse(DB_URL)
conninfo = (
    f"host={parsed.hostname} "
    f"port={parsed.port or 5432} "
    f"dbname={parsed.path.lstrip('/')} "
    f"user={parsed.username} "
    f"password={parsed.password}"
)

# Simple DB connection (one per request for simplicity)
def get_db_conn():
    return psycopg2.connect(conninfo)

class ProvisionResult(BaseModel):
    provision_id: str
    heading: Optional[str]
    text: str
    chunk_text: str
    similarity: float

@app.get("/search", response_model=List[ProvisionResult])
def search(q: str):
    # 1. Embed the query using Paranine
    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    payload = {"model": EMB_MODEL, "input": q}
    try:
        resp = requests.post(f"{BASE_URL}/embeddings", json=payload, headers=headers, timeout=30, verify=False)
        resp.raise_for_status()
        query_vec = resp.json()["data"][0]["embedding"]
        # Truncate to 2000 dimensions to match reduced embeddings
        query_vec = query_vec[:2000]
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Embedding service error: {e}")

    # 2. Query DB for top matches using pgvector cosine distance
    sql = """
        SELECT p.provision_id, p.heading, p.text, c.chunk_text,
               1 - (c.embedding_reduced <=> %s::vector) AS similarity  -- cosine similarity conversion
        FROM provisions p
        JOIN chunks c ON p.id = c.provision_id
        JOIN document_versions dv ON dv.id = p.document_version_id
        JOIN documents d ON d.id = dv.document_id
        WHERE COALESCE(d.ingest_status, '') <> 'SOURCE_REVIEW_REQUIRED'
        ORDER BY c.embedding_reduced <=> %s::vector
        LIMIT 10;
    """
    try:
        conn = get_db_conn()
        cur = conn.cursor()
        cur.execute(sql, (query_vec, query_vec))
        rows = cur.fetchall()
        cur.close()
        conn.close()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {e}")

    results = []
    for provision_id, heading, text, chunk_text, similarity in rows:
        results.append(ProvisionResult(
            provision_id=provision_id,
            heading=heading,
            text=text,
            chunk_text=chunk_text,
            similarity=similarity,
        ))
    return results
