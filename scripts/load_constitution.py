"""Load the extracted Constitution text into the PostgreSQL pgvector DB.

Steps performed:
1. Ensure a legal source entry exists for the National Assembly (the official site).
2. Create a document record for the Constitution and a corresponding document_version pointing to the raw PDF.
3. Parse the extracted text (data/extracted/<pdf>.txt) into articles using a simple regex – each line that starts with "Article" followed by a number begins a new provision.
4. Insert each provision and a single chunk containing the provision text.
5. Call the Paranine embedding endpoint (model ID from .env) for each chunk and store the vector in the `embedding` column (pgvector).

The script is safe to run multiple times – it checks for existing records by unique keys and skips duplicates.
"""

import os
import re
import json
import datetime
from pathlib import Path

import psycopg
import requests

# ---------------------------------------------------------------------------
# Configuration – read from .env (or environment)
# ---------------------------------------------------------------------------
BASE_URL = os.getenv('PARANINE_BASE_URL')
API_KEY = os.getenv('PARANINE_API_KEY')
EMB_MODEL = os.getenv('PARANINE_EMBEDDING_MODEL') or 'paranine/qwen3-embedding'

if not BASE_URL or not API_KEY:
    raise RuntimeError('PARANINE_BASE_URL and PARANINE_API_KEY must be set in .env')

# Database connection – use the same URL as .env.example
DB_URL = os.getenv('DATABASE_URL') or 'postgresql+psycopg://legal:local_dev_password@localhost:5432/legal_rights'

# ---------------------------------------------------------------------------
# Helper: simple embedding call (returns a list of float values)
# ---------------------------------------------------------------------------

def embed_text(text: str):
    headers = {'Authorization': f'Bearer {API_KEY}'}
    payload = {'model': EMB_MODEL, 'input': text}
    resp = requests.post(f"{BASE_URL}/embeddings", json=payload, headers=headers, timeout=30, verify=False)
    resp.raise_for_status()
    data = resp.json()
    # Expected format: {"data": [{"embedding": [..]}]}
    return data['data'][0]['embedding']

# ---------------------------------------------------------------------------
# Database setup – ensure tables exist (they should after migration)
# ---------------------------------------------------------------------------

conn = psycopg.connect(DB_URL)
cur = conn.cursor()

# Ensure pgvector extension (already present in the image, but safe to run)
cur.execute('CREATE EXTENSION IF NOT EXISTS vector')

# ---------------------------------------------------------------------------
# 1. Legal source entry (National Assembly)
# ---------------------------------------------------------------------------
source_institution = 'National Assembly of Pakistan'
source_homepage = 'https://na.gov.pk/'
cur.execute(
    """
    INSERT INTO legal_sources (institution, homepage, allowlist_domains, terms, tier)
    VALUES (%s, %s, %s, %s, %s)
    ON CONFLICT (institution) DO NOTHING
    RETURNING id
    """,
    (source_institution, source_homepage, ['na.gov.pk'], 'Official downloads page', 0)
)
source_id_row = cur.fetchone()
if source_id_row:
    source_id = source_id_row[0]
else:
    # fetch existing id
    cur.execute('SELECT id FROM legal_sources WHERE institution = %s', (source_institution,))
    source_id = cur.fetchone()[0]

# ---------------------------------------------------------------------------
# 2. Document and version entries for the Constitution
# ---------------------------------------------------------------------------
# Use the filename from the manifest to keep things stable
manifest_path = Path('data/manifests/downloads.csv')
if not manifest_path.exists():
    raise RuntimeError('downloads.csv not found – run ingestion first')

with manifest_path.open() as f:
    lines = [l.strip() for l in f.readlines() if l.strip()]
# Skip header
entry = None
for line in lines[1:]:
    url, filename, sha256, downloaded_at, status = line.split(',')
    if status == 'DOWNLOADED' and filename.lower().endswith('.pdf'):
        entry = {
            'url': url,
            'filename': filename,
            'sha256': sha256,
            'downloaded_at': downloaded_at,
        }
        break
if not entry:
    raise RuntimeError('No downloaded PDF entry found in manifest')

# Insert document (if not exists)
cur.execute(
    """
    INSERT INTO documents (source_id, title, year, doc_type, federal, territorial_extent, status, ingest_status)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (title) DO NOTHING
    RETURNING id
    """,
    (source_id, 'Constitution of the Islamic Republic of Pakistan', 1973, 'constitution', True, 'federal', 'active', 'downloaded')
)
row = cur.fetchone()
if row:
    document_id = row[0]
else:
    cur.execute('SELECT id FROM documents WHERE title = %s', ('Constitution of the Islamic Republic of Pakistan',))
    document_id = cur.fetchone()[0]

# Insert document_version
cur.execute(
    """
    INSERT INTO document_versions (document_id, source_url, publication_date, effective_period, retrieved_at, checksum, file_path, status)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (checksum) DO NOTHING
    RETURNING id
    """,
    (
        document_id,
        entry['url'],
        None,
        None,
        entry['downloaded_at'],
        entry['sha256'],
        f"data/raw/{entry['filename']}",
        'downloaded'
    )
)
row = cur.fetchone()
if row:
    version_id = row[0]
else:
    cur.execute('SELECT id FROM document_versions WHERE checksum = %s', (entry['sha256'],))
    version_id = cur.fetchone()[0]

# ---------------------------------------------------------------------------
# 3. Ensure the chunks table has an embedding column of correct dimension
# ---------------------------------------------------------------------------
# The dimension is known from the embedding model (4096) – create column if missing
cur.execute("""SELECT column_name FROM information_schema.columns WHERE table_name='chunks' AND column_name='embedding'""")
if not cur.fetchone():
    cur.execute('ALTER TABLE chunks ADD COLUMN embedding vector(4096)')

# ---------------------------------------------------------------------------
# 4. Parse extracted text into articles and load provisions/chunks
# ---------------------------------------------------------------------------
extracted_path = Path('data/extracted')
# Find the txt file that matches the PDF name (same stem)
txt_file = None
for p in extracted_path.iterdir():
    if p.suffix.lower() == '.txt' and p.stem in entry['filename']:
        txt_file = p
        break
if not txt_file:
    raise RuntimeError('Extracted txt file not found for the PDF')

text = txt_file.read_text(encoding='utf-8')

# Simple split: each line that starts with "Article" (case‑insensitive) begins a new provision.
article_regex = re.compile(r'^(Article\s+\d+[\w\-]*)', re.IGNORECASE)
provisions = []
current_title = None
current_lines = []
for line in text.splitlines():
    m = article_regex.match(line.strip())
    if m:
        # save previous provision
        if current_title:
            provisions.append((current_title, '\n'.join(current_lines).strip()))
        current_title = m.group(1).strip()
        current_lines = [line]
    else:
        if current_title:
            current_lines.append(line)
# add last provision
if current_title:
    provisions.append((current_title, '\n'.join(current_lines).strip()))

print(f'Parsed {len(provisions)} provisions from the Constitution')

# Insert each provision and its chunk
for title, provision_text in provisions:
    # Insert provision (skip if already exists for this version and title)
    cur.execute(
        """
        INSERT INTO provisions (document_version_id, provision_id, heading, text, extraction_confidence)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (document_version_id, provision_id) DO NOTHING
        RETURNING id
        """,
        (version_id, title.lower().replace(' ', '_'), title, provision_text, 1.0)
    )
    prov_row = cur.fetchone()
    if prov_row:
        provision_id = prov_row[0]
    else:
        # fetch existing id
        cur.execute('SELECT id FROM provisions WHERE document_version_id = %s AND provision_id = %s',
                    (version_id, title.lower().replace(' ', '_')))
        provision_id = cur.fetchone()[0]
    # Insert chunk (one chunk per provision for now)
    cur.execute(
        """
        INSERT INTO chunks (provision_id, chunk_text, page_start, page_end)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (provision_id) DO NOTHING
        RETURNING id, chunk_text
        """,
        (provision_id, provision_text, None, None)
    )
    chunk_row = cur.fetchone()
    if chunk_row:
        chunk_id, chunk_text = chunk_row
        # Compute embedding and update the row
        vec = embed_text(chunk_text)
        cur.execute('UPDATE chunks SET embedding = %s WHERE id = %s', (vec, chunk_id))

# Commit all changes
conn.commit()
print('Loading complete – provisions and embeddings stored in the DB.')

cur.close()
conn.close()
