"""Verify Sindh raw PDFs: signature + SHA-256 vs status manifest; retry FAILED rows."""
import csv
import hashlib
import sys
import time
from pathlib import Path

import requests
import urllib3

sys.path.insert(0, "scripts")
from sindh_download import download_pdf, HEADERS, RAW_DIR, STATUS_CSV

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(64 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    with open(STATUS_CSV, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    # 1. Verify checksums of downloaded files.
    mismatches = 0
    missing = 0
    bad_sig = 0
    for r in rows:
        if r["status"] != "DOWNLOADED":
            continue
        path = RAW_DIR / r["filename"]
        if not path.is_file():
            missing += 1
            print(f"MISSING: {r['filename']}")
            continue
        with open(path, "rb") as f:
            if f.read(5) != b"%PDF-":
                bad_sig += 1
                print(f"BAD SIG: {r['filename']}")
        if sha256_file(path) != r["sha256"]:
            mismatches += 1
            print(f"CHECKSUM MISMATCH: {r['filename']}")
    print(f"Verified: checksum mismatches={mismatches}, missing={missing}, bad signatures={bad_sig}")

    # 2. Retry FAILED rows once.
    session = requests.Session()
    session.headers.update(HEADERS)
    session.verify = False
    from datetime import datetime, timezone
    recovered = 0
    for r in rows:
        if r["status"] != "FAILED":
            continue
        print(f"Retry {r['pub_id']}: {r['title'][:50]}", flush=True)
        try:
            checksum = download_pdf(session, r["pdf_url"], RAW_DIR / "_retry_tmp.pdf")
            from sindh_download import slugify
            filename = f"{slugify(r['title'])}_{r['pub_id']}_{checksum[:16]}.pdf"
            (RAW_DIR / "_retry_tmp.pdf").rename(RAW_DIR / filename)
            r.update({
                "filename": filename, "sha256": checksum,
                "downloaded_at": datetime.now(timezone.utc).isoformat(),
                "status": "DOWNLOADED", "http_status": "200", "reason": "",
            })
            recovered += 1
            print(f"  RECOVERED {checksum[:8]}")
        except Exception as e:
            r["reason"] = str(e)[:200]
            print(f"  still failed: {str(e)[:60]}")
        time.sleep(1.5)

    with open(STATUS_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"Recovered on retry: {recovered}")
    dl = sum(1 for r in rows if r["status"] == "DOWNLOADED")
    print(f"Final: DOWNLOADED={dl}, FAILED={len(rows) - dl}, total={len(rows)}")


if __name__ == "__main__":
    main()