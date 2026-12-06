"""Check Balochistan detail page structure for PDF links."""
import urllib.request
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {"User-Agent": "Mozilla/5.0 (PakRights ingestion; contact: dev@strativ.io)"}
BASE = "https://balochistancode.gob.pk"


def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


# Check a few detail pages
test_ids = ["1056", "842", "908"]  # From letter A
for doc_id in test_ids:
    url = f"{BASE}/Document.aspx?wise=opendoc&docid={doc_id}&docc={doc_id}"
    print(f"\n=== Doc {doc_id} ===")
    try:
        html = fetch(url)

        # Find PDF links
        pdfs = re.findall(r'href="([^"]*\.pdf)"', html, re.IGNORECASE)
        print(f"PDF links: {len(pdfs)}")
        for pdf in pdfs[:3]:
            print(f"  {pdf}")

        # Find title
        title_m = re.search(r"<title>([^<]+)</title>", html)
        if title_m:
            print(f"Title: {title_m.group(1).strip()}")

        # Look for any download links or iframe/embed
        downloads = re.findall(r'(?:download|file|pdf|document)[^"\']*\.(?:pdf|doc|docx)', html, re.IGNORECASE)
        if downloads:
            print(f"Download-like patterns: {downloads[:5]}")

        # Check for iframe or embed
        iframes = re.findall(r'<(?:iframe|embed|object)[^>]*(?:src|data)="([^"]+)"', html, re.IGNORECASE)
        if iframes:
            print(f"Iframe/embed sources: {iframes[:3]}")

    except Exception as e:
        print(f"ERROR: {e}")