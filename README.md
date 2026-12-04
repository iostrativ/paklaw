# PakRights - Know your rights!

## Quick start

```powershell
# 1. Start the PostgreSQL container (if not already running)
 docker compose up -d postgres

# 2. Launch the FastAPI backend
 uvicorn api.main:app --host 127.0.0.1 --port 8002

# 3. In a separate terminal, start the Next.js frontend
 cd apps/web
 npm install
 npm run dev
```

The API will be available at `http://127.0.0.1:8002` and the web UI at `http://localhost:3000`.

Conversation history is saved in the browser's local storage, so starting a new question or reopening the site will not discard previous conversations. Open the sidebar to revisit or delete a conversation; history stays in that browser and does not sync across devices.

## Official Pakistan Code documents

The acquisition CLI reads the federal-law listing and follows only its linked detail pages and their Pakistan Code PDF links:

```powershell
# Discover the catalogue entries
python -m services.ingestion.cli discover

# Test with a small batch first
python -m services.ingestion.cli download --limit 2

# Download the full listed catalogue
python -m services.ingestion.cli download

# Extract and quality-check all downloaded unique PDFs (no OCR or indexing)
python -m services.ingestion.cli extract

# Preview and index the curated Tier 1 laws plus related oil-and-gas statutes
python -m services.ingestion.cli index --dry-run
python -m services.ingestion.cli index

# Preview and index the full eligible Pakistan Code corpus
python -m services.ingestion.cli index --all-eligible --dry-run
python -m services.ingestion.cli index --all-eligible
```

The downloader uses verified TLS, honors `robots.txt`, sends one request per second, verifies PDF content and checksums, and records snapshots/statuses in `data/manifests/`. It stops on access blocks or rate limits. Pakistan Code states that its website content is under review; downloaded material is not automatically considered current law or indexed into the application.

Extracted Pakistan Code text is staged under `data/extracted/pakistancode/`. Per-file page/text metrics and extraction/indexing statuses are recorded in `data/manifests/extracted.csv`. `TEXT_READY` means only that mechanical text thresholds passed; it is not legal verification. By default, `index` selects the curated Tier 1 and oil-and-gas titles. Use `--all-eligible` to select every checksum-verified, parseable Pakistan Code PDF, and `--dry-run` to preview selection. Indexing batches embeddings, resumes from existing complete versions, and keeps indexed documents marked under review.

## Punjab Code documents and jurisdiction-aware answers

The Punjab Code catalog currently lists 748 law detail pages. The resumable downloader follows the catalog pagination, downloads each detail page, and acquires every PDF linked from that page (including additional linked PDFs) into `data/raw/punjabcode/`:

```powershell
# Test one entry first, or omit --limit to acquire the full catalog
python -m services.ingestion.cli download-punjab --limit 1
python -m services.ingestion.cli download-punjab

# Extract, quality-check, preview, then index Punjab-scoped texts
python -m services.ingestion.cli extract-punjab
python -m services.ingestion.cli index-punjab --dry-run
python -m services.ingestion.cli index-punjab
```

Punjab documents are stored with Punjab territorial scope and remain marked under review; a successful text extraction or title match does not establish that an instrument is current or legally in force. Additional linked PDFs are acquired, but title-mismatched or unparseable material is held out for review rather than silently indexed. In the app, users select where the issue arises before submitting a question. Retrieval prioritizes that jurisdiction, then federal sources, and includes other indexed jurisdictions when relevant. Comparative coverage is limited to jurisdictions represented in the indexed corpus; Punjab Code acquisition does not by itself provide coverage of laws from other provinces.

As of 1 December 2026, all 993 eligible Pakistan Code records are indexed. The database snapshot contains 999 documents and versions, 33,777 provisions, and 38,158 embedded chunks, including five separately indexed National Assembly Gazette amendments. Twenty-four explicitly repealed titles are retained as historical records; two PDFs containing only repeal notices and five Pakistan Code links that returned 404 are excluded. A parser-to-database audit found provision-ID differences in 58 existing Pakistan Code records, which still need reconciliation. Indexed texts remain under review and are not verified for currentness, legal force, or territorial applicability.

Implementation of a public-facing legal information service for Pakistan. This repository contains a FastAPI backend, a Next.js frontend, automated ingestion of official legal documents, and RAG pipelines powered by Paranine models.

