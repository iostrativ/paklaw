"""Download all KP Code PDFs from discovered law detail pages."""
import urllib.request
import re
import sys
import time
import json
import csv
import hashlib
import os
from pathlib import Path
from datetime import datetime, timezone

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {"User-Agent": "Mozilla/5.0 (PakRights ingestion; contact: dev@strativ.io)"}
BASE = "https://kpcode.kp.gov.pk"
RAW_DIR = Path("data/raw/kpcode")
RAW_DIR.mkdir(parents=True, exist_ok=True)
MANIFEST_DIR = Path("data/manifests")
MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
DELAY = 1.5  # seconds between requests (rate limiting)
MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB limit


def fetch(url, retries=3):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except Exception as e:
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))


def slugify(value, limit=100):
    import unicodedata
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").lower()
    return value[:limit].rstrip("_") or "kp_code_law"


def parse_detail_page(html):
    """Extract PDF URL and metadata from a law detail page."""
    # Find PDF link
    pdf_m = re.search(r'href="(https://kpcode\.kp\.gov\.pk/uploads/[^"]+\.pdf)"', html)
    pdf_url = pdf_m.group(1) if pdf_m else None

    # Find title (h2)
    title_m = re.search(r"<h2[^>]*>([^<]+)</h2>", html)
    title = title_m.group(1).strip() if title_m else ""

    # Find department, act number, date, year from table
    dept_m = re.search(r"Department:\s*</td>\s*<td[^>]*>([^<]+)", html)
    act_m = re.search(r"Act\s*No\.?:?\s*</td>\s*<td[^>]*>([^<]+)", html, re.IGNORECASE)
    date_m = re.search(r"Promulgation\s*Date:\s*</td>\s*<td[^>]*>([^<]+)", html, re.IGNORECASE)
    year_m = re.search(r"Year:\s*</td>\s*<td[^>]*>([^<]+)", html, re.IGNORECASE)

    return {
        "pdf_url": pdf_url,
        "title": title,
        "department": dept_m.group(1).strip() if dept_m else "",
        "act_no": act_m.group(1).strip() if act_m else "",
        "promulgation_date": date_m.group(1).strip() if date_m else "",
        "year": year_m.group(1).strip() if year_m else "",
    }


def download_pdf(url, dest_path):
    """Download PDF with signature check and size limit."""
    req = urllib.request.Request(url, headers={**HEADERS, "Accept": "application/pdf"})
    with urllib.request.urlopen(req, timeout=120) as response:
        content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type not in {"application/pdf", "application/octet-stream", "binary/octet-stream"}:
            raise ValueError(f"Unexpected content type: {content_type}")

        declared_length = response.headers.get("Content-Length")
        if declared_length and int(declared_length) > MAX_PDF_BYTES:
            raise ValueError(f"PDF exceeds {MAX_PDF_BYTES} byte limit")

        digest = hashlib.sha256()
        total = 0
        first = response.read(5)
        if not first.startswith(b"%PDF-"):
            raise ValueError("Response does not have a PDF signature")

        with open(dest_path, "wb") as target:
            target.write(first)
            digest.update(first)
            total += len(first)
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_PDF_BYTES:
                    raise ValueError(f"PDF exceeds {MAX_PDF_BYTES} byte limit")
                target.write(chunk)
                digest.update(chunk)

        return digest.hexdigest()


def main():
    # Load discovered laws
    laws_path = MANIFEST_DIR / "kp_laws.json"
    with open(laws_path, "r", encoding="utf-8") as f:
        laws = json.load(f)

    print(f"Loaded {len(laws)} laws from {laws_path}")

    # Prepare manifest
    manifest_path = MANIFEST_DIR / "kp_downloads.csv"
    fieldnames = [
        "law_id", "title", "detail_url", "pdf_url", "filename", "sha256",
        "department", "act_no", "promulgation_date", "year",
        "downloaded_at", "status", "http_status", "content_type", "reason"
    ]

    # Load existing manifest if present (for resume capability)
    existing = {}
    if manifest_path.is_file():
        with open(manifest_path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                existing[row["law_id"]] = row

    results = []
    downloaded = 0
    skipped = 0
    failed = 0

    for i, law in enumerate(laws, 1):
        law_id = law["law_id"]

        # Skip if already downloaded successfully
        if law_id in existing and existing[law_id]["status"] == "DOWNLOADED":
            skipped += 1
            results.append(existing[law_id])
            continue

        print(f"[{i}/{len(laws)}] Law {law_id}: {law['title'][:60]}...", end=" ", flush=True)

        try:
            # Fetch detail page
            detail_html = fetch(law["detail_url"]).decode("utf-8", "replace")
            detail = parse_detail_page(detail_html)

            if not detail["pdf_url"]:
                raise ValueError("No PDF link found on detail page")

            # Generate filename
            title = detail["title"] or law["title"]
            checksum_placeholder = "pending"
            filename = f"{slugify(title)}_{law_id}.pdf"
            dest_path = RAW_DIR / filename

            # Download PDF
            checksum = download_pdf(detail["pdf_url"], dest_path)

            # Update filename with checksum
            filename = f"{slugify(title)}_{law_id}_{checksum[:16]}.pdf"
            dest_path = RAW_DIR / filename

            now = datetime.now(timezone.utc).isoformat()
            result = {
                "law_id": law_id,
                "title": title,
                "detail_url": law["detail_url"],
                "pdf_url": detail["pdf_url"],
                "filename": filename,
                "sha256": checksum,
                "department": detail["department"],
                "act_no": detail["act_no"],
                "promulgation_date": detail["promulgation_date"],
                "year": detail["year"],
                "downloaded_at": now,
                "status": "DOWNLOADED",
                "http_status": "200",
                "content_type": "application/pdf",
                "reason": "",
            }
            downloaded += 1
            print(f"OK ({checksum[:8]})")

        except Exception as e:
            now = datetime.now(timezone.utc).isoformat()
            result = {
                "law_id": law_id,
                "title": law["title"],
                "detail_url": law["detail_url"],
                "pdf_url": "",
                "filename": "",
                "sha256": "",
                "department": law.get("department", ""),
                "act_no": law.get("act_no", ""),
                "promulgation_date": law.get("promulgation_date", ""),
                "year": law.get("year", ""),
                "downloaded_at": now,
                "status": "FAILED",
                "http_status": "",
                "content_type": "",
                "reason": str(e)[:200],
            }
            failed += 1
            print(f"FAILED: {str(e)[:60]}")

        results.append(result)
        time.sleep(DELAY)

    # Write manifest
    with open(manifest_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(results)

    print(f"\n=== Summary ===")
    print(f"Downloaded: {downloaded}")
    print(f"Skipped (already done): {skipped}")
    print(f"Failed: {failed}")
    print(f"Manifest: {manifest_path}")
    print(f"Raw PDFs: {RAW_DIR}")


if __name__ == "__main__":
    main()