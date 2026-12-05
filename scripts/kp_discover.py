"""Discover all KP Code laws: crawl A-Z listing pages, extract law IDs + titles + metadata."""
import urllib.request
import re
import sys
import time
import json
import csv
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {"User-Agent": "Mozilla/5.0 (PakRights ingestion; contact: dev@strativ.io)"}
BASE = "https://kpcode.kp.gov.pk"
OUT_DIR = Path("data/manifests")
OUT_DIR.mkdir(parents=True, exist_ok=True)


def fetch(url, retries=3):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))


def parse_listing_page(html):
    """Extract law entries from a listing page."""
    laws = []
    # Pattern: <a href="...lawDetails/ID">Title</a> followed by department info
    # The HTML structure has: <a href="...">Title</a> then <p>Department | Act No | Date | Year</p>
    pattern = r'<a\s+href="(https://kpcode\.kp\.gov\.pk/homepage/lawDetails/(\d+))"[^>]*>([^<]+)</a>\s*(?:<br\s*/?>\s*)?(?:<p[^>]*>)?([^<]*?)(?:</p>)?'
    for m in re.finditer(pattern, html, re.DOTALL):
        url, law_id, title, meta = m.groups()
        title = title.strip()
        meta = meta.strip() if meta else ""
        # Parse metadata: Department | Act No | Promulgation Date | Year
        parts = [p.strip() for p in meta.split("|")] if meta else []
        department = parts[0] if len(parts) > 0 else ""
        act_no = parts[1] if len(parts) > 1 else ""
        date_str = parts[2] if len(parts) > 2 else ""
        year_str = parts[3] if len(parts) > 3 else ""
        laws.append({
            "law_id": law_id,
            "title": title,
            "detail_url": url,
            "department": department,
            "act_no": act_no,
            "promulgation_date": date_str,
            "year": year_str,
        })
    return laws


def main():
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    all_laws = []
    seen_ids = set()

    for letter in letters:
        url = f"{BASE}/homepage/alphabetical//{letter}"
        print(f"Fetching {letter}...", end=" ", flush=True)
        try:
            html = fetch(url)
            laws = parse_listing_page(html)
            new_count = 0
            for law in laws:
                if law["law_id"] not in seen_ids:
                    seen_ids.add(law["law_id"])
                    all_laws.append(law)
                    new_count += 1
            print(f"{len(laws)} laws ({new_count} new)")
        except Exception as e:
            print(f"ERROR: {e}")
        time.sleep(1.2)

    print(f"\nTotal unique laws discovered: {len(all_laws)}")

    # Save to CSV
    out_path = OUT_DIR / "kp_laws.csv"
    fieldnames = ["law_id", "title", "detail_url", "department", "act_no", "promulgation_date", "year"]
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(all_laws)
    print(f"Saved to {out_path}")

    # Also save as JSON for easier processing
    json_path = OUT_DIR / "kp_laws.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(all_laws, f, indent=2, ensure_ascii=False)
    print(f"Saved to {json_path}")


if __name__ == "__main__":
    main()