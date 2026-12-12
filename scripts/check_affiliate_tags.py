"""Check that every Amazon link the site publishes carries the Associates tag.

Scans docs/ (HTML pages, the JSON and markdown twins, products.json and index.json agents read, llms.txt, CSV downloads, sitemap)
for amazon.* and amzn.* URLs. Product images (m.media-amazon.com, images-amazon.com) aren't links and
are skipped. A link passes when its query has tag=<affiliate_tag from data/site.json>.

Usage: python scripts/check_affiliate_tags.py [docs dir]      exit 1 if any link is untagged
"""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
DOCS = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs"
TAG = json.loads(((DOCS.parent if len(sys.argv) > 1 else ROOT) / "data" / "site.json").read_text(encoding="utf-8"))["affiliate_tag"]
URL = re.compile(r"""https?://(?:[\w-]+\.)*(?:amazon\.[a-z.]+|amzn\.[a-z]+|a\.co)/[^\s"'`<>)\]\\]*""", re.I)
# JSON-LD sameAs lists the storefront as an identity URL (who we are), not a link anyone clicks.
LD = re.compile(r'"sameAs":\s*\[[^\]]*\]')
IMAGE_HOSTS = ("m.media-amazon.com", "images-amazon.com", "ssl-images-amazon.com", "images-na.ssl-images-amazon.com")

kinds, bad, total = Counter(), defaultdict(list), 0
for f in sorted(DOCS.rglob("*")):
    if f.suffix.lower() not in (".html", ".json", ".txt", ".csv", ".xml", ".js", ".md") or "home-assets" in f.parts and f.suffix != ".js":
        continue
    text = LD.sub("", f.read_text(encoding="utf-8", errors="replace")).replace("&amp;", "&")
    for u in URL.findall(text):
        host = urlparse(u).netloc.lower()
        if any(host.endswith(h) for h in IMAGE_HOSTS):
            continue
        total += 1
        kinds[f.suffix.lower()] += 1
        if TAG not in parse_qs(urlparse(u).query).get("tag", []):
            bad[u].append(f.name)

print(f"{total} Amazon links in {DOCS} ({dict(kinds)}); tag {TAG}")
if bad:
    print(f"UNTAGGED: {len(bad)} distinct URLs")
    for u, files in sorted(bad.items(), key=lambda kv: -len(kv[1]))[:40]:
        print(f"  {u}  <- {len(files)} files, e.g. {sorted(set(files))[:3]}")
    sys.exit(1)
print("all tagged")
