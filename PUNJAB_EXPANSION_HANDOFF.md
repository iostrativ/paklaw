# Punjab Expansion Handoff — PakRights (paklaw)

> Written: 2026-12-05 (session bbc1ec97). Read this fully before acting.

## Mission

Ingest the full Punjab Code corpus (punjabcode.punjab.gov.pk) into the PakRights legal Q&A app, then extend to other provinces from separately verified official sources.

## Current state (verified 2026-12-05)

### Acquisition
- `data/raw/punjabcode/` holds **1,184 unique PDFs** (flat) + `pages/` with 1,074 HTML snapshots.
- `data/manifests/downloads.csv`: 2,263 rows total; Punjab rows identified by `url -like '*punjab*'`. Latest row per URL wins. **1,189 DOWNLOADED / 7 unique FAILED**.
- The 7 failed URLs all failed with "Response does not have a PDF signature" — they are `.doc.pdf` URLs serving non-PDF content. Review manually.

### Extraction
- `data/extracted/punjabcode/` holds **1,017 .txt files**.
- `data/manifests/extracted.csv`: ~3,533 rows; Punjab rows identified by `landing_urls -like '*punjab*'` (NOT by filename — federal rows share the `filename` column). Latest row per `filename` wins.
- **1,017 of 1,184 PDFs have a latest extraction record → 167 PDFs still need extraction.**
- Latest-per-file quality breakdown (1,017 files):
  - TEXT_READY + MATCHED: **953**
  - TEXT_READY + REVIEW_REQUIRED: **61** (title not found in text — review)
  - OCR_REQUIRED + MATCHED: **2**
  - OCR_REQUIRED + UNVERIFIABLE: **1**
  - indexing_status: 1,006 NOT_INDEXED / 11 INDEXED (manifest lags DB — see reconciliation below)
- The 3 OCR_REQUIRED files:
  - `administrator_generals_punjab_rules_2015_5d66fa4d8400f688.pdf` (text on 33% of pages)
  - `bait_ul_maal_7d3d6ab5ada5687f.pdf` (0 words — scanned/image PDF)
  - `settlement_commissioners_validation_of_orders_act_1972_b1b65519ebf30f7f.pdf` (71 words)

### Extraction run history
- 2026-12-04 run: 866 files extracted, interrupted.
- 2026-12-05 run (this session): re-extracted 151 files alphabetically (a → `fort_monroe_development_authority_act_2016_...`), then was interrupted when the session ended. No python process is running now. Of those 151: 132 TEXT_READY+MATCHED, 17 TEXT_READY+REVIEW_REQUIRED, 1 OCR_REQUIRED+MATCHED, 1 OCR_REQUIRED+UNVERIFIABLE.
- `extract-punjab` has **no skip-if-done logic**: it re-processes ALL PDFs in `data/raw/punjabcode/` alphabetically and APPENDS rows to extracted.csv; latest row per filename wins. So simply rerunning it completes the remaining 167 — but it re-extracts everything (~1,184 files, slow). It exits 1 on failures.

### Database (Postgres, Docker container `paklaw_postgres`)
- Connection: user `legal`, db `legal_rights`, password `local_dev_password`, port 5432. Container was Exited at session start — restart it (`docker start paklaw_postgres`) and verify with `pg_isready` before any DB work.
- Totals: 1,341 documents; **341 Punjab documents**; 42,272 provisions / 50,428 chunks overall.
- Punjab: **9,020 provisions, 11,302 chunks**, all with `embedding_reduced` populated (searchable).
- **Retrieval uses `embedding_reduced` vector(2000)**, NOT `embedding`. Federal chunks mostly have `embedding` NULL (fine — not used).

### App
- NOT running. Frontend http://127.0.0.1:3001, API http://127.0.0.1:8002. Start them when needed for validation.

### Git
- Repo `iostrativ/paklaw`, 4 commits, latest `31563d7 Add Punjab Code ingestion and jurisdiction-aware answers`.
- Worktree dirty with pre-existing uncommitted changes. **Do not commit unless the user asks.**

## Key technical facts

- Python 3.8.10, PyMuPDF (fitz) 1.24.11. Working dir `C:\Strativ\Projects\paklaw`. Windows paths with backslashes. PowerShell 5.1-compatible syntax only (no `&&`, `||`, `?.`).
- CLI: `python -m services.ingestion.cli extract-punjab [--limit N]`, `index-punjab [--dry-run] [--limit N]`, `download-punjab [--limit N] [--delay]`.
- Quality gates: TEXT_READY needs ≥100 words, ≥500 chars, ≥50% pages with text; REPEALED_NOTICE only for "this law has been repealed"; else OCR_REQUIRED. Title match = normalized alphanumeric tokens of title appear in text.
- Indexing eligibility (`index_punjabcode.select_sources`): download DOWNLOADED, landing_url starts `https://punjabcode.punjab.gov.pk/`, extraction TEXT_READY + MATCHED, not PARSER_REVIEW_REQUIRED, sha256 matches between manifests, file exists. Sets `federal=False`, `territorial_extent="Punjab"`, institution "Punjab Code — Government of Punjab" (em-dash may appear as mojibake `â€"` when read via PowerShell — encoding artifact, do not "fix" it).
- Indexing is idempotent: `_existing_version_status` checks checksum; fully embedded → skip; partial → RuntimeError (refuses partial indexing).
- Embedding: `embedding_vectors()` batches of 24, 4 retries with backoff on 429/5xx; needs PARANINE_BASE_URL/API_KEY/EMBEDDING_MODEL from `.env` (all set). Model `paranine/qwen3-embedding`, truncated to first 2000 dims.
- Subordinate legislation acquisition (already implemented in `punjabcode.py`): POST `/en/get_selected_article` with `article_id_encoded` + `csrf_beta_token` (from `token_hash` in page HTML). robots.txt returns 403 → treated as unavailable per RFC 9309. Rate limit ≥1s between requests. Catalog: 748 law detail pages.
- Tests: 58 passed as of 2026-12-05. Frontend production build passed.

## Known unresolved issues

1. **Manifest/DB reconciliation**: DB has 341 indexed Punjab docs but extracted.csv shows only 11-12 INDEXED. The 341-doc/342-version mapping also needs an audit. Likely cause: an earlier indexing pass did not update manifest statuses, or statuses were reset. Reconcile before the next indexing run so idempotency works correctly.
2. 61 REVIEW_REQUIRED title mismatches need review (may be legit title variants or wrong PDFs).
3. 3 OCR_REQUIRED files (listed above) — decide OCR pipeline or exclude.
4. 7 failed PDF downloads.
5. Parser exceptions, if any, in extraction logs.

## Next steps (in order)

1. **Finish extraction**: restart Postgres if needed, then rerun `python -m services.ingestion.cli extract-punjab` (background, long-running — ~1,184 files). Verify latest-per-file count reaches 1,184 (minus any permanently broken PDFs).
2. **Reconcile manifest statuses** with DB (341 docs indexed vs 11 INDEXED in manifest); audit the 341-doc/342-version mapping.
3. **Index remaining eligible documents**: `python -m services.ingestion.cli index-punjab --dry-run` first to see the eligible count, then run for real. Expect ~950+ new documents to index (embedding cost/time is significant — batches of 24).
4. **Review failures**: 7 failed PDFs, 3 OCR_REQUIRED, 61 title mismatches, parser exceptions.
5. **Validate answers**: Punjab-specific questions, federal questions, missing-province coverage caveats. Start the app (3001/8002) for this.
6. **Other provinces**: acquire corpora from separately verified official sources (Sindh, KP, Balochistan) — do NOT reuse unverified URLs.

## Session hygiene

- Long-running commands: use `mode: "async"` with generous `initial_wait`; read output via `read_powershell` with the same shellId.
- Do not commit or push unless the user explicitly asks.
- Preserve unrelated uncommitted changes in the worktree.
