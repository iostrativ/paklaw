"""Dump full HTML of Balochistan letter A page to understand structure."""
import urllib.request
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {"User-Agent": "Mozilla/5.0 (PakRights ingestion; contact: dev@strativ.io)"}
BASE = "https://balochistancode.gob.pk"


def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


html = fetch(f"{BASE}/Document.aspx?wise=alphabetical&alp=A&opento=1")

# Save to file for inspection
with open("data/balochistan_page_a.html", "w", encoding="utf-8") as f:
    f.write(html)

print(f"Saved {len(html)} chars to data/balochistan_page_a.html")

# Look for the main content area
# Find where the alphabet navigation ends and content begins
alpha_end = html.find("</ul>")
if alpha_end > 0:
    content_area = html[alpha_end:alpha_end+3000]
    print("\nContent after alphabet nav:")
    print(content_area[:2000])