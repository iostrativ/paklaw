"""Discover all Balochistan Code laws from alphabetical listing pages."""
import urllib.request
import re
import sys
import time
import json
import csv
import html
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {"User-Agent": "Mozilla/5.0 (PakRights ingestion; contact: dev@strativ.io)"}
BASE = "https://balochistancode.gob.pk"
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


def parse_listing_page(page_html):
    """Extract law entries from the hidden datafield in a listing page."""
    laws = []

    # Find the datafield input
    datafield_m = re.search(r'name="ctl00\$banner\$datafield"[^>]*value="([^"]*)"', page_html)
    if not datafield_m:
        return laws

    raw_data = datafield_m.group(1)
    # Unescape HTML entities
    decoded = html.unescape(raw_data)

    # Split by @ delimiter (each entry separated by @)
    entries = decoded.split("@")

    current_category = ""
    for entry in entries:
        entry = entry.strip()
        if not entry:
            continue

        # Check if this is a category header (ACTS, ORDINANCE, RULES, etc.)
        cat_m = re.search(r"<span[^>]*>([^<]+)</span>", entry)
        if cat_m and "doclist" in entry and "<a " not in entry:
            current_category = cat_m.group(1).strip()
            continue

        # Extract law link and title
        link_m = re.search(r"<a\s+href='([^']+)'[^>]*>([^<]+)</a>", entry)
        if not link_m:
            continue

        href, title = link_m.groups()
        title = title.strip().rstrip(",").strip()

        # Extract metadata from <small> tag
        meta_m = re.search(r"<small>([^<]+)</small>", entry)
        meta = meta_m.group(1).strip() if meta_m else ""

        # Parse metadata: Department | Act No | Promulgation Date | Views | Status
        parts = [p.strip() for p in meta.split("|")]
        department = parts[0] if len(parts) > 0 else ""
        act_no = parts[1] if len(parts) > 1 else ""
        date_str = parts[2] if len(parts) > 2 else ""
        views = parts[3] if len(parts) > 3 else ""
        status = parts[4] if len(parts) > 4 else ""

        # Extract docid from href
        docid_m = re.search(r"docid=(\d+)", href)
        docc_m = re.search(r"docc=(\d+)", href)
        doc_id = docid_m.group(1) if docid_m else ""
        docc = docc_m.group(1) if docc_m else ""

        laws.append({
            "doc_id": doc_id,
            "docc": docc,
            "title": title,
            "category": current_category,
            "department": department,
            "act_no": act_no,
            "promulgation_date": date_str,
            "views": views,
            "status": status,
            "detail_url": f"{BASE}/{href}",
        })

    return laws


def main():
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    all_laws = []
    seen_ids = set()

    for letter in letters:
        url = f"{BASE}/Document.aspx?wise=alphabetical&alp={letter}&opento=1"
        print(f"Fetching {letter}...", end=" ", flush=True)
        try:
            page_html = fetch(url)
            laws = parse_listing_page(page_html)
            new_count = 0
            for law in laws:
                if law["doc_id"] not in seen_ids:
                    seen_ids.add(law["doc_id"])
                    all_laws.append(law)
                    new_count += 1
            print(f"{len(laws)} laws ({new_count} new)")
        except Exception as e:
            print(f"ERROR: {e}")
        time.sleep(1.2)

    print(f"\nTotal unique laws discovered: {len(all_laws)}")

    # Save to CSV
    out_path = OUT_DIR / "balochistan_laws.csv"
    fieldnames = ["doc_id", "docc", "title", "category", "department", "act_no", "promulgation_date", "views", "status", "detail_url"]
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(all_laws)
    print(f"Saved to {out_path}")

    # Also save as JSON
    json_path = OUT_DIR / "balochistan_laws.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(all_laws, f, indent=2, ensure_ascii=False)
    print(f"Saved to {json_path}")


if __name__ == "__main__":
    main()