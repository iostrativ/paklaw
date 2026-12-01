'''Ingest Tier 1 statutes (other than the Constitution).

For each PDF already present in `data/raw/` (excluding the Constitution PDF), the script:
1. Computes its SHA‑256 and creates a `document_versions` entry.
2. Extracts the corresponding plain‑text file from `data/extracted/` (expects a .txt with the same stem).
3. Parses the text into articles using the same simple regex as the Constitution script.
4. Inserts provisions and chunks into the DB.
5. Generates embeddings for each chunk (truncated to 2000 dims) and stores them in `chunks.embedding_reduced`.

This provides a quick way to bulk‑load the remaining statutes listed in the plan.
''' 

import os, sys, hashlib, re, json, urllib.parse
from pathlib import Path
import psycopg2, requests

# Load env (same as other scripts)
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

conn = psycopg2.connect(conninfo)
cur = conn.cursor()

# Helper to ensure a legal source exists (use generic source for all Tier 1 laws)
source_url = "https://pakistancode.gov.pk/"
cur.execute("SELECT id FROM legal_sources WHERE institution = %s AND homepage = %s", ("Pakistan Code", source_url))
row = cur.fetchone()
if row:
    source_id = row[0]
else:
    cur.execute("INSERT INTO legal_sources (institution, homepage, tier) VALUES (%s, %s, %s) RETURNING id", ("Pakistan Code", source_url, 1))
    source_id = cur.fetchone()[0]
    conn.commit()
    print('Inserted generic legal_source', source_id)

raw_dir = Path('data/raw')
extracted_dir = Path('data/extracted')

for pdf_path in raw_dir.iterdir():
    if pdf_path.suffix.lower() != '.pdf':
        continue
    if 'constitution' in pdf_path.name.lower():
        continue  # skip the Constitution (already ingested)
    # Compute SHA256
    with pdf_path.open('rb') as f:
        sha256 = hashlib.sha256(f.read()).hexdigest()
    # Document entry
    title = pdf_path.stem.replace('_', ' ')
    cur.execute("SELECT id FROM documents WHERE title = %s", (title,))
    doc_row = cur.fetchone()
    if doc_row:
        doc_id = doc_row[0]
    else:
        cur.execute("INSERT INTO documents (source_id, title, doc_type) VALUES (%s, %s, %s) RETURNING id", (source_id, title, 'statute'))
        doc_id = cur.fetchone()[0]
        conn.commit()
        print('Inserted document', doc_id, title)
    # Document version
    cur.execute("SELECT id FROM document_versions WHERE checksum = %s", (sha256,))
    ver_row = cur.fetchone()
    if ver_row:
        version_id = ver_row[0]
    else:
        cur.execute(
            "INSERT INTO document_versions (document_id, source_url, file_path, checksum, retrieved_at) VALUES (%s, %s, %s, %s, now()) RETURNING id",
            (doc_id, f"{source_url}{pdf_path.name}", str(pdf_path), sha256),
        )
        version_id = cur.fetchone()[0]
        conn.commit()
        print('Inserted document_version', version_id)
    # Find extracted text
    txt_path = extracted_dir / f"{pdf_path.stem}.txt"
    if not txt_path.exists():
        print(f'No extracted text for {pdf_path.name}; skipping.')
        continue
    text = txt_path.read_text(encoding='utf-8')
    # Simple article detection (same as Constitution script)
    article_regex = re.compile(r'^\s*(\d+[A-Z]?)\.\s+(.*)')
    current_num = None
    current_lines = []
    articles = []
    for line in text.splitlines():
        m = article_regex.match(line)
        if m:
            if current_num is not None:
                articles.append((current_num, '\n'.join(current_lines).strip()))
            current_num = m.group(1)
            current_lines = [m.group(2)]
        else:
            if current_num is not None:
                current_lines.append(line)
    if current_num is not None:
        articles.append((current_num, '\n'.join(current_lines).strip()))
    print(f'Parsed {len(articles)} articles for {title}')
    # Insert provisions, chunks and embeddings
    for num, art_text in articles:
        cur.execute(
            "INSERT INTO provisions (document_version_id, provision_id, heading, text) VALUES (%s, %s, %s, %s) RETURNING id",
            (version_id, f'article:{num}', None, art_text)
        )
        prov_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO chunks (provision_id, chunk_text) VALUES (%s, %s) RETURNING id",
            (prov_id, art_text)
        )
        chunk_id = cur.fetchone()[0]
        # Embed
        headers = {'Authorization': f'Bearer {API_KEY}'}
        payload = {"model": EMB_MODEL, "input": art_text}
        try:
            resp = requests.post(f"{BASE_URL}/embeddings", json=payload, headers=headers, timeout=30, verify=False)
            resp.raise_for_status()
            vec = resp.json()['data'][0]['embedding'][:2000]
            cur.execute("UPDATE chunks SET embedding_reduced = %s::vector WHERE id = %s", (vec, chunk_id))
        except Exception as e:
            print(f'Embedding failed for {title} article {num}: {e}')
        conn.commit()

cur.close()
conn.close()
print('Tier 1 ingestion complete')
