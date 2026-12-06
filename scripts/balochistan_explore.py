"""Explore Balochistan Code site structure: count laws per letter, check detail page format."""
import urllib.request
import re
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {"User-Agent": "Mozilla/5.0 (PakRights ingestion; contact: dev@strativ.io)"}
BASE = "https://balochistancode.gob.pk"


def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
total = 0
for letter in letters:
    url = f"{BASE}/Document.aspx?wise=alphabetical&alp={letter}&opento=1"
    try:
        html = fetch(url)
        # Find law links - look for Document.aspx links or PDF links
        links = re.findall(r'href="([^"]*Document\.aspx[^"]*)"', html)
        pdfs = re.findall(r'href="([^"]*\.pdf)"', html, re.IGNORECASE)
        print(f"{letter}: {len(links)} doc links, {len(pdfs)} PDF links")
        total += len(links)
    except Exception as e:
        print(f"{letter}: ERROR {type(e).__name__} {str(e)[:60]}")
    time.sleep(1.2)

print(f"\nTotal doc links across all letters: {total}")