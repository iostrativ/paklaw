'''Create a pgvector index for chunk embeddings.

This script connects to the PostgreSQL database (using the same .env config as other scripts) and creates an IVFFLAT index on the `chunks.embedding` column using cosine distance.
If the index already exists, the command is a no‑op.
''' 

import os, sys
from pathlib import Path
import psycopg2
import urllib.parse

# Load .env (same logic as other ingestion scripts)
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

DB_URL = os.getenv('DATABASE_URL', 'postgresql+psycopg://legal:local_dev_password@localhost:5432/legal_rights')
# Convert to libpq DSN for psycopg2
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

# Create IVFFLAT index using cosine distance (vector_cosine_ops). Adjust lists as needed.
index_sql = """
CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw
ON chunks USING hnsw (embedding vector_cosine_ops);
"""

try:
    cur.execute(index_sql)
    conn.commit()
    print('Vector index created (or already existed).')
except Exception as e:
    print('Failed to create index:', e)
    conn.rollback()

cur.close()
conn.close()
