-- 001_create_tables.sql
-- Basic tables required for Phase 2 (legal source metadata, documents, versions, provisions, chunks)

CREATE TABLE IF NOT EXISTS legal_sources (
    id SERIAL PRIMARY KEY,
    institution TEXT NOT NULL,
    homepage TEXT,
    allowlist_domains TEXT[],
    terms TEXT,
    tier INTEGER NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS documents (
    id SERIAL PRIMARY KEY,
    source_id INTEGER REFERENCES legal_sources(id),
    title TEXT NOT NULL,
    year INTEGER,
    doc_type TEXT,
    federal BOOLEAN,
    territorial_extent TEXT,
    status TEXT,
    ingest_status TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS document_versions (
    id SERIAL PRIMARY KEY,
    document_id INTEGER REFERENCES documents(id),
    source_url TEXT NOT NULL,
    publication_date DATE,
    effective_period TEXT,
    retrieved_at TIMESTAMPTZ NOT NULL,
    checksum TEXT,
    file_path TEXT,
    under_review BOOLEAN DEFAULT FALSE,
    status TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS provisions (
    id SERIAL PRIMARY KEY,
    document_version_id INTEGER REFERENCES document_versions(id),
    provision_id TEXT NOT NULL,  -- e.g., "article:25" or "section:489-F"
    heading TEXT,
    text TEXT NOT NULL,
    parent_id TEXT,
    page_number INTEGER,
    extraction_confidence REAL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS chunks (
    id SERIAL PRIMARY KEY,
    provision_id INTEGER REFERENCES provisions(id),
    chunk_text TEXT NOT NULL,
    page_start INTEGER,
    page_end INTEGER,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- pgvector column for embeddings (added after we know dimension)
-- ALTER TABLE chunks ADD COLUMN embedding vector(1536);
