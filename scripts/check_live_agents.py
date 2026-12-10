"""Live check of what AI agents get from toolboxtop10.com, and of every Amazon link on the live site.

1. robots.txt lets the AI crawlers in.
2. The home page fetched with agent user agents (no JavaScript) is the full prerendered page: the h1,
   a link to every ranking, the index.json / llms.txt alternates, and only tagged Amazon links.
3. index.json, llms.txt and every ranking's JSON twin: every product has an Amazon link with the tag.
4. Every page in the sitemap (plus the JSON twins and CSVs) fetched live: every Amazon link is tagged.

Usage: python scripts/check_live_agents.py         exit 1 on any problem
"""
import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://toolboxtop10.com"
TAG = json.loads((ROOT / "data" / "site.json").read_text(encoding="utf-8"))["affiliate_tag"]
AGENTS = {
    "GPTBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; GPTBot/1.2; +https://openai.com/gptbot",
    "ChatGPT-User": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; ChatGPT-User/1.0; +https://openai.com/bot",
    "ClaudeBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; ClaudeBot/1.0; +claudebot@anthropic.com)",
    "PerplexityBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; PerplexityBot/1.0; +https://perplexity.ai/perplexitybot)",
    "Googlebot": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
}
URL = re.compile(r"""https?://(?:[\w-]+\.)*(?:amazon\.[a-z.]+|amzn\.[a-z]+|a\.co)/[^\s"'`<>)\]\\]*""", re.I)
SAME_AS = re.compile(r'"sameAs":\s*\[[^\]]*\]')
IMAGE_HOSTS = ("media-amazon.com", "images-amazon.com")
problems = []


def bad(msg):
    problems.append(msg)
    print("  PROBLEM:", msg)


def get(url, ua="Mozilla/5.0 (site check)", tries=4):
    """Fetch with retries: GitHub Pages resets a few connections when many arrive at once."""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.read().decode("utf-8", errors="replace")
        except (ConnectionError, OSError) as e:
            if i == tries - 1 or getattr(e, "code", None):
                raise
            time.sleep(2 * (i + 1))


def amazon_links(text):
    text = SAME_AS.sub("", text).replace("&amp;", "&")
    return [u for u in URL.findall(text) if not any(urlparse(u).netloc.lower().endswith(h) for h in IMAGE_HOSTS)]


def untagged(links):
    return [u for u in links if TAG not in parse_qs(urlparse(u).query).get("tag", [])]


# 1. robots.txt
_, robots = get(f"{BASE}/robots.txt")
for bot in ("GPTBot", "ClaudeBot", "PerplexityBot", "ChatGPT-User"):
    block = re.search(rf"User-agent: {re.escape(bot)}\s*\n((?:(?!User-agent).*\n?)*)", robots)
    if block and re.search(r"^Disallow:\s*/\s*$", block.group(1), re.M):
        bad(f"robots.txt blocks {bot}")
print("robots.txt: AI crawlers allowed" if not problems else "robots.txt checked")

# 2. home page as agents see it
_, idx_raw = get(f"{BASE}/index.json")
index = json.loads(idx_raw)
slugs = [p["slug"] for p in index["pages"]]
for name, ua in AGENTS.items():
    status, html = get(f"{BASE}/?agent-check", ua)
    text = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)  # what a no-JS reader sees
    missing = [s for s in slugs if f"/{s}.html" not in text]
    links = amazon_links(html)
    checks = {
        "200": status == 200,
        "prerendered h1": "Tools ranked on real data" in text,
        "index.json alternate": 'href="https://toolboxtop10.com/index.json"' in html,
        "llms.txt alternate": 'href="https://toolboxtop10.com/llms.txt"' in html,
        "every ranking linked": not missing,
        "Amazon links tagged": links and not untagged(links),
    }
    fails = [k for k, ok in checks.items() if not ok]
    print(f"home as {name}: {len(text) // 1024} KB without scripts, {len(slugs) - len(missing)}/{len(slugs)} rankings linked, "
          f"{len(links)} Amazon links, {'OK' if not fails else 'FAILED ' + ', '.join(fails)}")
    if fails:
        bad(f"home page for {name}: {fails} (missing {missing[:5]})")

# 3. agent data: llms.txt, index.json, every twin
_, llms = get(f"{BASE}/llms.txt", AGENTS["ClaudeBot"])
if f"{BASE}/index.json" not in llms or llms.count(".json") < len(slugs):
    bad("llms.txt doesn't point at index.json and every ranking's JSON")
if untagged(amazon_links(idx_raw) + amazon_links(llms)):
    bad("untagged Amazon link in index.json or llms.txt")


def twin(slug):
    _, raw = get(f"{BASE}/{slug}.json", AGENTS["GPTBot"])
    j = json.loads(raw)
    prods = j.get("products", []) + ([j["avoid"]] if isinstance(j.get("avoid"), dict) else j.get("avoid") or [])
    no_link = [p.get("asin") for p in prods if not p.get("amazon_url")]
    return slug, len(prods), no_link, untagged(amazon_links(raw)), len(amazon_links(raw))


with ThreadPoolExecutor(6) as ex:
    twins = list(ex.map(twin, slugs))
n_prod = sum(t[1] for t in twins)
n_links = sum(t[4] for t in twins)
for slug, _n, no_link, unt, _l in twins:
    if no_link:
        bad(f"{slug}.json: products without amazon_url {no_link}")
    if unt:
        bad(f"{slug}.json: untagged {unt[:2]}")
print(f"agent JSON: {len(twins)} twins, {n_prod} products, {n_links} Amazon links, "
      f"{'all tagged, every product has a link' if not any(t[2] or t[3] for t in twins) else 'PROBLEMS'}")
sample = next(p for p in json.loads(get(f"{BASE}/cordless-drills.json")[1])["products"])
print(f"  e.g. cordless-drills #1 {sample.get('brand')} {sample.get('model')}: {sample.get('amazon_url')}")

# 4. every live page in the sitemap, plus the CSV downloads
_, sm = get(f"{BASE}/sitemap.xml")
pages = re.findall(r"<loc>([^<]+)</loc>", sm) + [f"{BASE}/toolboxtop10-data.csv", f"{BASE}/price-history.csv"]


def page_check(url):
    try:
        status, body = get(url)
    except Exception as e:  # noqa: BLE001
        return url, -1, [], 0, str(e)
    links = amazon_links(body)
    return url, status, untagged(links), len(links), ""


with ThreadPoolExecutor(6) as ex:
    res = list(ex.map(page_check, pages))
total = sum(r[3] for r in res)
for url, status, unt, _n, err in res:
    if status != 200:
        bad(f"{url}: HTTP {status} {err}")
    if unt:
        bad(f"{url}: {len(unt)} untagged, e.g. {unt[0]}")
print(f"live pages: {len(res)} fetched, {total} Amazon links, "
      f"{'all tagged' if not any(r[2] for r in res) else 'UNTAGGED FOUND'}")

print("\nRESULT:", "no problems" if not problems else f"{len(problems)} problems")
sys.exit(1 if problems else 0)
