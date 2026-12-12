"""Agent files built from the JSON twins after the main build.

Runs last in build.py's main() (before the React home) and reads only what the build already
wrote to docs/: index.json and every page's <slug>.json twin. Writes:

  products.json                  one row per ASIN across the whole site, with every page it ranks on
  <slug>.md                      markdown twin of every ranking page (beside .html and .json)
  llms-full.txt                  llms.txt plus every markdown twin, in one file
  changes.json, feed.xml         dated change notes from every page, newest first (JSON + Atom)
  openapi.json                   OpenAPI 3.1 description of the static JSON files
  .well-known/api-catalog        RFC 9727 linkset pointing at the above

Every Amazon link written here comes from a twin's amazon_url, and the build stops if any link
in these files is missing the site's Associates tag. The same file lives in the ThemisReviews and
ToolboxTop10 repos; the differences between the sites are passed in, not coded here.
"""
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from xml.sax.saxutils import escape as xml_escape

AMAZON_URL = re.compile(r"""https?://(?:[\w-]+\.)*(?:amazon\.[a-z.]+|amzn\.[a-z]+|a\.co)/[^\s"'`<>)\]\\]*""", re.I)
IMAGE_HOSTS = ("m.media-amazon.com", "images-amazon.com", "ssl-images-amazon.com")
FEED_LIMIT = 100


def is_tagged(url, tag):
    """True when the URL's query carries exactly our Associates tag."""
    return parse_qs(urlparse(url).query).get("tag", []) == [tag]


def _money(v):
    return f"${v:,.2f}" if isinstance(v, (int, float)) else "n/a"


def _cell(v):
    """Text safe for a markdown table cell."""
    return " ".join(str(v if v is not None else "").split()).replace("|", "\\|")


def _link_text(v):
    return _cell(v).replace("[", "(").replace("]", ")")


def _awards(p):
    """ThemisReviews twins list awards; ToolboxTop10 twins carry one award string."""
    if p.get("awards"):
        return list(p["awards"])
    return [p["award"]] if p.get("award") else []


def _changes(twin):
    """[(date, text)] from either site's change log shape."""
    out = []
    for c in twin.get("changes", []):          # ThemisReviews: {"date", "notes": [...]}
        notes = c.get("notes") or []
        if c.get("date") and notes:
            out.append((c["date"], " ".join(notes)))
    for c in twin.get("changelog", []):        # ToolboxTop10: {"date", "note"}
        if c.get("date") and c.get("note"):
            out.append((c["date"], c["note"]))
    return out


def _page_md(twin, cfg):
    """Markdown twin of one ranking page."""
    md = [f"# {twin['title']}", ""]
    if twin.get("subtitle"):
        md += [twin["subtitle"], ""]
    meta = [f"Data captured {twin['data_captured']} from Amazon listings"]
    if twin.get("protocol"):
        meta.append(f"protocol: {twin['protocol']['name']}")
    if twin.get("product_type"):
        meta.append(f"product type: {twin['product_type']}")
    md += ["; ".join(meta) + ". Prices, ratings and review counts change daily; check the listing before relying on a number.", "",
           f"Web page: {twin['page_url']}  ", f"Data (JSON): {twin['json_url']}  ", f"Data (CSV): {twin['csv_url']}", ""]
    qa = twin.get("quick_answer") or {}
    if qa.get("picks"):
        md += ["## Quick answer", ""]
        if qa.get("lead"):
            md += [qa["lead"], ""]
        for p in qa["picks"]:
            md.append(f"- {p['label']}: [{_link_text(p['name'])}]({p['amazon_url']}), {_money(p.get('price'))}, "
                      f"{p.get('rating')} stars ({p.get('reviews_count') or 0:,} reviews). {p.get('reason') or ''}".rstrip())
        for a in qa.get("avoid", []):
            md.append(f"- Skip: {a['name']}. {a.get('reason') or ''}".rstrip())
        md.append("")
    if twin.get("intro"):
        md += [twin["intro"], ""]
    md += ["## Ranking", "", "| Rank | Product | Price | Rating | Reviews | Score | Award |",
           "|---:|---|---:|---:|---:|---:|---|"]
    for p in twin["products"]:
        md.append(f"| {p.get('rank') or ''} | [{_link_text(p['brand'] + ' ' + p['model'])}]({p['amazon_url']}) | "
                  f"{_money(p.get('price'))} | {p.get('rating') or ''} | {p.get('reviews_count') or ''} | "
                  f"{p.get('score') if p.get('score') is not None else ''} | {_cell(', '.join(_awards(p)))} |")
    md += ["", f"Scores are 0-100 on published weights: {twin.get('scoring', {}).get('method_url', cfg['base'] + '/')}", ""]
    for p in twin["products"]:
        head = f"### {p.get('rank')}. {p['brand']} {p['model']}"
        if _awards(p):
            head += f" ({', '.join(_awards(p))})"
        md += [head, "", f"{p['name']}", "",
               f"Price {_money(p.get('price'))}, {p.get('rating') or 'n/a'} stars from {p.get('reviews_count') or 'n/a'} "
               f"Amazon reviews, score {p.get('score')}." + (f" {p['bought_last_month']}." if p.get("bought_last_month") else ""), ""]
        if p.get("verdict"):
            md += [p["verdict"], ""]
        if p.get("best_for"):
            md += [f"Best for: {p['best_for']}", ""]
        if p.get("works_with"):
            md += [f"Works with: {', '.join(p['works_with'])}" + (f" ({p['works_with_note']})" if p.get("works_with_note") else ""), ""]
        if p.get("pros"):
            md += ["Pros:", ""] + [f"- {x}" for x in p["pros"]] + [""]
        if p.get("cons"):
            md += ["Cons:", ""] + [f"- {x}" for x in p["cons"]] + [""]
        specs = {k: v for k, v in (p.get("specs") or {}).items() if v not in (None, "")}
        if specs:
            md += ["Specs: " + "; ".join(f"{k.replace('_', ' ')}: {v}" for k, v in specs.items()), ""]
        md += [f"Buy on Amazon: {p['amazon_url']}  ", f"Review: {p['page_url']}", ""]
    if twin.get("avoid"):
        md += ["## Listing to avoid", ""]
        for a in twin["avoid"]:
            md += [f"### {a['brand']} {a['model']}", "", a["name"], ""]
            if a.get("flag"):
                md += [f"Why we flag it: {a['flag']}", ""]
            if a.get("verdict"):
                md += [a["verdict"], ""]
            md += [f"- {r}" for r in a.get("reasons", [])] + ([""] if a.get("reasons") else [])
            md += [f"Amazon listing: {a['amazon_url']}", ""]
    if twin.get("buyers_guide"):
        md += ["## Buyer's guide", ""]
        for qa in twin["buyers_guide"]:
            if isinstance(qa, dict) and qa.get("q"):
                md += [f"### {qa['q']}", "", qa.get("a", ""), ""]
    ch = sorted(_changes(twin), reverse=True)
    if ch:
        md += ["## What changed", ""] + [f"- {d}: {t}" for d, t in ch] + [""]
    md += ["---", "", twin.get("affiliate_disclosure", ""), "", cfg["link_note"], ""]
    return "\n".join(md)


def build(out, brand, base, tag, link_note, description, mcp_url=None):
    """Write every file listed in the module docstring into `out` (docs/). Returns a stats dict.
    mcp_url: the site's public MCP server (site.json "mcp_endpoint"); listed in llms.txt, index.json,
    openapi.json and the api-catalog when set.
    Raises SystemExit if a twin lacks a tagged amazon_url or any written Amazon link is untagged."""
    out = Path(out)
    cfg = {"base": base, "link_note": link_note}
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    problems, written = [], []
    if mcp_url:
        index["mcp_server"] = {"url": mcp_url, "transport": "streamable-http", "auth": "none",
                               "tools": "search_products, get_ranking, compare_products, list_categories"}
        (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        llms_path = out / "llms.txt"
        llms_text = llms_path.read_text(encoding="utf-8")
        section = ("## MCP server\n\n"
                   f"- [{brand} MCP server]({mcp_url}): remote MCP server (Streamable HTTP, no sign-in) with tools "
                   "to search every ranked product by keyword and filters, get a full ranking page, compare products "
                   "and list the ranking pages. Every result includes the tagged amazon_url and the review_url.\n\n")
        if "## MCP server" not in llms_text and "## Site" in llms_text:
            llms_path.write_text(llms_text.replace("## Site", section + "## Site", 1), encoding="utf-8")

    def write(name, text):
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        written.append(path)

    twins = []
    for row in index["pages"]:
        twin = json.loads((out / Path(urlparse(row["json"]).path).name).read_text(encoding="utf-8"))
        for p in twin.get("products", []) + twin.get("avoid", []):
            if not p.get("amazon_url") or not is_tagged(p["amazon_url"], tag):
                problems.append(f"{twin['slug']}: {p.get('asin')} amazon_url {p.get('amazon_url')!r}")
        twins.append(twin)
    if problems:
        raise SystemExit("agent_extras: products without a tagged amazon_url:\n  " + "\n  ".join(problems[:30]))

    # products.json: one row per ASIN, newest capture wins for the numbers
    prods = {}
    for twin in twins:
        page = {"page_title": twin["title"], "page_url": twin["page_url"], "json_url": twin["json_url"],
                "data_captured": twin["data_captured"]}
        if twin.get("protocol"):
            page["protocol"] = twin["protocol"]["name"]
        if twin.get("product_type"):
            page["product_type"] = twin["product_type"]
        for listname, items in (("ranked", twin["products"]), ("avoid", twin.get("avoid", []))):
            for p in items:
                row = prods.setdefault(p["asin"], {"asin": p["asin"], "ranked_on": [], "avoid_on": [], "_date": ""})
                if twin["data_captured"] >= row["_date"]:
                    row.update({k: p.get(k) for k in ("name", "brand", "model", "price", "currency", "rating",
                                                     "reviews_count", "bought_last_month", "image", "amazon_url")})
                    for k in ("works_with", "works_without"):
                        if k in p:
                            row[k] = p[k]
                    row["_date"] = twin["data_captured"]
                if listname == "ranked":
                    row["ranked_on"].append({**page, "rank": p.get("rank"), "score": p.get("score"),
                                             "awards": _awards(p), "page_url": p.get("page_url", twin["page_url"])})
                else:
                    row["avoid_on"].append({**page, "flag": p.get("flag"), "page_url": p.get("page_url", twin["page_url"])})
    rows = []
    for row in prods.values():
        row["data_captured"] = row.pop("_date")
        row["ranked_on"].sort(key=lambda r: (r["rank"] or 99, r["page_title"]))
        rows.append(row)
    rows.sort(key=lambda r: (-(len(r["ranked_on"])), min((x["rank"] or 99 for x in r["ranked_on"]), default=99), r["asin"]))
    newest = max((t["data_captured"] for t in twins), default=index.get("updated"))
    write("products.json", json.dumps({
        "site": brand, "url": f"{base}/", "updated": newest, "product_count": len(rows),
        "description": "Every product ranked or flagged on the site, one row per Amazon ASIN. ranked_on lists "
                       "each page that ranks it (rank, 0-100 score, awards); avoid_on lists pages that warn against "
                       "it. Price, rating and review count are from the newest capture (data_captured).",
        "how_to_link": link_note, "products": rows}, ensure_ascii=False, separators=(",", ":")) + "\n")

    # markdown twins + llms-full.txt
    mds = []
    for twin in twins:
        text = _page_md(twin, cfg)
        write(f"{twin['slug']}.md", text)
        mds.append(text)
    llms = (out / "llms.txt").read_text(encoding="utf-8")
    write("llms-full.txt", llms.rstrip() + "\n\n" + "\n\n".join(mds))

    # changes.json + Atom feed
    changes = [{"date": d, "page_title": t["title"], "page_url": t["page_url"], "json_url": t["json_url"], "note": n}
               for t in twins for d, n in _changes(t)]
    changes.sort(key=lambda c: (c["date"], c["page_title"]), reverse=True)
    write("changes.json", json.dumps({"site": brand, "updated": newest, "count": len(changes),
                                      "description": "Dated change notes from every ranking page, newest first.",
                                      "changes": changes}, ensure_ascii=False, separators=(",", ":")) + "\n")
    entries = []
    for i, c in enumerate(changes[:FEED_LIMIT]):
        entries.append(
            "<entry>"
            f"<title>{xml_escape(c['page_title'])}: updated {c['date']}</title>"
            f"<link href=\"{xml_escape(c['page_url'])}\"/>"
            f"<id>{xml_escape(c['page_url'])}#change-{c['date']}-{i}</id>"
            f"<updated>{c['date']}T12:00:00Z</updated>"
            f"<summary>{xml_escape(c['note'])}</summary></entry>")
    feed_updated = changes[0]["date"] if changes else newest
    write("feed.xml",
          '<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom">'
          f"<title>{xml_escape(brand)}: what changed</title><id>{base}/feed.xml</id>"
          f'<link rel="self" href="{base}/feed.xml"/><link href="{base}/"/>'
          f"<updated>{feed_updated}T12:00:00Z</updated><author><name>{xml_escape(brand)}</name></author>\n"
          + "\n".join(entries) + "\n</feed>\n")

    # OpenAPI + RFC 9727 api-catalog
    get = lambda summary: {"get": {"summary": summary, "responses": {"200": {"description": "OK"}}}}  # noqa: E731
    openapi = {
        "openapi": "3.1.0",
        "info": {"title": f"{brand} data", "version": newest,
                 "description": f"{description} Static, read-only JSON files, regenerated on every site build. "
                                "No key or sign-up. " + link_note
                                + (f" A remote MCP server with search tools over the same data is at {mcp_url}." if mcp_url else "")},
        "servers": [{"url": base}],
        "paths": {
            "/index.json": get("Site index: every ranking page with its picks and capture date"),
            "/products.json": get("Every product on the site, one row per ASIN, with the pages that rank or flag it"),
            "/{slug}.json": {"get": {"summary": "One ranking page: ranked products, scores, specs, pros, cons, avoid pick",
                                     "parameters": [{"name": "slug", "in": "path", "required": True,
                                                     "schema": {"type": "string"},
                                                     "description": "Page slug from index.json pages[].slug"}],
                                     "responses": {"200": {"description": "OK"}}}},
            "/{slug}.md": {"get": {"summary": "The same ranking page as markdown",
                                   "parameters": [{"name": "slug", "in": "path", "required": True,
                                                   "schema": {"type": "string"}}],
                                   "responses": {"200": {"description": "OK"}}}},
            "/changes.json": get("Dated change notes from every page, newest first"),
            "/llms.txt": get("llms.txt index"),
            "/llms-full.txt": get("llms.txt plus every page as markdown"),
        }}
    write("openapi.json", json.dumps(openapi, ensure_ascii=False, indent=1) + "\n")
    write(".well-known/api-catalog", json.dumps({"linkset": [{
        "anchor": f"{base}/",
        "service-desc": [{"href": f"{base}/openapi.json", "type": "application/vnd.oai.openapi+json"}],
        "service-doc": [{"href": f"{base}/llms.txt", "type": "text/plain"}],
        "item": [{"href": f"{base}/index.json", "type": "application/json"},
                 {"href": f"{base}/products.json", "type": "application/json"},
                 {"href": f"{base}/changes.json", "type": "application/json"},
                 {"href": f"{base}/feed.xml", "type": "application/atom+xml"}]
                + ([{"href": mcp_url, "type": "application/json", "title": "MCP server (Streamable HTTP)"}] if mcp_url else [])}]},
        indent=1) + "\n")

    # Final gate: every Amazon link in every file written here carries our tag.
    links = 0
    for path in written:
        for u in AMAZON_URL.findall(path.read_text(encoding="utf-8")):
            if any(urlparse(u).netloc.lower().endswith(h) for h in IMAGE_HOSTS):
                continue
            links += 1
            if not is_tagged(u, tag):
                problems.append(f"{path.name}: {u}")
    if problems:
        raise SystemExit("agent_extras: untagged Amazon links:\n  " + "\n  ".join(problems[:30]))
    return {"products": len(rows), "markdown": len(mds), "changes": len(changes), "amazon_links": links}
