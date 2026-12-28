"""Download Sindh Code English PDFs from the discovery manifest.

Resumable: rows already DOWNLOADED in data/manifests/sindh_downloads_status.csv
are skipped. Validates PDF signature (%PDF-) and size limit; records SHA-256.
"""
import argparse
import csv
import hashlib
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import requests
import urllib3

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

RAW_DIR = Path("data/raw/sindhcode")
RAW_DIR.mkdir(parents=True, exist_ok=True)
MANIFEST_DIR = Path("data/manifests")
STATUS_CSV = MANIFEST_DIR / "sindh_downloads_status.csv"
SOURCE_CSV = MANIFEST_DIR / "sindh_downloads.csv"

HEADERS = {"User-Agent": "Mozilla/5.0 (PakRights ingestion; contact: dev@strativ.io)"}
DELAY = 1.5
MAX_PDF_BYTES = 50 * 1024 * 1024
RETRIES = 3

FIELDNAMES = [
    "pub_id", "title", "category", "pdf_url", "filename", "sha256",
    "downloaded_at", "status", "http_status", "reason",
]


def slugify(value, limit=100):
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").lower()
    return value[:limit].rstrip("_") or "sindh_code_law"


def load_status():
    existing = {}
    if STATUS_CSV.is_file():
        with open(STATUS_CSV, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                existing[row["pub_id"]] = row
    return existing


def save_status(rows):
    with open(STATUS_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDNAMES)
        w.writeheader()
        w.writerows(rows)


def download_pdf(session, url, dest_path):
    last_err = None
    for attempt in range(RETRIES):
        try:
            with session.get(url, timeout=120, stream=True) as response:
                if response.status_code != 200:
                    raise ValueError(f"HTTP {response.status_code}")
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if content_type and content_type not in {
                    "application/pdf", "application/octet-stream", "binary/octet-stream",
                    "application/x-pdf", "text/plain",
                }:
                    raise ValueError(f"Unexpected content type: {content_type}")
                declared = response.headers.get("Content-Length")
                if declared and int(declared) > MAX_PDF_BYTES:
                    raise ValueError(f"PDF exceeds {MAX_PDF_BYTES} byte limit")

                digest = hashlib.sha256()
                total = 0
                first = next(response.iter_content(chunk_size=5))
                if not first.startswith(b"%PDF-"):
                    raise ValueError("Response does not have a PDF signature")
                tmp_path = dest_path.with_suffix(".part")
                with open(tmp_path, "wb") as target:
                    target.write(first)
                    digest.update(first)
                    total += len(first)
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_PDF_BYTES:
                            raise ValueError(f"PDF exceeds {MAX_PDF_BYTES} byte limit")
                        target.write(chunk)
                        digest.update(chunk)
                tmp_path.replace(dest_path)
                return digest.hexdigest()
        except Exception as e:
            last_err = e
            if attempt < RETRIES - 1:
                time.sleep(2 * (attempt + 1))
    raise last_err


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="Max new downloads this run")
    ap.add_argument("--delay", type=float, default=DELAY)
    args = ap.parse_args()

    with open(SOURCE_CSV, "r", encoding="utf-8-sig", newline="") as f:
        entries = list(csv.DictReader(f))
    print(f"Manifest entries: {len(entries)}")

    status = load_status()
    done_ids = {pid for pid, r in status.items() if r["status"] == "DOWNLOADED"}
    print(f"Already downloaded: {len(done_ids)}")

    session = requests.Session()
    session.headers.update(HEADERS)
    session.verify = False

    new_downloads = 0
    skipped = 0
    failed = 0
    processed = 0

    for entry in entries:
        pub_id = entry["pub_id"]
        if pub_id in done_ids:
            skipped += 1
            continue
        if args.limit is not None and new_downloads >= args.limit:
            break

        title = entry["title"]
        url = entry["english_pdf_url"]
        print(f"[{pub_id}] {title[:60]}", flush=True)
        now = datetime.now(timezone.utc).isoformat()
        try:
            filename = f"{slugify(title)}_{pub_id}.pdf"
            dest = RAW_DIR / filename
            checksum = download_pdf(session, url, dest)
            filename = f"{slugify(title)}_{pub_id}_{checksum[:16]}.pdf"
            if dest.name != filename:
                dest.rename(RAW_DIR / filename)
            status[pub_id] = {
                "pub_id": pub_id, "title": title, "category": entry["category"],
                "pdf_url": url, "filename": filename, "sha256": checksum,
                "downloaded_at": now, "status": "DOWNLOADED",
                "http_status": "200", "reason": "",
            }
            new_downloads += 1
            print(f"  OK {checksum[:8]}", flush=True)
        except Exception as e:
            status[pub_id] = {
                "pub_id": pub_id, "title": title, "category": entry["category"],
                "pdf_url": url, "filename": "", "sha256": "",
                "downloaded_at": now, "status": "FAILED",
                "http_status": "", "reason": str(e)[:200],
            }
            failed += 1
            print(f"  FAILED: {str(e)[:80]}", flush=True)

        processed += 1
        # Persist progress after every download so runs are resumable.
        save_status(list(status.values()))
        time.sleep(args.delay)

    print(f"\n=== Summary ===")
    print(f"New downloads: {new_downloads}")
    print(f"Failed: {failed}")
    print(f"Skipped (already done): {skipped}")
    print(f"Total DOWNLOADED: {sum(1 for r in status.values() if r['status'] == 'DOWNLOADED')}")
    print(f"Status manifest: {STATUS_CSV}")


if __name__ == "__main__":
    main()