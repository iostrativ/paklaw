'''Populate the embedding_reduced column by truncating the first 2000 dimensions of each 4096‑dim embedding.

This script:
1. Ensures the `embedding_reduced` column exists (vector(2000)).
2. Selects rows where `embedding` is not NULL and `embedding_reduced` is NULL.
3. For each row, fetches the full embedding, slices the Python list to the first 2000 elements, and writes it back.
''' 

import os, sys
from pathlib import Path
import psycopg2
import urllib.parse

# Load env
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

# Ensure column exists
try:
    cur.execute("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embedding_reduced vector(2000)")
    conn.commit()
except Exception as e:
    print('Add column error:', e)
    conn.rollback()

# Fetch rows needing reduction
cur.execute("SELECT id, embedding FROM chunks WHERE embedding IS NOT NULL AND embedding_reduced IS NULL")
rows = cur.fetchall()
print(f'Rows to populate reduced embedding: {len(rows)}')

updated = 0
for row_id, embedding in rows:
    # embedding is stored as a JSON‑style string like "[0.01,0.02,...]"
    try:
        import json
        vec = json.loads(embedding)
    except Exception as e:
        print(f'Failed to parse embedding for row {row_id}: {e}')
        continue
    # Truncate to first 2000 dimensions and build PG vector literal string
    reduced = vec[:2000]
    vec_str = '[' + ','.join(str(v) for v in reduced) + ']'
    try:
        cur.execute("UPDATE chunks SET embedding_reduced = %s::vector WHERE id = %s", (vec_str, row_id))
        updated += 1
    except Exception as e:
        print(f'Failed to update row {row_id}: {e}')
        conn.rollback()
        continue

conn.commit()
print(f'Updated {updated} rows with reduced embeddings.')

cur.close()
conn.close()
