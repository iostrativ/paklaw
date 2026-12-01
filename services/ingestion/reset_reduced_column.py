'''Reset the embedding_reduced column to proper vector type.'''
import os, sys, urllib.parse
from pathlib import Path
import psycopg2

# Load env
env_path = Path('.env')
if env_path.exists():
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=env_path)

DB_URL = os.getenv('DATABASE_URL', 'postgresql+psycopg://legal:local_dev_password@localhost:5432/legal_rights')
parsed = urllib.parse.urlparse(DB_URL)
conninfo = (
    f"host={parsed.hostname} "
    f"port={parsed.port or 5432} "
    f"dbname={parsed.path.lstrip('/')} "
    f"user={parsed.username} "
    f"password={parsed.password}"
)

conn = psycopg2.connect(conninfo)
cur = conn.cursor()
# Drop if exists
cur.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS embedding_reduced")
# Add correct type
cur.execute("ALTER TABLE chunks ADD COLUMN embedding_reduced vector(2000)")
conn.commit()
print('Reset embedding_reduced column.')
cur.close()
conn.close()
