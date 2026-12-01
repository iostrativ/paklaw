'''Create a reduced‑dimension embedding column (first 2000 dims) and index it.

pgvector ivfflat / hnsw indexes support at most 2000 dimensions. The original embeddings are 4096‑dim, so we store a truncated copy (dims 1‑2000) in a new column and index that column for similarity search.
''' 

import os, sys
from pathlib import Path
import psycopg2
import urllib.parse

# Load .env (same as other scripts)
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
    print('DB connection error:', e)
    sys.exit(1)

cur = conn.cursor()

# 1. Add column if it doesn't exist
try:
    cur.execute("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embedding_reduced vector(2000)")
    conn.commit()
    print('Added column embedding_reduced (if not present).')
except Exception as e:
    print('Failed to add column:', e)
    conn.rollback()

# 2. Populate reduced vectors for rows where we have an embedding and reduced column is NULL
# pgvector allows slicing: embedding[1:2000]
try:
    cur.execute(
        """
        UPDATE chunks
        SET embedding_reduced = embedding[1:2000]
        WHERE embedding IS NOT NULL AND embedding_reduced IS NULL;
        """
    )
    updated = cur.rowcount
    conn.commit()
    print(f'Populated reduced vectors for {updated} rows.')
except Exception as e:
    print('Failed to populate reduced vectors:', e)
    conn.rollback()

# 3. Create ivfflat index on the reduced column (cosine distance)
index_sql = """
CREATE INDEX IF NOT EXISTS idx_chunks_embedding_reduced_cosine
ON chunks USING ivfflat (embedding_reduced vector_cosine_ops)
WITH (lists = 100);
"""

try:
    cur.execute(index_sql)
    conn.commit()
    print('Index on embedding_reduced created (or already existed).')
except Exception as e:
    print('Failed to create index:', e)
    conn.rollback()

cur.close()
conn.close()
