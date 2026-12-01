'''Retry embedding for chunks that have NULL embedding vectors.

This script:
1. Loads environment variables (PARANINE_BASE_URL, PARANINE_API_KEY, PARANINE_EMBEDDING_MODEL, DATABASE_URL).
2. Connects to the PostgreSQL/pgvector database.
3. Selects all chunks where `embedding` is NULL.
4. Calls the Paranine embedding endpoint for each chunk's `chunk_text` with simple retry logic (up to 5 attempts, exponential back‑off).
5. Updates the `chunks.embedding` column with the returned 4096‑dim vector.
6. Prints a small summary.
''' 

import os, sys, time, json
from pathlib import Path

import psycopg2
import requests

# ---------------------------------------------------------------------------
# Load .env (same logic as other scripts)
# ---------------------------------------------------------------------------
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

if not BASE_URL or not API_KEY:
    print('ERROR: PARANINE environment variables missing')
    sys.exit(1)

# ---------------------------------------------------------------------------
# Database connection
# ---------------------------------------------------------------------------
DB_URL = os.getenv('DATABASE_URL', 'postgresql+psycopg://legal:local_dev_password@localhost:5432/legal_rights')
# Convert to libpq DSN (psycopg2 expects this format)
import urllib.parse
parsed = urllib.parse.urlparse(DB_URL)
conninfo = (
    f"host={parsed.hostname} "
    f"port={parsed.port or 5432} "
    f"dbname={parsed.path.lstrip('/')} "
    f"user={parsed.username} "
    f"password={parsed.password}"
)

try:
    conn = psycopg2.connect(conninfo)
except Exception as e:
    print('Failed to connect to DB:', e)
    sys.exit(1)

cur = conn.cursor()

# ---------------------------------------------------------------------------
# Fetch chunks needing embeddings
# ---------------------------------------------------------------------------
cur.execute("SELECT id, chunk_text FROM chunks WHERE embedding IS NULL")
rows = cur.fetchall()
if not rows:
    print('No chunks without embeddings – nothing to do.')
    cur.close()
    conn.close()
    sys.exit(0)

print(f'Found {len(rows)} chunks missing embeddings')

# ---------------------------------------------------------------------------
# Helper to embed a single piece of text with retries
# ---------------------------------------------------------------------------
headers = {'Authorization': f'Bearer {API_KEY}', 'Content-Type': 'application/json'}

def embed_text(text: str, max_attempts: int = 5):
    payload = {"model": EMB_MODEL, "input": text}
    attempt = 0
    backoff = 2
    while attempt < max_attempts:
        try:
            resp = requests.post(f"{BASE_URL}/embeddings", json=payload, headers=headers, timeout=30, verify=False)
            resp.raise_for_status()
            data = resp.json()
            # Paranine returns {"data": [{"embedding": [...]}]}
            vec = data['data'][0]['embedding']
            return vec
        except Exception as e:
            attempt += 1
            if attempt >= max_attempts:
                print(f'Embedding failed after {attempt} attempts: {e}')
                return None
            # simple exponential backoff
            time.sleep(backoff)
            backoff *= 2

# ---------------------------------------------------------------------------
# Process each chunk
# ---------------------------------------------------------------------------
success = 0
failed = 0
for chunk_id, chunk_text in rows:
    vec = embed_text(chunk_text)
    if vec is None:
        failed += 1
        continue
    try:
        cur.execute("UPDATE chunks SET embedding = %s WHERE id = %s", (vec, chunk_id))
        conn.commit()
        success += 1
    except Exception as e:
        print(f'Failed to write embedding for chunk {chunk_id}: {e}')
        conn.rollback()
        failed += 1

print('\nEmbedding retry summary:')
print(f'  Processed: {len(rows)}')
print(f'  Successful embeddings: {success}')
print(f'  Failed embeddings: {failed}')

cur.close()
conn.close()
