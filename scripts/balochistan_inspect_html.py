"""Check Balochistan Code listing page HTML structure more carefully."""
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


# Fetch letter A page
html = fetch(f"{BASE}/Document.aspx?wise=alphabetical&alp=A&opento=1")

# Look for the actual law listing section
# Find all href attributes
all_hrefs = re.findall(r'href="([^"]+)"', html)
print(f"Total hrefs: {len(all_hrefs)}")

# Filter for non-navigation links
law_links = [h for h in all_hrefs if "Document.aspx" in h and "wise=alphabetical" not in h]
print(f"\nLaw-specific links: {len(law_links)}")
for link in law_links[:10]:
    print(f"  {link}")

# Also check for any onclick or data attributes that might indicate laws
onclick_matches = re.findall(r'onclick="([^"]*)"', html)
print(f"\nOnclick handlers: {len(onclick_matches)}")
for m in onclick_matches[:5]:
    print(f"  {m[:100]}")

# Look for table rows or list items
table_rows = re.findall(r"<tr[^>]*>.*?</tr>", html, re.DOTALL)
print(f"\nTable rows: {len(table_rows)}")

# Show a snippet of the main content area
content_start = html.find("Alphabetical Listing")
if content_start > 0:
    snippet = html[content_start:content_start+2000]
    print(f"\nContent snippet after 'Alphabetical Listing':")
    print(snippet[:1500])