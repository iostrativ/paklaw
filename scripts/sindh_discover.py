"""Discover Sindh Code legislation: walk Alpha.aspx GridView pages via simulated
ASP.NET postbacks and emit a downloads manifest with English PDF URLs.

Categories: ACT, ORDINANCE, RULE (and BILLS if present on the site).
Output: data/manifests/sindh_downloads.csv (+ sindh_discovery_full.json with raw rows).
"""
import re
import sys
import time
import json
import csv
import argparse
from pathlib import Path

import requests
import urllib3

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE = "https://sindhlaws.gov.pk"
GRIDVIEW = "ctl00$ContentPlaceHolder1$GridView1"
HEADERS = {"User-Agent": "Mozilla/5.0 (PakRights ingestion; contact: dev@strativ.io)"}
OUT_DIR = Path("data/manifests")
OUT_DIR.mkdir(parents=True, exist_ok=True)

PDF_RE = re.compile(r"setup/Publications_SindhCode/(PUB-[A-Za-z0-9._-]+)\.pdf", re.IGNORECASE)
ROW_RE = re.compile(r"<tr[^>]*>.*?</tr>", re.DOTALL | re.IGNORECASE)
TITLE_RE = re.compile(r"<td[^>]*width:\s*55%[^>]*>(.*?)</td>", re.DOTALL | re.IGNORECASE)
ROMAN_RE = re.compile(r"<td[^>]*align=\s*[\"']?center[\"']?[^>]*>\s*([IVXLCDM]+)\s*</td>", re.IGNORECASE)
HREF_RE = re.compile(r"<a[^>]*href=[\"']([^\"']+)[\"'][^>]*>", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")


def make_session():
    s = requests.Session()
    s.headers.update(HEADERS)
    s.verify = False
    return s


def fetch_page1(session, category):
    url = f"{BASE}/Alpha.aspx?pg={category}"
    r = session.get(url, timeout=30)
    r.raise_for_status()
    return r.text


def extract_hidden_fields(html):
    fields = {}
    for m in re.finditer(
        r"<input[^>]*type=[\"']hidden[\"'][^>]*>", html, re.IGNORECASE
    ):
        tag = m.group(0)
        name_m = re.search(r"name=[\"']([^\"']+)[\"']", tag, re.IGNORECASE)
        val_m = re.search(r"value=[\"']([^\"']*)[\"']", tag, re.IGNORECASE)
        if name_m:
            fields[name_m.group(1)] = val_m.group(1) if val_m else ""
    return fields


def postback(session, category, hidden, page_number):
    url = f"{BASE}/Alpha.aspx?pg={category}"
    data = dict(hidden)
    data["__EVENTTARGET"] = GRIDVIEW
    data["__EVENTARGUMENT"] = f"Page${page_number}"
    r = session.post(url, data=data, timeout=30)
    r.raise_for_status()
    return r.text


def parse_rows(html):
    """Return list of dicts: title, pub_ids (ordered), landing_url."""
    rows = []
    for row_html in ROW_RE.findall(html):
        if "Publications_SindhCode" not in row_html:
            continue
        title_m = TITLE_RE.search(row_html)
        if not title_m:
            continue
        title = TAG_RE.sub("", title_m.group(1))
        title = re.sub(r"\s+", " ", title).strip()
        pub_ids = []
        landing = ""
        for href in HREF_RE.findall(row_html):
            m = PDF_RE.search(href)
            if not m:
                continue
            fname = m.group(1)
            pub_id = re.sub(r"-U(-S)?$", "", fname, flags=re.IGNORECASE)
            if pub_id not in pub_ids:
                pub_ids.append(pub_id)
            if not landing:
                landing = href if href.startswith("http") else f"{BASE}/{href.lstrip('/')}"
        if not title or not pub_ids:
            continue
        rows.append({"title": title, "pub_ids": pub_ids, "landing_url": landing})
    return rows


def english_pdf_url(pub_id):
    return f"{BASE}/setup/Publications_SindhCode/{pub_id}.pdf"


def discover_category(session, category, delay=1.0):
    html = fetch_page1(session, category)
    hidden = extract_hidden_fields(html)
    all_rows = parse_rows(html)
    page = 1
    print(f"[{category}] page 1: {len(all_rows)} rows", flush=True)

    # Determine total pages from pagination links if present.
    total_pages = None
    pm = re.findall(r"Page\$(\d+)", html)
    if pm:
        total_pages = max(int(p) for p in pm)

    while True:
        page += 1
        if total_pages and page > total_pages:
            break
        time.sleep(delay)
        try:
            html = postback(session, category, hidden, page)
        except Exception as e:
            print(f"[{category}] page {page} FAILED: {e}", flush=True)
            break
        rows = parse_rows(html)
        if not rows:
            print(f"[{category}] page {page}: 0 rows, stopping", flush=True)
            break
        # Postback pages repeat the last page's rows when the target page
        # does not exist; detect by identical row titles.
        titles = [r["title"] for r in rows]
        if titles == [r["title"] for r in all_rows[-len(titles):]]:
            print(f"[{category}] page {page}: identical to previous page, stopping", flush=True)
            break
        all_rows.extend(rows)
        print(f"[{category}] page {page}: {len(rows)} rows", flush=True)
    return all_rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--categories", default="ACT,ORDINANCE,RULE,BILLS")
    ap.add_argument("--delay", type=float, default=1.0)
    args = ap.parse_args()

    session = make_session()
    categories = [c.strip().upper() for c in args.categories.split(",") if c.strip()]

    raw_rows = []
    for cat in categories:
        try:
            rows = discover_category(session, cat, args.delay)
        except Exception as e:
            print(f"[{cat}] DISCOVERY ERROR: {e}", flush=True)
            continue
        for r in rows:
            r["category"] = cat
        raw_rows.extend(rows)
        print(f"[{cat}] total rows: {len(rows)}", flush=True)

    # Dedupe: by PUB-id first, then by (category, normalized title).
    seen_pub = set()
    seen_title = set()
    manifest = []
    dupes = []
    for r in raw_rows:
        pub_id = r["pub_ids"][0]
        norm_title = re.sub(r"[^A-Z0-9]+", " ", r["title"].upper()).strip()
        if pub_id in seen_pub:
            dupes.append({"reason": "pub_id", "title": r["title"], "pub_id": pub_id, "category": r["category"]})
            continue
        if (r["category"], norm_title) in seen_title:
            dupes.append({"reason": "title", "title": r["title"], "pub_id": pub_id, "category": r["category"]})
            continue
        seen_pub.add(pub_id)
        seen_title.add((r["category"], norm_title))
        manifest.append({
            "title": r["title"],
            "category": r["category"],
            "pub_id": pub_id,
            "english_pdf_url": english_pdf_url(pub_id),
            "landing_url": r["landing_url"],
        })

    out_csv = OUT_DIR / "sindh_downloads.csv"
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["title", "category", "pub_id", "english_pdf_url", "landing_url"])
        w.writeheader()
        w.writerows(manifest)

    with open(OUT_DIR / "sindh_discovery_full.json", "w", encoding="utf-8") as f:
        json.dump({"raw_rows": raw_rows, "duplicates_dropped": dupes}, f, indent=2, ensure_ascii=False)

    print(f"\nRaw rows: {len(raw_rows)}")
    print(f"Manifest entries: {len(manifest)}")
    print(f"Duplicates dropped: {len(dupes)}")
    by_cat = {}
    for m in manifest:
        by_cat[m["category"]] = by_cat.get(m["category"], 0) + 1
    for cat, n in sorted(by_cat.items()):
        print(f"  {cat}: {n}")
    print(f"Saved: {out_csv}")


if __name__ == "__main__":
    main()