"""Check Balochistan detail page with correct URL format from discovery."""
import urllib.request
import re
import sys
import json

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {"User-Agent": "Mozilla/5.0 (PakRights ingestion; contact: dev@strativ.io)"}
BASE = "https://balochistancode.gob.pk"


def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


# Load discovered laws
with open("data/manifests/balochistan_laws.json", "r", encoding="utf-8") as f:
    laws = json.load(f)

# Check first 3 laws
for law in laws[:3]:
    print(f"\n=== {law['title'][:60]} ===")
    print(f"Detail URL: {law['detail_url']}")

    try:
        html = fetch(law["detail_url"])

        # Find PDF links
        pdfs = re.findall(r'href="([^"]*\.pdf)"', html, re.IGNORECASE)
        print(f"PDF links: {len(pdfs)}")
        for pdf in pdfs[:3]:
            print(f"  {pdf}")

        # Find title
        title_m = re.search(r"<title>([^<]+)</title>", html)
        if title_m:
            print(f"Page title: {title_m.group(1).strip()}")

        # Look for any file references
        files = re.findall(r'["\']([^"\']*\.(?:pdf|doc|docx))["\']', html, re.IGNORECASE)
        if files:
            print(f"File references: {files[:5]}")

    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}")