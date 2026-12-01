"""Ingestion script for the Constitution.

- Parses the extracted text file (data/extracted/....txt) into articles.
- Inserts source, document, version, provisions, and chunks into PostgreSQL.
- Generates embeddings via Paranine and stores them in the `chunks.embedding` column.
"""

import os, re, sys, json, hashlib
from pathlib import Path

import psycopg2
import requests

# Load env (same logic as check_paranine.py)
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
    print('ERROR: PARANINE_ env vars missing')
    sys.exit(1)

# DB connection params from .env or defaults
DB_URL = os.getenv('DATABASE_URL', 'postgresql+psycopg://legal:local_dev_password@localhost:5432/legal_rights')
# psycopg2 expects a DSN without +psycopg
# Convert to libpq style
import urllib.parse
parsed = urllib.parse.urlparse(DB_URL)
conninfo = f"host={parsed.hostname} port={parsed.port or 5432} dbname={parsed.path.lstrip('/')} user={parsed.username} password={parsed.password}"

conn = psycopg2.connect(conninfo)
cur = conn.cursor()

# 1. Ensure source exists (no unique column, so we simply insert if not already present)
source_url = "https://na.gov.pk/uploads/documents/6926e060076ed_467.pdf"
# Try to find an existing source by institution and homepage
cur.execute("SELECT id FROM legal_sources WHERE institution = %s AND homepage = %s", ("National Assembly", "https://na.gov.pk"))
row = cur.fetchone()
if row:
    source_id = row[0]
else:
    cur.execute(
        "INSERT INTO legal_sources (institution, homepage, tier) VALUES (%s, %s, %s) RETURNING id",
        ("National Assembly", "https://na.gov.pk", 0)
    )
    source_id = cur.fetchone()[0]
    conn.commit()
    print('Inserted legal_source', source_id)

# 2. Document entry for Constitution
cur.execute("SELECT id FROM documents WHERE title = %s", ("Constitution of Pakistan",))
row = cur.fetchone()
if row:
    doc_id = row[0]
else:
    cur.execute(
        "INSERT INTO documents (source_id, title, doc_type) VALUES (%s, %s, %s) RETURNING id",
        (source_id, "Constitution of Pakistan", "constitution")
    )
    doc_id = cur.fetchone()[0]
    conn.commit()
    print('Inserted document', doc_id)

# 3. Document version (raw PDF)
raw_pdf_path = Path('data/raw')
# choose the PDF file present
pdf_files = list(raw_pdf_path.glob('*.pdf'))
if not pdf_files:
    print('No PDF found in data/raw')
    sys.exit(1)
pdf_file = pdf_files[0]
# compute sha256 if not already known
with pdf_file.open('rb') as f:
    sha256 = hashlib.sha256(f.read()).hexdigest()
cur.execute("SELECT id FROM document_versions WHERE checksum = %s", (sha256,))
row = cur.fetchone()
if row:
    version_id = row[0]
else:
    cur.execute(
        "INSERT INTO document_versions (document_id, source_url, file_path, checksum, retrieved_at) VALUES (%s, %s, %s, %s, now()) RETURNING id",
        (doc_id, source_url, str(pdf_file), sha256)
    )
    version_id = cur.fetchone()[0]
    conn.commit()
    print('Inserted document_version', version_id)

# 4. Parse extracted text
# Find extracted txt file (use the one that matches PDF name)
extracted_dir = Path('data/extracted')
txt_files = list(extracted_dir.glob('*.txt'))
if not txt_files:
    print('No extracted txt files')
    sys.exit(1)
txt_path = txt_files[0]
text = txt_path.read_text(encoding='utf-8')

# Simple article detection: lines starting with optional spaces then digits (or digits+letter) followed by '.' and space
article_regex = re.compile(r'^\s*(\d+[A-Z]?)\.\s+(.*)')
current_num = None
current_lines = []
articles = []  # list of (num, text)
for line in text.splitlines():
    m = article_regex.match(line)
    if m:
        # store previous
        if current_num is not None:
            articles.append((current_num, '\n'.join(current_lines).strip()))
        current_num = m.group(1)
        current_lines = [m.group(2)]
    else:
        if current_num is not None:
            current_lines.append(line)
# add last
if current_num is not None:
    articles.append((current_num, '\n'.join(current_lines).strip()))

print(f'Parsed {len(articles)} articles')

# 5. Insert provisions and chunks
for num, art_text in articles:
    # Provision row
    cur.execute(
        "INSERT INTO provisions (document_version_id, provision_id, heading, text) VALUES (%s, %s, %s, %s) RETURNING id",
        (version_id, f'article:{num}', None, art_text)
    )
    prov_id = cur.fetchone()[0]
    # Chunk (same text for now)
    cur.execute(
        "INSERT INTO chunks (provision_id, chunk_text) VALUES (%s, %s) RETURNING id",
        (prov_id, art_text)
    )
    chunk_id = cur.fetchone()[0]
    # Store for later embedding
    # We'll embed immediately
    headers = {'Authorization': f'Bearer {API_KEY}'}
    embed_resp = requests.post(
        f"{BASE_URL}/embeddings",
        json={"model": EMB_MODEL, "input": art_text},
        headers=headers,
        timeout=30,
        verify=False,
    )
    try:
        embed_resp.raise_for_status()
        vec = embed_resp.json()['data'][0]['embedding']
        # Update chunk with vector
        cur.execute("UPDATE chunks SET embedding = %s WHERE id = %s", (vec, chunk_id))
    except Exception as e:
        print(f'Embedding failed for article {num}: {e}')
        # continue without embedding
    conn.commit()

print('Ingestion complete')
cur.close()
conn.close()
