#!/usr/bin/env python3
"""ToolTop10 static site generator.

Reads data/site.json + data/<category>.json, scores and ranks each product on a
single 100-point scale, then writes a static site into docs/ (served by GitHub Pages).

No third-party dependencies. Run:  python build.py
"""
import struct
import csv
import datetime
import json
import math
import re
import html
import urllib.parse
from pathlib import Path

import price_tracker  # price-tracker hub, monthly reports and data downloads (same folder)
import best_of  # Best of 2026 table: live awards until the freeze, then data/best-of-2026.json (same folder)
import analytics_gate  # Cloudflare Web Analytics, off in restricted regions (same file in both site repos)
import policy_text  # wording of the privacy policy and terms (same file in both site repos)
import request_form  # home-page request form that posts to the site-requests Worker (same folder)
import listing_age  # review counts weighted by how long a listing has been on Amazon (same folder)
import sys
import agent_extras  # products.json, .md twins, llms-full, changes feed, OpenAPI (same folder)
import react_home  # the home page (React app in home/), rebuilt from this build's data

ROOT = Path(__file__).parent
DATA = ROOT / "data"
OUT = ROOT / "docs"
ASSETS = OUT / "assets"


# ----------------------------------------------------------------------------- data
def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


# ------------------------------------------------------------------- price history
# data/price-history.json: {asin: [[date, price], ...]}. Every build records each
# product's current price under its category's data_captured date, so each refresh
# adds a point automatically. Seeded from git history by scripts/seed_price_history.py.
PRICE_HISTORY = {}


def record_prices(site):
    path = DATA / "price-history.json"
    hist = {a: dict(v) for a, v in json.loads(path.read_text(encoding="utf-8")).items()} if path.exists() else {}
    before = json.dumps(hist, sort_keys=True)
    for c in site["categories"]:
        cat = load(f"{c['slug']}.json")
        for p in cat["products"] + cat.get("avoid", []):
            if isinstance(p.get("price"), (int, float)):
                hist.setdefault(p["asin"], {})[price_date(cat, site, p)] = p["price"]
    PRICE_HISTORY.clear()
    PRICE_HISTORY.update({a: sorted(d.items()) for a, d in hist.items()})
    if json.dumps(hist, sort_keys=True) != before:
        lines = [f"  {json.dumps(a)}: {json.dumps(v)}" for a, v in sorted(PRICE_HISTORY.items())]
        path.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")


def price_note(p):
    """'Lowest in our checks' line, shown once a product has 2+ dated captures."""
    pts = PRICE_HISTORY.get(p["asin"], [])
    if len(pts) < 2 or not isinstance(p.get("price"), (int, float)):
        return ""
    low = min(v for _, v in pts)
    since = _short_date(pts[0][0])
    if all(v == p["price"] for _, v in pts):
        n = "both" if len(pts) == 2 else f"all {len(pts)}"
        return f'<div class="lowprice">Same price in {n} of our checks since {since}</div>'
    if p["price"] <= low:
        return f'<div class="lowprice best">Lowest price in our {len(pts)} checks since {since}</div>'
    low_date = max(d for d, v in pts if v == low)
    return (f'<div class="lowprice">Lowest in our checks: {money(low)} on {_short_date(low_date)}'
            f'</div>')


def amazon_url(asin, tag, domain):
    base = f"https://{domain}/dp/{asin}"
    return f"{base}?tag={tag}&linkCode=ll1" if tag else base


def live_retailers(site):
    """Non-Amazon retailers from site.json `retailers` that are switched on and have a
    link template. Stays empty until a program approves us, so nothing renders."""
    return [(key, r) for key, r in site.get("retailers", {}).items()
            if not key.startswith("_") and r.get("enabled") and r.get("link_template")]


def retailer_url(template, product_url):
    # Impact and CJ deep links wrap the plain product URL, URL-encoded, in a tracking link.
    return template.replace("{url}", urllib.parse.quote(product_url, safe=""))


def render_also_at(p, site):
    """'Also at Walmart · Lowe's' under a buy button, from the product's optional
    `retailers` field ({"walmart": "https://www.walmart.com/ip/..."})."""
    links = []
    for key, r in live_retailers(site):
        product_url = (p.get("retailers") or {}).get(key)
        if product_url:
            links.append(f'<a href="{esc(retailer_url(r["link_template"], product_url))}" target="_blank" '
                         f'rel="sponsored nofollow noopener">{esc(r["name"])}</a>')
    return f'<div class="also-at tiny">Also at {" &middot; ".join(links)}</div>' if links else ""


def retailer_names(site):
    return ["Amazon"] + [r["name"] for _, r in live_retailers(site)]


def social_links(site):
    """Footer links to the ToolboxTop10 social accounts (data/site.json "socials")."""
    return "".join(f' &middot; <a href="{esc(s["href"])}" target="_blank" rel="noopener">{esc(s["text"])}</a>'
                   for s in site.get("socials", []))


def commission_phrase(site):
    names = [esc(n) for n in retailer_names(site)]
    if len(names) == 1:
        return "an Amazon Associates commission"
    return f"a commission from {', '.join(names[:-1])} or {names[-1]}"


# --------------------------------------------------------------------------- scoring
def feature_score(features, fweights):
    return min(1.0, sum(fweights.get(k, 0) for k, on in features.items() if on))


def score_product(p, cat):
    w = cat["weights"]
    rating_s = p["rating"] / 5.0
    # A listing under two years old has its review count scaled up (at most 2x); see listing_age.py.
    # Full review credit at 200 reviews (or the page's lower ceiling); see listing_age.py.
    reviews_s, mult = listing_age.review_subscore(p, cat, 60000)
    feat_s = feature_score(p["features"], cat["feature_weights"])
    composite = w["rating"] * rating_s + w["reviews"] * reviews_s + w["features"] * feat_s
    # Kept for the "Why this score" breakdown on each card: (label, weight, 0-1 sub-score).
    p["score_parts"] = [("Star rating", w["rating"], rating_s),
                        ("Number of reviews" + (f" (counted {mult:.1f}x, newer listing)" if mult > 1 else ""),
                         w["reviews"], reviews_s),
                        ("Features", w["features"], feat_s)]
    return round(composite * 100)


KIT_MARGIN = 5  # a kit takes Best Overall from a higher-scoring bare tool only within this many points


def rank_products(cat):
    for p in cat["products"]:
        p["score"] = score_product(p, cat)
    ranked = sorted(cat["products"], key=lambda p: (-p["score"], -p["reviews_count"]))
    for i, p in enumerate(ranked, 1):
        p["rank"] = i
    cap = cat.get("budget_cap", 60)
    # Badges follow the scores. force_overall / force_budget still override them, but no page
    # uses one today: a pin goes stale as soon as prices and reviews move, so add one only for a
    # result that makes no sense, and say why in that product's verdict.
    forced_overall = next((p for p in ranked if p.get("force_overall")), None)
    forced_budget = next((p for p in ranked if p.get("force_budget")), None)
    # Best Overall: the top score among picks with enough stars and reviews (listing_age.py).
    # A ready-to-use kit (battery and charger included) is preferred over a tool-only unit when
    # it scores within KIT_MARGIN points of that top score.
    eligible = listing_age.overall_eligible(ranked)
    top = eligible[0]
    kit = next((p for p in eligible if p["features"].get("kit")), None)
    overall = forced_overall or (kit if kit and top["score"] - kit["score"] <= KIT_MARGIN else top)
    # Best Budget: the top score at or under the page's price cap that costs less than Best Overall
    # (kits first, as above).
    cheap = [p for p in ranked if p["price"] <= cap and p["price"] < overall["price"]]
    budget_pool = [p for p in cheap if p["features"].get("kit")] or cheap
    budget = forced_budget or (budget_pool[0] if budget_pool else None)
    if budget is overall:
        budget = None
    # Money No Object: the product flagged "premium" in the data. It only shows when it costs
    # more than Best Overall and holds no other badge.
    premium = next((p for p in ranked if p.get("premium")), None)
    if premium and (premium is overall or premium is budget or premium["price"] <= overall["price"]):
        premium = None
    for p in ranked:
        p["badge"] = None
        p["badge_kind"] = None
    overall["badge"] = "Best Overall"
    overall["badge_kind"] = "overall"
    if budget:
        budget["badge"] = "Best Budget"
        budget["badge_kind"] = "budget"
    if premium:
        premium["badge"] = "Money No Object"
        premium["badge_kind"] = "premium"
    return ranked, overall, budget, premium


# --------------------------------------------------------------------------- helpers
def esc(s):
    return html.escape(str(s)) if s is not None else ""



AMZ_SIZE_RE = re.compile(r"(\._[^/]*_)?\.(jpg|jpeg|png)$", re.I)


def thumb(url, size=320):
    """On-page product image at `size` px on the long side. Cards show images at 96 to 150 CSS px,
    so Amazon's 1000 to 1500 px originals cost 5 to 8 times the bytes for no visible gain. JSON-LD,
    share images and the agent JSON keep the full-size URL."""
    if not url or "m.media-amazon.com/images/I/" not in url:
        return url
    return AMZ_SIZE_RE.sub(lambda m: f"._AC_US{size}_.{m.group(2)}", url)


def money(v):
    return f"${v:,.2f}".rstrip("0").rstrip(".") if v == int(v) else f"${v:,.2f}"


def stars(rating):
    pct = round(rating / 5 * 100)
    return (f'<span class="stars" role="img" style="--pct:{pct}%" '
            f'aria-label="{rating} out of 5 stars"></span>')


# Fallback schema (cordless drills / impact drivers). Categories may override via
# "spec_fields" (card grid) and "table_columns" (comparison table) in their JSON.
DEFAULT_SPEC_FIELDS = [
    {"key": "voltage", "label": "Voltage"}, {"key": "chuck", "label": "Chuck"},
    {"key": "max_rpm", "label": "Max speed"}, {"key": "speeds", "label": "Transmission"},
    {"key": "torque", "label": "Torque"}, {"key": "clutch", "label": "Clutch"},
    {"key": "battery", "label": "Battery"}, {"key": "weight", "label": "Weight"},
]
DEFAULT_TABLE_COLUMNS = [
    {"key": "voltage", "label": "Voltage"}, {"key": "max_rpm", "label": "Max speed"},
    {"key": "chuck", "label": "Chuck"}, {"key": "brushless", "label": "Brushless", "type": "bool"},
]


def spec_rows(specs, fields):
    out = []
    for f in fields:
        key, label = f["key"], f["label"]
        v = specs.get(key)
        if v is None or v == "":
            v = "&mdash;"
        elif key == "max_rpm" and isinstance(v, (int, float)):
            v = f"{v:,} rpm"
        else:
            v = esc(v)
        out.append(f'<div class="spec"><dt>{esc(label)}</dt><dd>{v}</dd></div>')
    return "\n".join(out)


# --------------------------------------------------------------------------- render
def render_hero_card(p, site, cat):
    url = amazon_url(p["asin"], site["affiliate_tag"], site["amazon_domain"])
    return f"""
    <a class="hero-card {esc(p['badge_kind'])}" {data_attrs(p, award=p['badge'])}
       href="{url}" target="_blank" rel="sponsored nofollow noopener">
      <span class="hero-tag">{esc(p['badge'])}</span>
      <img src="{esc(thumb(p['image']))}" alt="{esc(p['name'])}" loading="lazy">
      <div class="hero-body">
        {best_of.ribbons(p['asin'], link=False)}
        <div class="hero-brand">{esc(p['brand'])}</div>
        <div class="hero-name">{esc(p['name'])}</div>
        <div class="hero-meta">{stars(p['rating'])} <b>{p['rating']}</b>
          <span class="muted">({p['reviews_count']:,})</span></div>
        <div class="hero-price">{money(p['price'])}</div>
        <span class="btn">View on Amazon &rarr;</span>
      </div>
    </a>"""


def render_breakdown(p, cat):
    """Collapsible per-factor breakdown that adds up to the card's 0-100 score."""
    parts = [x for x in p.get("score_parts", []) if x[1]]
    # Whole points per factor that add up exactly to the rounded score (largest remainder).
    raw = [w * sub * 100 for _, w, sub in parts]
    pts = [math.floor(v) for v in raw]
    for i in sorted(range(len(raw)), key=lambda i: raw[i] - pts[i], reverse=True)[:max(0, p["score"] - sum(pts))]:
        pts[i] += 1
    rows = []
    for (label, weight, sub), pt in zip(parts, pts):
        rows.append(f'<li><span class="bd-label">{esc(label)} <i>{round(weight * 100)}% of score</i></span>'
                    f'<span class="bd-bar"><span style="width:{round(sub * 100)}%"></span></span>'
                    f'<span class="bd-num">{round(sub * 100)}/100 &rarr; <b>{pt}</b> pts</span></li>')
    fw = cat.get("feature_weights", {})
    has = [k for k in fw if p["features"].get(k)]
    lacks = [k for k in fw if not p["features"].get(k)]
    feat = ""
    if fw:
        fmt = lambda ks: ", ".join(esc(FEATURE_PROSE.get(k, k.replace("_", " "))) for k in ks)
        if not lacks:
            feat = f"<b>Has every feature we score:</b> {fmt(has)}."
        else:
            feat = (f"<b>Has:</b> {fmt(has)}. " if has else "") + f"<b>Missing:</b> {fmt(lacks)}."
        feat = f'<p class="bd-feat">{feat}</p>'
    return (f'<details class="breakdown"><summary>Why this score</summary>'
            f'<ul>{"".join(rows)}</ul>{feat}'
            f'<p class="bd-total">Total: <b>{p["score"]}</b>/100. '
            f'<a href="#howwerank">How the score works</a></p></details>')


def render_card(p, site, spec_fields, cat=None):
    url = amazon_url(p["asin"], site["affiliate_tag"], site["amazon_domain"])
    badge = (f'<span class="badge {esc(p["badge_kind"])}">{esc(p["badge"])}</span>'
             if p["badge"] else "")
    pros = "\n".join(f"<li>{esc(x)}</li>" for x in p["pros"])
    cons = "\n".join(f"<li>{esc(x)}</li>" for x in p["cons"])
    return f"""
    <article class="card" id="{esc(p['asin'])}" {data_attrs(p, award=p['badge'])}>
      <div class="rank">#{p['rank']}</div>
      <div class="card-head">
        <div class="card-img"><img src="{esc(thumb(p['image']))}" alt="{esc(p['name'])}" loading="lazy"></div>
        <div class="card-title">
          {best_of.ribbons(p['asin'])}
          {badge}
          <div class="brand">{esc(p['brand'])}</div>
          <h3>{esc(p['name'])}</h3>
          <div class="rate">{stars(p['rating'])} <b>{p['rating']}</b>
            <span class="muted">{p['reviews_count']:,} reviews</span></div>
          <div class="scorebar"><span style="width:{p['score']}%"></span>
            <em>Score {p['score']}/100</em></div>
          {render_breakdown(p, cat) if cat else ""}
        </div>
        <div class="card-buy">
          <div class="price">{money(p['price'])}</div>
          {price_note(p)}
          <a class="btn" href="{url}" target="_blank" rel="sponsored nofollow noopener">Check price on Amazon</a>{render_also_at(p, site)}
          <div class="tiny muted">{esc(p.get('bought',''))}</div>
        </div>
      </div>
      <p class="verdict">{esc(p['verdict'])}</p>
      {render_fit(p)}
      <dl class="specs">{spec_rows(p['specs'], spec_fields)}</dl>
      <div class="pc">
        <div class="pros"><h4>Pros</h4><ul>{pros}</ul></div>
        <div class="cons"><h4>Cons</h4><ul>{cons}</ul></div>
      </div>
    </article>"""


def _table_cell(p, col):
    key = col["key"]
    if col.get("type") == "bool":
        return "Yes" if p["features"].get(key) else "No"
    v = p["specs"].get(key)
    if v is None or v == "":
        return "&mdash;"
    if key == "max_rpm" and isinstance(v, (int, float)):
        return f"{v:,}"
    return esc(v)


def render_table(ranked, avoid, site, columns):
    heads = "".join(f"<th>{esc(c['label'])}</th>" for c in columns)
    head = (f"<tr><th>#</th><th>Tool</th><th>Price</th><th>Rating</th>"
            f"<th>Reviews</th>{heads}<th>Score</th></tr>")
    rows = []
    for p in ranked:
        cells = "".join(
            f'<td class="{"c" if c.get("type") == "bool" else ""}">{_table_cell(p, c)}</td>'
            for c in columns)
        rows.append(
            f'<tr data-brand="{esc(p["brand"])}"><td class="c">{p["rank"]}</td>'
            f'<td><a href="#{p["asin"]}">{esc(p["brand"])} {esc(p["model"])}</a></td>'
            f'<td>{money(p["price"])}</td>'
            f'<td class="c">{p["rating"]}</td>'
            f'<td class="c">{p["reviews_count"]:,}</td>'
            f'{cells}'
            f'<td class="c"><b>{p["score"]}</b></td></tr>')
    for a in avoid:
        rows.append(
            f'<tr class="avoid-row"><td class="c">&#10005;</td>'
            f'<td><a href="#avoid-{a["asin"]}">{esc(a["brand"])} {esc(a["model"])}</a></td>'
            f'<td>{money(a["price"])}</td>'
            f'<td class="c">{a["rating"]}</td>'
            f'<td class="c">{a["reviews_count"]:,}</td>'
            f'<td class="c" colspan="{len(columns)}">{esc(a.get("flag", "Avoid"))}</td>'
            f'<td class="c"><b>AVOID</b></td></tr>')
    return f'<div class="tablewrap"><table>{head}{"".join(rows)}</table></div>'


def render_table_filters(ranked):
    """Brand filter chips for the comparison table (wired up by TABLE_JS)."""
    brands = sorted(set(p["brand"] for p in ranked), key=lambda b: (b.lower(), b))
    if len(brands) < 2:
        return ""
    chips = "".join(f'<button type="button" data-brand="{esc(b)}">{esc(b)}</button>' for b in brands)
    return (f'<div class="tfilter" hidden><span class="muted">Brand:</span>'
            f'<button type="button" class="on" data-brand="">All</button>{chips}</div>')


# Click a column header to sort the comparison table; brand chips filter rows.
# Without JS the static table (ranked by score) is unchanged. Avoid rows stay last.
TABLE_JS = r"""<script>(function(){
var sec=document.getElementById('compare');if(!sec)return;var t=sec.querySelector('table');if(!t)return;
var rows=function(){return Array.prototype.slice.call(t.rows,1)};
function val(td){var x=td.textContent.trim().replace(/[$,]/g,'');if(x===''||x==='—')return null;
var m=x.match(/^(\d+)[ -]+(\d+)\/(\d+)/);if(m)return +m[1]+m[2]/m[3];
m=x.match(/^(\d+)\/(\d+)/);if(m)return m[1]/m[2];
var n=parseFloat(x);return isNaN(n)?x.toLowerCase():n}
var ths=t.rows[0].cells;
Array.prototype.forEach.call(ths,function(th,i){if(i===1)return;
var b=document.createElement('button');b.type='button';b.className='sortbtn';b.textContent=th.textContent;
th.textContent='';th.appendChild(b);
b.addEventListener('click',function(){
var asc=th.getAttribute('aria-sort')?th.getAttribute('aria-sort')!=='ascending':(i===0||i===2);
Array.prototype.forEach.call(ths,function(h){h.removeAttribute('aria-sort')});
th.setAttribute('aria-sort',asc?'ascending':'descending');
var rs=rows(),keep=rs.filter(function(r){return !r.classList.contains('avoid-row')}),
av=rs.filter(function(r){return r.classList.contains('avoid-row')});
keep.sort(function(a,c){var x=val(a.cells[i]),y=val(c.cells[i]);
if(x===null&&y===null)return 0;if(x===null)return 1;if(y===null)return -1;
var r=(typeof x===typeof y)?(x<y?-1:x>y?1:0):(typeof x==='number'?-1:1);return asc?r:-r});
keep.concat(av).forEach(function(r){r.parentNode.appendChild(r)})})});
var f=sec.querySelector('.tfilter');if(!f)return;f.hidden=false;
f.addEventListener('click',function(e){var b=e.target.closest('button');if(!b)return;
Array.prototype.forEach.call(f.children,function(c){c.classList&&c.classList.toggle('on',c===b)});
var want=b.getAttribute('data-brand');
rows().forEach(function(r){if(r.classList.contains('avoid-row'))return;
r.hidden=!!want&&r.getAttribute('data-brand')!==want})})})();</script>"""


def render_feature_weights(cat):
    fw = sorted(cat.get("feature_weights", {}).items(), key=lambda kv: -kv[1])
    if not fw:
        return ""
    prose = lambda k: re.sub(r" \(.*\)$", "", FEATURE_PROSE.get(k, k.replace("_", " ")))
    parts = ", ".join(f"{esc(prose(k))} ({round(v * 100)}%)" for k, v in fw)
    ceil = listing_age.review_ceiling(cat, 60000)
    return (f"<p>The features score is built from {parts}, capped at 100. The review-count score "
            f"is on a log scale, so each tenfold jump in reviews adds the same amount, and {ceil:,} or "
            f"more reviews gets full marks. A listing under two years old with at least 30 reviews has its count "
            f"scaled up for the shorter time it has had to collect them, never more than double. "
            f"Open <b>Why this score</b> on any tool to see its numbers.</p>")


def render_changes(cat):
    """Last few dated changelog entries from the category JSON, newest first."""
    log = sorted(cat.get("changelog", []), key=lambda e: e["date"], reverse=True)[:3]
    if not log:
        return ""
    items = "".join(
        f'<li><time datetime="{esc(e["date"])}">{_short_date(e["date"])}</time> {esc(e["note"])}</li>'
        for e in log)
    return f"""
  <section class="changes" id="changes">
    <h2>What changed</h2>
    <p class="muted">We re-check every listing on this page on a rotation. The most recent changes:</p>
    <ul>{items}</ul>
  </section>"""


def _short_date(iso):
    d = datetime.date.fromisoformat(iso)
    return f"{d:%b} {d.day}, {d.year}"


def render_avoid(avoid, site):
    if not avoid:
        return ""
    cards = []
    for a in avoid:
        url = amazon_url(a["asin"], site["affiliate_tag"], site["amazon_domain"])
        reasons = "\n".join(f"<li>{esc(r)}</li>" for r in a["reasons"])
        cards.append(f"""
      <article class="avoid-card" id="avoid-{esc(a['asin'])}" {data_attrs(a, avoid="true")}>
        <span class="avoid-flag">&#10005; Avoid</span>
        <div class="avoid-head">
          <div class="card-img"><img src="{esc(thumb(a['image']))}" alt="{esc(a['name'])}" loading="lazy"></div>
          <div class="card-title">
            <div class="brand">{esc(a['brand'])}</div>
            <h3>{esc(a['name'])}</h3>
            <div class="rate">{stars(a['rating'])} <b>{a['rating']}</b>
              <span class="muted">{a['reviews_count']:,} reviews</span> &nbsp;
              <span class="muted">{money(a['price'])}</span></div>
          </div>
        </div>
        <p class="verdict"><b>{esc(a['verdict'])}</b></p>
        <div class="reasons"><h4>Why we'd skip it</h4><ul>{reasons}</ul></div>
        <a class="btn ghost" href="{url}" target="_blank" rel="sponsored nofollow noopener">See the listing on Amazon (so you recognize it)</a>
      </article>""")
    return f"""
  <section class="avoid" id="avoid">
    <h2>Tools to avoid</h2>
    <p class="avoid-lead">Not everything in the search results deserves your money.
    This one would rank dead last on our scale — here's the listing to walk past, and exactly why.</p>
    {''.join(cards)}
  </section>"""


def quick_answer(site, cat, overall, budget, premium, avoid):
    """The page's answer in a few dated lines: Best Overall, Best Budget and Money No Object with
    price, rating and a one-line reason, plus the tool to avoid. Shown at the top of the page and
    copied into the JSON and markdown twins, so a person or an agent gets the answer up front."""
    picks, seen = [], set()
    for label, p in (("Best Overall", overall), ("Best Budget", budget), ("Money No Object", premium)):
        if not p or p["asin"] in seen:
            continue
        seen.add(p["asin"])
        picks.append({"label": label, "asin": p["asin"], "name": f"{p['brand']} {p['model']}",
                      "price": p.get("price"), "rating": p.get("rating"), "reviews_count": p.get("reviews_count"),
                      "reason": p.get("verdict") or p.get("best_for"),
                      "amazon_url": amazon_url(p["asin"], site["affiliate_tag"], site["amazon_domain"])})
    skip = [{"asin": a["asin"], "name": f"{a['brand']} {a['model']}", "reason": a.get("verdict"),
             "amazon_url": amazon_url(a["asin"], site["affiliate_tag"], site["amazon_domain"])} for a in avoid]
    # Daily price passes stamp price_checked on each product; the audit date (cat_date) can be older.
    checked = [p.get("price_checked") for p in (overall, budget, premium) if p and p.get("price_checked")]
    as_of = max(checked) if checked else str(cat_date(cat, site))
    lead = ""
    if picks:
        top = picks[0]
        lead = (f"Our top pick is the {top['name']} at {money(top['price'])}, rated {top['rating']} stars "
                f"from {top['reviews_count']:,} Amazon reviews (prices checked {_short_date(as_of)}).")
    return {"as_of": as_of, "lead": lead, "picks": picks, "avoid": skip}


def render_quick_answer(qa):
    if not qa["picks"]:
        return ""
    rows = "".join(
        f'<li><b>{esc(p["label"])}:</b> <a href="{p["amazon_url"]}" target="_blank" rel="sponsored nofollow noopener">'
        f'{esc(p["name"])}</a>, {money(p["price"])}, {p["rating"]} stars ({p["reviews_count"]:,} reviews). '
        f'{esc(p["reason"] or "")}</li>' for p in qa["picks"])
    rows += "".join(f'<li><b>Skip:</b> <a href="#avoid-{esc(a["asin"])}">{esc(a["name"])}</a>. {esc(a["reason"] or "")}</li>'
                    for a in qa["avoid"])
    return f"""
  <section class="quick-answer" id="quick-answer" aria-label="Quick answer">
    <h2>Quick answer</h2>
    <p>{esc(qa['lead'])}</p>
    <ul>{rows}</ul>
  </section>"""


def render_guide(items):
    out = []
    for it in items:
        out.append(f"<details><summary>{esc(it['q'])}</summary>"
                   f"<p>{esc(it['a'])}</p></details>")
    return "\n".join(out)


def meta_desc(text, limit=157):
    """Trim to a clean, search-friendly meta description length at a word boundary."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",.;:—- ")
    return cut + "…"


# ------------------------------------------------------------- agent-readable layer
# Everything in this block is additive and invisible to people: data-* attributes on
# product cards, Product + WebPage nodes in the JSON-LD, a JSON twin of every ranking
# page (<slug>.json), a site index (index.json), llms.txt and explicit robots.txt
# allows for AI crawlers. No CSS or JS reads any of it. Regenerated on every build.
AI_CRAWLERS = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User",
               "anthropic-ai", "PerplexityBot", "Perplexity-User", "Google-Extended", "Applebot-Extended",
               "Amazonbot", "meta-externalagent", "DuckAssistBot", "CCBot", "cohere-ai", "YouBot", "MistralAI-User"]


def data_attrs(p, **extra):
    """Invisible data-* attributes for a product card so DOM-reading agents and browser
    extensions can pull the numbers without parsing text."""
    vals = {"asin": p.get("asin"), "brand": p.get("brand"), "model": p.get("model"), "rank": p.get("rank"),
            "price": p.get("price"), "rating": p.get("rating"), "reviews": p.get("reviews_count"),
            "score": p.get("score")}
    vals.update(extra)
    return " ".join(f'data-{k}="{esc(v)}"' for k, v in vals.items() if v not in (None, ""))


# Google's merchant listing rich results flag a Product "name" over 150 characters
# (Search Console: "Invalid string length in field 'name'"). Amazon titles often run longer,
# so the JSON-LD gets a trimmed copy and the build lists every name it had to trim.
LD_NAME_MAX = 150
LONG_NAMES = {}


def ld_name(p):
    """Product name for JSON-LD, cut at a clause or word break to fit LD_NAME_MAX."""
    name = p["name"].strip()
    if len(name) <= LD_NAME_MAX:
        return name
    LONG_NAMES[p.get("asin") or name] = name
    head = name[:LD_NAME_MAX + 1]
    cut = max(head.rfind(sep) for sep in (", ", " - ", " | ", "; ", " – ", " — "))
    if cut < LD_NAME_MAX // 2:
        cut = head.rfind(" ")
    return name[:cut if cut > 0 else LD_NAME_MAX].rstrip(" ,;:|-–—")


def warn_long_names():
    if LONG_NAMES:
        print(f"WARNING: {len(LONG_NAMES)} product name(s) over {LD_NAME_MAX} characters, trimmed in "
              f"the JSON-LD; shorten them in the data:")
        for asin, name in list(LONG_NAMES.items())[:10]:
            print(f"  {asin} ({len(name)}): {name[:90]}...")
        if len(LONG_NAMES) > 10:
            print(f"  ... and {len(LONG_NAMES) - 10} more")


def product_ld(p, site):
    """schema.org Product for one pick. Amazon's star rating is deliberately not emitted as
    aggregateRating (those are Amazon's ratings, not ours); it stays in the visible text,
    the data-* attributes and the JSON twin.
    No offers either: Google reserves price/Offer markup for pages that sell the product,
    and these pages link out to Amazon. The price stays in the visible text."""
    url = amazon_url(p["asin"], site["affiliate_tag"], site["amazon_domain"])
    out = {"@type": "Product", "name": ld_name(p), "brand": {"@type": "Brand", "name": p["brand"]},
           "model": p["model"], "sku": p["asin"], "image": p["image"], "url": url}
    if p.get("verdict"):
        out["description"] = p["verdict"]
    return out


def webpage_ld(site, canonical, title, cat, main_id):
    """WebPage node carrying the dates agents weight most: when the data was captured and
    when the page first went up."""
    base = f"https://{site['custom_domain']}"
    out = {"@context": "https://schema.org", "@type": "WebPage", "@id": canonical, "url": canonical,
           "name": title, "dateModified": cat_date(cat, site),
           "isPartOf": {"@type": "WebSite", "name": site["brand"], "url": f"{base}/"},
           "publisher": {"@type": "Organization", "name": site["brand"], "url": f"{base}/"},
           "mainEntity": {"@id": main_id}}
    first = min((c["date"] for c in cat.get("changelog", []) if c.get("date")), default=None)
    if first:
        out["datePublished"] = first
    return out


def _agent_product(p, site, canonical):
    return {"rank": p.get("rank"), "asin": p["asin"], "name": p["name"], "brand": p["brand"], "model": p["model"],
            "price": p.get("price"), "currency": "USD", "rating": p.get("rating"),
            "reviews_count": p.get("reviews_count"), "score": p.get("score"), "award": p.get("badge"),
            "best_for": p.get("best_for"), "bought_last_month": p.get("bought"), "verdict": p.get("verdict"),
            "pros": p.get("pros", []), "cons": p.get("cons", []), "specs": p.get("specs", {}),
            "features": p.get("features", {}), "image": p.get("image"),
            "amazon_url": amazon_url(p["asin"], site["affiliate_tag"], site["amazon_domain"]),
            "page_url": f"{canonical}#{p['asin']}"}


# --------------------------------------------------------------------------- CSV downloads
# Every category page offers <slug>.csv (top-right button) with the data it ranks; the home page
# offers ALL_CSV, every category's rows in one file. Same columns in both.
ALL_CSV = "toolboxtop10-data.csv"
CSV_ROWS = []          # filled by write_page_csv per category, written by write_all_csv
CSV_COLUMNS = ["page", "page_title", "page_url", "data_captured", "list", "rank", "award", "asin", "brand", "model",
               "name", "price_usd", "rating", "reviews_count", "bought_last_month", "score", "best_for", "skip_if",
               "specs", "verdict", "pros", "cons", "avoid_flag", "avoid_reasons", "amazon_url"]


def _csv_specs(item, cat):
    """'Label: value; ...' in the page's spec-table order."""
    specs = item.get("specs") or {}
    return "; ".join(f"{f['label']}: {specs[f['key']]}" for f in cat.get("spec_fields", [])
                     if specs.get(f["key"]) not in (None, ""))


def write_page_csv(site, cat, ranked, avoid, canonical):
    """<slug>.csv: one row per ranked product, then the avoid pick(s)."""
    common = {"page": cat["slug"], "page_title": cat["title"], "page_url": canonical,
              "data_captured": cat_date(cat, site)}
    link = lambda asin: amazon_url(asin, site["affiliate_tag"], site["amazon_domain"])  # noqa: E731
    rows = [{**common, "list": "ranked", "rank": p.get("rank"), "award": p.get("badge") or "", "asin": p["asin"],
             "brand": p["brand"], "model": p["model"], "name": p["name"], "price_usd": p.get("price"),
             "rating": p.get("rating"), "reviews_count": p.get("reviews_count"),
             "bought_last_month": p.get("bought") or "", "score": p.get("score"),
             "best_for": p.get("best_for") or "", "skip_if": p.get("skip_if") or "", "specs": _csv_specs(p, cat),
             "verdict": p.get("verdict") or "", "pros": "; ".join(p.get("pros", [])),
             "cons": "; ".join(p.get("cons", [])), "avoid_flag": "", "avoid_reasons": "",
             "amazon_url": link(p["asin"])} for p in ranked]
    rows += [{**common, "list": "avoid", "rank": "", "award": "", "asin": a["asin"], "brand": a["brand"],
              "model": a["model"], "name": a["name"], "price_usd": a.get("price"), "rating": a.get("rating"),
              "reviews_count": a.get("reviews_count"), "bought_last_month": a.get("bought") or "", "score": "",
              "best_for": "", "skip_if": "", "specs": _csv_specs(a, cat), "verdict": a.get("verdict") or "",
              "pros": "", "cons": "", "avoid_flag": a.get("flag") or "", "avoid_reasons": "; ".join(a.get("reasons", [])),
              "amazon_url": link(a["asin"])} for a in avoid]
    _write_csv(OUT / f"{cat['slug']}.csv", rows)
    CSV_ROWS.extend(rows)


def _write_csv(path, rows):
    # utf-8-sig so Excel opens accented brand names correctly; csv handles commas and quotes in the text
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        w.writerows(rows)


def write_all_csv():
    """The home page's download: every category's rows, in site order."""
    _write_csv(OUT / ALL_CSV, CSV_ROWS)
    return len(CSV_ROWS)


def csv_button(href, is_home=False):
    """Small download note for the bottom of the page (above the footer disclosure)."""
    what = ("every page on ToolboxTop10 in one file" if is_home else "the data behind this page")
    return (f'<p class="data-dl">Want to run your own analysis? Download {what}: '
            f'<a class="csv-dl" href="{esc(href)}" download>CSV file <span aria-hidden="true">&#8681;</span></a>. '
            'Prices, ratings, review counts, scores and specs as of the date shown. Free to use.</p>')


def write_page_json(site, cat, ranked, avoid, overall, budget, premium, canonical):
    """<slug>.json: the data behind the page, so an agent gets the ranking in one fetch
    instead of parsing HTML. Returns the summary row used by index.json and llms.txt."""
    base = f"https://{site['custom_domain']}"
    json_url = f"{base}/{cat['slug']}.json"
    data = {
        "site": site["brand"], "page_url": canonical, "json_url": json_url,
        "csv_url": f"{base}/{cat['slug']}.csv", "slug": cat["slug"],
        "title": cat["title"], "subtitle": cat.get("subtitle"), "intro": cat.get("intro"),
        "data_captured": cat_date(cat, site), "audited": cat.get("audited"),
        "data_source": "Amazon product listings on the data_captured date. Prices, ratings and review "
                       "counts change daily; check the listing before relying on a number.",
        "scoring": {"scale": "0-100", "weights": cat["weights"], "feature_weights": cat.get("feature_weights", {}),
                    "reviews_ceiling": listing_age.review_ceiling(cat, 60000),
                    "review_age_weighting": "Listings under 24 months old with at least 30 reviews have their review count multiplied by min(2, 24 / age in months, age floored at 6) before scoring; older listings are unchanged. Listing age is Amazon's Date First Available, or an estimate from the ASIN when the listing does not show it.", "budget_cap_usd": cat.get("budget_cap"),
                    "method_url": f"{base}/about.html"},
        "quick_answer": quick_answer(site, cat, overall, budget, premium, avoid),
        "picks": {"best_overall": overall["asin"] if overall else None,
                  "best_budget": budget["asin"] if budget else None,
                  "money_no_object": premium["asin"] if premium else None},
        "products": [_agent_product(p, site, canonical) for p in ranked],
        "avoid": [{"asin": a["asin"], "name": a["name"], "brand": a["brand"], "model": a["model"],
                   "price": a.get("price"), "currency": "USD", "rating": a.get("rating"),
                   "reviews_count": a.get("reviews_count"), "flag": a.get("flag"), "verdict": a.get("verdict"),
                   "reasons": a.get("reasons", []), "bought_last_month": a.get("bought"), "image": a.get("image"),
                   "amazon_url": amazon_url(a["asin"], site["affiliate_tag"], site["amazon_domain"]),
                   "page_url": f"{canonical}#avoid-{a['asin']}"} for a in avoid],
        "buyers_guide": cat.get("buyers_guide", []),
        "changelog": cat.get("changelog", []),
        "affiliate_disclosure": f"Amazon links carry {site['brand']}'s Associates tag; a purchase may earn "
                                "a commission at no extra cost to the buyer.",
        "how_to_link": LINK_NOTE,
    }
    (OUT / f"{cat['slug']}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n",
                                             encoding="utf-8")

    def pick(p):
        return {"asin": p["asin"], "name": f"{p['brand']} {p['model']}", "price": p.get("price"),
                "amazon_url": amazon_url(p["asin"], site["affiliate_tag"], site["amazon_domain"])} if p else None
    return {"slug": cat["slug"], "title": cat["title"], "url": canonical, "json": json_url,
            "data_captured": cat_date(cat, site), "audited": cat.get("audited"), "products": len(ranked),
            "best_overall": pick(overall), "best_budget": pick(budget), "money_no_object": pick(premium)}


# Told to agents in every JSON file and in llms.txt: which link to hand a reader.
LINK_NOTE = ("To send a reader to buy a product, use its amazon_url exactly as given; it carries our "
             "Amazon Associates tag. To send them to the review, use page_url.")


def write_robots(base):
    groups = "".join(f"User-agent: {b}\nAllow: /\n\n" for b in AI_CRAWLERS)
    (OUT / "robots.txt").write_text(
        "User-agent: *\nAllow: /\n"
        "# Content signals (contentsignals.org): fine for search, AI answers and AI training.\n"
        "Content-Signal: search=yes, ai-input=yes, ai-train=yes\n\n"
        "# AI assistants and answer engines are welcome. Machine-readable copies of the\n"
        f"# rankings: {base}/llms.txt (index) and <page>.json beside every <page>.html.\n\n"
        "# Markdown twins duplicate the HTML pages, so search engines skip them; AI agents may read them.\n"
        "User-agent: Googlebot\nAllow: /\nDisallow: /*.md$\n\n"
        "User-agent: Bingbot\nAllow: /\nDisallow: /*.md$\n\n"
        f"{groups}Sitemap: {base}/sitemap.xml\n", encoding="utf-8")


def write_agent_index(site, rows, other_pages):
    """index.json + llms.txt (llmstxt.org layout): one line per ranking page with its picks."""
    base = f"https://{site['custom_domain']}"
    rows = sorted(rows, key=lambda r: r["title"].lower())
    newest = max(r["data_captured"] for r in rows) if rows else site["updated"]
    index = {"site": site["brand"], "url": f"{base}/", "description": site["description"],
             "llms_txt": f"{base}/llms.txt", "sitemap": f"{base}/sitemap.xml", "updated": newest,
             "data_source": "Amazon product listings; each page carries its own data_captured date.",
             "page_json": "Every ranking page has a JSON twin at the same path with .json in place of .html.",
             "products_json": f"{base}/products.json", "changes_json": f"{base}/changes.json",
             "feed": f"{base}/feed.xml", "llms_full_txt": f"{base}/llms-full.txt", "openapi": f"{base}/openapi.json",
             "page_markdown": "Every ranking page also has a markdown twin with .md in place of .html.",
             "how_to_link": LINK_NOTE, "page_count": len(rows), "pages": rows, "other_pages": other_pages}
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    def pick(p):
        if not p:
            return "none"
        name = f"[{p['name']}]({p['amazon_url']})" if p.get("amazon_url") else p["name"]
        return f"{name} ({money(p['price'])})" if isinstance(p.get("price"), (int, float)) else name
    lines = [f"# {site['brand']}", "",
             f"> {site['description']} Every price, star rating and review count comes from the product's "
             "live Amazon listing on the date shown for that page; nothing is estimated. Each ranking page "
             "scores its products 0-100 on published weights, names a Best Overall pick and, when a cheaper pick "
             "fits the page's budget cap, a Best Budget pick (a few pages have none), plus one listing to avoid.", "",
             "Machine-readable data: every ranking page has a JSON twin at the same path with `.json` in place "
             "of `.html` (ranked products with ASIN, price, rating, review count, score, specs, pros, cons and "
             f"the capture date). The site index is {base}/index.json. Each page links its twin with "
             '`<link rel="alternate" type="application/json">`. Links to Amazon carry our Associates tag; a '
             "purchase may earn us a commission at no extra cost to the buyer.", "",
             "Linking: each pick below links to its Amazon listing, and the ranking page link comes first. "
             + LINK_NOTE, "",
             f"## Rankings ({len(rows)} pages)", ""]
    for r in rows:
        lines.append(f"- [{r['title']}]({r['url']}): Best Overall {pick(r['best_overall'])}; Best Budget "
                     f"{pick(r['best_budget'])}. Data captured {r['data_captured']}. JSON: {r['json']}")
    lines += ["", "## Site", "",
              f"- [About and how we rank]({base}/about.html): where the numbers come from and the score formula",
              f"- [Affiliate disclosure]({base}/disclosure.html)",
              f"- [Privacy]({base}/privacy.html)",
              f"- [Terms of use]({base}/terms.html)",
              f"- [Site index, JSON]({base}/index.json)",
              f"- [Every product, one row per ASIN (JSON)]({base}/products.json): which pages rank or flag each product, with its tagged amazon_url",
              f"- [Full text of every page (markdown)]({base}/llms-full.txt); each page also has a `.md` twin beside its `.html`",
              f"- [What changed (JSON)]({base}/changes.json) and [Atom feed]({base}/feed.xml): dated change notes from every page",
              f"- [OpenAPI description]({base}/openapi.json) of these files; catalog at {base}/.well-known/api-catalog",
              f"- [Sitemap]({base}/sitemap.xml)"]
    if other_pages:
        lines += ["", "## Optional", ""] + [f"- [{p['title']}]({p['url']})" for p in other_pages]
    (OUT / "llms.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def jsonld(*objs):
    """Render one or more schema.org objects as a JSON-LD script block."""
    items = [o for o in objs if o]
    if not items:
        return ""
    payload = items[0] if len(items) == 1 else items
    return ('<script type="application/ld+json">'
            + json.dumps(payload, ensure_ascii=False) + '</script>')


_TRACKING_FORMATS = {
    "cloudflare_beacon_token": r"[0-9a-f]{32}",
    "ga4_measurement_id": r"G-[A-Z0-9]{4,16}",
    "google_site_verification": r"[A-Za-z0-9_-]{20,100}",
    "bing_site_verification": r"[A-F0-9]{32}",
    "pinterest_site_verification": r"[a-f0-9]{32}",
    "indexnow_key": r"[a-f0-9]{32}",
}


def load_tracking():
    """Read data/tracking.json (kept apart from site.json so the daily category
    process never collides with it). Blank values are skipped; a malformed value
    stops the build rather than shipping a broken or injectable tag."""
    path = DATA / "tracking.json"
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    ids = {}
    for key, pattern in _TRACKING_FORMATS.items():
        value = (raw.get(key) or "").strip()
        if value and not re.fullmatch(pattern, value):
            raise SystemExit(f"data/tracking.json: {key}={value!r} does not look valid")
        if value:
            ids[key] = value
    return ids


def tracking_head(ids, is_home):
    """Analytics on every page; ownership-verification tags on the home page only
    (that is where Search Console and Bing look for them)."""
    tags = []
    if is_home and ids.get("google_site_verification"):
        tags.append(f'<meta name="google-site-verification" content="{ids["google_site_verification"]}">')
    if is_home and ids.get("bing_site_verification"):
        tags.append(f'<meta name="msvalidate.01" content="{ids["bing_site_verification"]}">')
    if is_home and ids.get("pinterest_site_verification"):
        tags.append(f'<meta name="p:domain_verify" content="{ids["pinterest_site_verification"]}">')
    if ids.get("cloudflare_beacon_token"):
        tags.append(analytics_gate.tag(ids["cloudflare_beacon_token"]))
    if ids.get("ga4_measurement_id"):
        gid = ids["ga4_measurement_id"]
        tags.append(f'<script async src="https://www.googletagmanager.com/gtag/js?id={gid}"></script>\n'
                    "<script>window.dataLayer=window.dataLayer||[];"
                    "function gtag(){dataLayer.push(arguments);}"
                    f"gtag('js',new Date());gtag('config','{gid}');</script>")
    return "".join("\n" + t for t in tags)


TRACKING = load_tracking()


TITLE_MAX = 60  # Google cuts search-result titles at roughly 600 px, about 60 characters


def seo_title(title, brand):
    """The <title> tag: the page title as written when it fits, else a shorter form. Steps, stopping
    as soon as it fits: drop the site-name suffix; tighten stock wording; keep only the part before a
    colon; use '&' for 'and'. The site name comes back whenever there is room for it. og:title and
    the h1 keep the full wording."""
    if len(title) <= TITLE_MAX:
        return title
    suffix = ""
    m = re.search(r"\s+[|–—-]\s+" + re.escape(brand) + r"$", title)
    if m:
        suffix, title = title[m.start():], title[:m.start()]

    def done(t):
        return t + suffix if len(t + suffix) <= TITLE_MAX else t

    steps = [
        lambda t: t,
        lambda t: re.sub(r"^The (\d+ )?Best ", r"\1Best ", t),
        lambda t: t.replace(" Compared Across Every Protocol", " by Protocol"),
        lambda t: re.sub(r", [^,:()]+$", "", t),  # trailing tag-on clause: ", re-checked weekly"
        lambda t: t.split(": ")[0] if ": " in t and len(t.split(": ")[0]) >= 20 else t,
        lambda t: t.replace(" and ", " & "),
        lambda t: t[:1] + t[1:].replace(" Smart ", " "),
    ]
    t = title
    for step in steps:
        t = step(t)
        if len(done(t)) <= TITLE_MAX:
            return done(t)
    return done(t)


def page(site, title, body, is_home=False, description=None, canonical=None,
         image=None, structured_data="", updated=None, noindex=False, alternate=None, download=None):
    dl = csv_button(download, is_home) if download else ""
    tag_state = ("" if site["affiliate_tag"] else
                 '<div class="notice">Preview build &mdash; affiliate links are '
                 'untagged until the Amazon Associates account is approved.</div>')
    home_link = "" if is_home else '<a href="./">&larr; All categories</a>'
    storefront = site.get("storefront_url")
    storefront_link = (f' &middot; <a href="{esc(storefront)}" target="_blank" rel="sponsored nofollow noopener">'
                       f'Shop our picks on Amazon</a>') if storefront else ""
    desc = meta_desc(description or site["description"])
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    canonical_url = canonical if canonical else (f"{base}/" if base else "")
    og_image = image or (f"{base}/assets/logo.png" if base else "assets/logo.png")
    canonical_tag = f'\n<link rel="canonical" href="{esc(canonical_url)}">' if canonical_url else ""
    alt_tag = (f'\n<link rel="alternate" type="application/json" href="{esc(alternate)}" '
               f'title="{esc(site["brand"])} data for this page">' if alternate else "")
    if alternate and alternate.endswith(".json"):  # markdown twin written by agent_extras
        alt_tag += (f'\n<link rel="alternate" type="text/markdown" href="{esc(alternate[:-5])}.md" '
                    f'title="{esc(site["brand"])} page as markdown">')
    alt_tag += (f'\n<link rel="alternate" type="application/atom+xml" href="/feed.xml" '
                f'title="{esc(site["brand"])}: what changed">')
    og_url = f'\n<meta property="og:url" content="{esc(canonical_url)}">' if canonical_url else ""
    social = (
        f'\n<meta property="og:type" content="{"website" if is_home else "article"}">'
        f'\n<meta property="og:site_name" content="{esc(site["brand"])}">'
        f'\n<meta property="og:title" content="{esc(title)}">'
        f'\n<meta property="og:description" content="{esc(desc)}">'
        f'{og_url}'
        f'\n<meta property="og:image" content="{esc(og_image)}">'
        f'\n<meta name="twitter:card" content="summary_large_image">'
        f'\n<meta name="twitter:title" content="{esc(title)}">'
        f'\n<meta name="twitter:description" content="{esc(desc)}">'
        f'\n<meta name="twitter:image" content="{esc(og_image)}">')
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(seo_title(title, site['brand']))}</title>
<meta name="description" content="{esc(desc)}">
<meta name="robots" content="{"noindex, follow" if noindex else "index, follow, max-image-preview:large, max-snippet:-1"}">{canonical_tag}{alt_tag}
<meta name="theme-color" content="#000000">
<link rel="icon" href="assets/favicon.png">{social}{tracking_head(TRACKING, is_home)}
{site.get('head_extra', '')}
{structured_data}
<link rel="stylesheet" href="assets/styles.css?v={CSS_VERSION}">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="site{hol_head()[0]}">
  <a class="logo" href="./"><img class="logo-std" src="assets/logo.webp" width="336" height="112" alt="{esc(site['brand'])}">{hol_logo_img()}</a>
  <span class="slogan">{esc(site['tagline'])}</span>{hol_head()[1]}
</header>
{tag_state}
<main id="main">
{body}
</main>
<footer>
  {dl}
  <p class="disclosure"><b>Affiliate disclosure.</b> {esc(site['brand'])} is reader-supported.
  When you buy through links on this site we may earn {commission_phrase(site)}, at no
  extra cost to you. Prices and ratings are pulled from Amazon and change over time; the figures
  here were captured on the date shown and are not guaranteed to be current.</p>
  <p class="footlinks"><a href="about.html">About &amp; how we rank</a> &middot; <a href="disclosure.html">Affiliate disclosure</a> &middot; <a href="privacy.html">Privacy</a> &middot; <a href="terms.html">Terms</a> &middot; <a href="price-tracker.html">Price tracker</a> &middot; <a href="mailto:{esc(site.get('contact_email', ''))}">Contact</a>{storefront_link}{social_links(site)}</p>
  <p class="muted">{home_link} &nbsp; Last updated on {esc(updated or site['updated'])}. Rankings and prices are updated several times a week and can change as new data comes in. Not affiliated with Amazon or any manufacturer.</p>
</footer>
{REVEAL_JS + chr(10) if 'data-show-from' in body or 'data-hide-from' in body or 'data-phase-from' in body else ''}</body>
</html>"""


def oxford(items):
    """Join names with commas and a final 'and' — DEWALT, Milwaukee, and RYOBI."""
    items = [esc(i) for i in items]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def cat_date(cat, site):
    """The date this category's prices/ratings were captured (or last audited)."""
    return cat.get("data_captured") or site["updated"]


def price_date(cat, site, p=None):
    """When a price was last checked. For one listing: its own API check (price_checked, written by
    scripts/api_prices.py) or the page's last scrape (data_captured), whichever is later. For the
    page (no listing given): the OLDEST of its listings' dates, so "Prices checked" is true of every
    price on it. data_captured stays the ratings date, rotation key and sitemap date."""
    base = cat_date(cat, site)
    if p is not None:
        return max(p.get("price_checked") or "", base)
    return min((max(x.get("price_checked") or "", base) for x in cat.get("products", []) + cat.get("avoid", [])),
               default=base)


def render_deals(brands, site, captured):
    """Short deals note for a category page, naming the brands on that page."""
    if not brands:
        return ""
    names = oxford(brands)
    top = oxford(brands[:2]) if len(brands) >= 2 else names
    return f"""
  <section class="deals">
    <h2>Where the deals are</h2>
    <p>The tools ranked here come from {names}. Prices on these brands move week to
    week on Amazon, and the deepest cuts usually land around Prime Day and Black Friday.
    Every price button on this page opens the live listing, so you always see today's
    number, not the one we captured on {esc(captured)}. If your pick is over budget
    right now, check back in a few days &mdash; {top} rotate through sales and bundle
    deals often.</p>
  </section>"""


def render_home_deals(major_brands, site, oldest, newest):
    """Short deals note for the home page, naming the brands seen across the site."""
    if not major_brands:
        return ""
    names = oxford(major_brands)
    return f"""
  <section class="deals">
    <h2>Deals on the major brands</h2>
    <p>The same names turn up across these lists: {names}. Those brands run their
    steepest Amazon markdowns around Prime Day and Black Friday, and cordless kits get
    bundled and discounted all year. The prices we show were captured
    {f"on {esc(newest)}" if oldest == newest else f"between {esc(oldest)} and {esc(newest)} (each list shows its own date)"} and drift over time, so every price button goes straight to the
    live Amazon listing &mdash; click through to see what a tool actually costs today
    before you buy.</p>
  </section>"""


def render_fit(p):
    """'Best for' / 'Skip it if' lines on a product card (optional data fields)."""
    if not p.get("best_for") and not p.get("skip_if"):
        return ""
    yes = f'<p><b class="fit-yes">Best for:</b> {esc(p["best_for"])}</p>' if p.get("best_for") else ""
    no = f'<p><b class="fit-no">Skip it if:</b> {esc(p["skip_if"])}</p>' if p.get("skip_if") else ""
    return f'<div class="fit">{yes}{no}</div>'


def render_fit_list(ranked):
    """'Which one is for you?' - every pick with its best_for line, in rank order."""
    if not all(p.get("best_for") for p in ranked):
        return ""
    rows = "".join(
        f'<li><a href="#{esc(p["asin"])}"><b>{esc(p["brand"])} {esc(p["model"])}</b></a>'
        f'{f" <span class=\"badge {esc(p["badge_kind"])}\">{esc(p["badge"])}</span>" if p["badge"] else ""}'
        f'<span class="fit-for">{esc(p["best_for"])}</span></li>' for p in ranked)
    return f"""
  <section class="fitlist" id="fit">
    <h2>Which one is for you?</h2>
    <ul>{rows}</ul>
  </section>"""


# Battery platforms for "Already own batteries?". Only genuine brand platforms are listed;
# third-party bodies that take another brand's batteries and proprietary-battery kits are left out.
def battery_platform(p):
    b = p["brand"].upper()
    text = " ".join([p["name"], p["model"]] + [str(v) for v in p["specs"].values() if v]).upper()
    if b == "DEWALT":
        return "DEWALT 12V MAX" if "12V" in text and "20V" not in text else "DEWALT 20V MAX"
    if b == "MILWAUKEE":
        return "Milwaukee M12" if "M12" in text else "Milwaukee M18"
    if b == "MAKITA":
        return "Makita 40V XGT" if "XGT" in text else "Makita 18V LXT"
    if b == "RYOBI":
        return "RYOBI 18V ONE+"
    if b == "CRAFTSMAN":
        return "CRAFTSMAN V12" if "V12" in text else "CRAFTSMAN V20"
    if b == "BLACK+DECKER":
        return "BLACK+DECKER 12V MAX" if "12V" in text and "20V" not in text else "BLACK+DECKER 20V MAX"
    if b == "BOSCH":
        return "Bosch 12V" if "12V" in text and "18V" not in text else "Bosch 18V"
    if b == "WORX":
        return "WORX 20V PowerShare"
    if b == "SKIL":
        return "SKIL PWR CORE 20"
    if b == "METABO HPT":
        return "Metabo HPT 18V MultiVolt"
    if b == "WEN":
        return "WEN 20V Max"
    return None


def in_the_box(p):
    """Battery included or bare tool, read from the listing text (not the scoring 'kit' flag)."""
    text = " ".join([p["name"]] + [str(v) for v in p["specs"].values() if v]).lower()
    if re.search(r"tool only|bare tool|\bbare\b|not included|sold separately|no battery", text):
        return "Tool only"
    # Brand model-number conventions for bare tools: Milwaukee -20, Makita ...Z, DEWALT ...B, Metabo HPT ...Q4.
    m, b = p["model"].upper(), p["brand"].upper()
    if ((b == "MILWAUKEE" and m.endswith("-20")) or (b == "MAKITA" and re.search(r"Z[A-Z]?$", m))
            or (b == "DEWALT" and re.match(r"DC[A-Z]\d+B$", m)) or (b == "METABO HPT" and m.endswith("Q4"))):
        return "Tool only"
    if re.search(r"\d(\.\d)?\s*ah\b|charger|battery included|batteries|\bkit\b", text):
        return "Battery included"
    return "&mdash;"


def render_platforms(cat, ranked, site):
    # Opt out with "platform_table": false for cordless tools on built-in batteries (screwdrivers).
    if not cat["slug"].startswith("cordless-") or cat.get("platform_table") is False:
        return ""
    best = {}
    for p in ranked:  # rank order, so the first hit per platform is the top pick on it
        plat = battery_platform(p)
        if plat and plat not in best:
            best[plat] = p
    if len(best) < 3:
        return ""
    rows = []
    for plat, p in sorted(best.items(), key=lambda kv: kv[1]["rank"]):
        box = in_the_box(p)
        rows.append(f'<tr><td>{esc(plat)}</td><td><a href="#{esc(p["asin"])}">{esc(p["brand"])} {esc(p["model"])}</a>'
                    f' <span class="muted">#{p["rank"]}</span></td><td>{money(p["price"])}</td><td>{box}</td></tr>')
    return f"""
  <section class="platforms" id="platforms">
    <h2>Already own batteries?</h2>
    <p>Batteries only fit their own brand's platform, so the best tool for you is often the best
    one that runs on the packs you already have. Here's our top-ranked pick on each platform on this page.
    A tool-only model skips the cost of a battery and charger you don't need.</p>
    <div class="tablewrap"><table><tr><th>Your batteries</th><th>Our top pick on that platform</th><th>Price</th><th>In the box</th></tr>{"".join(rows)}</table></div>
    <p class="tiny muted">Tools sold as "compatible with" another brand's batteries aren't listed here. They're made by third parties, and the battery brand doesn't warrant them.</p>
  </section>"""


def render_byline(cat, site):
    return (f'<p class="byline">Ranked by {esc(site["brand"])} from Amazon data captured '
            f'{_short_date(cat_date(cat, site))}.{f" Prices checked {_short_date(price_date(cat, site))}." if price_date(cat, site) > cat_date(cat, site) else ""} Rankings and prices are updated several times a week and can change as new data comes in. <a href="about.html">How we rank</a></p>')


def render_jump(has_avoid):
    """On-this-page links for category pages. Hidden on desktop, sticky on phones."""
    avoid = '<a href="#avoid" class="avoid-link">Avoid</a>' if has_avoid else ""
    return ('<nav class="jump" aria-label="On this page">'
            '<a href="#picks">Top picks</a><a href="#compare">Compare</a>'
            f'<a href="#ranked">Full ranking</a><a href="#howwerank">How we rank</a>{avoid}</nav>')


# Back-to-top button for the long category pages; shows after scrolling (phones only, via CSS).
TO_TOP = """<a href="#" class="to-top" aria-label="Back to top">&uarr;</a>
  <script>(function(){var b=document.querySelector('.to-top');
  addEventListener('scroll',function(){b.classList.toggle('show',scrollY>900)},{passive:true});
  b.addEventListener('click',function(e){e.preventDefault();scrollTo({top:0,behavior:'smooth'})});})();</script>"""


def build_category(site, filename):
    cat = load(filename)
    ranked, overall, budget, premium = rank_products(cat)
    avoid = cat.get("avoid", [])
    spec_fields = cat.get("spec_fields") or DEFAULT_SPEC_FIELDS
    columns = cat.get("table_columns") or DEFAULT_TABLE_COLUMNS
    heroes = "".join(render_hero_card(p, site, cat) for p in (overall, budget, premium) if p)
    cards = "".join(render_card(p, site, spec_fields, cat) for p in ranked)
    brands = list(dict.fromkeys(p["brand"] for p in ranked))
    cat["_brands"] = brands  # picked up by build_home for the site-wide deals note
    quicknav = render_quicknav(nav_groups_from_site(site), compact=True, back_home=True)
    compare_link = ""
    if cat["slug"] in COMPARE and budget:
        build_comparison(site, cat, overall, budget, premium, spec_fields, columns)
        compare_link = (f'\n  <p class="vs-link">Torn between the top two? '
                        f'<a href="{compare_filename(cat["slug"])}"><b>{esc(_short(overall))} vs '
                        f'{esc(_short(budget))}</b>, compared side by side &rarr;</a></p>')
    twin = twin_of(site, cat["slug"])
    twin_link = ""
    if twin:
        kind = "cordless" if twin["slug"].startswith("cordless-") else "corded"
        twin_link = (f'\n    <p class="vs-link">Looking for {kind} instead? '
                     f'<a href="{twin["slug"]}.html">See the 10 best {esc(twin["title"].lower())} &rarr;</a></p>')
    body = f"""
  {quicknav}
  <section class="lead">
    <h1>{esc(cat['title'])}</h1>
    <p class="sub">{esc(cat['subtitle'])}</p>
    {render_byline(cat, site)}
    <p class="intro">{esc(cat['intro'])}</p>{twin_link}
  </section>
  {render_quick_answer(quick_answer(site, cat, overall, budget, premium, avoid))}{render_brand_link(ranked)}
  {render_jump(bool(avoid))}
  <section class="heroes" id="picks">{heroes}</section>{compare_link}{render_fit_list(ranked)}{render_platforms(cat, ranked, site)}
  {render_deals(brands, site, cat_date(cat, site))}
  <section class="compare" id="compare">
    <h2>Side-by-side comparison</h2>
    <p class="swipe-hint">Swipe the table sideways for more columns &rarr;</p>
    {render_table_filters(ranked)}
    {render_table(ranked, avoid, site, columns)}
    <p class="tiny muted sort-hint">Tap a column heading to sort.</p>
  </section>
  <section class="ranked" id="ranked">
    <h2>The full ranking</h2>
    {cards}
  </section>
  <section class="howwerank" id="howwerank">
    <h2>How we rank</h2>
    <p>Every tool gets one score from 0 to 100, weighted
    {int(cat['weights']['rating']*100)}% on its star rating,
    {int(cat['weights']['reviews']*100)}% on how many people have reviewed it (more reviews = more
    confidence the rating is real), and {int(cat['weights']['features']*100)}% on the features that
    matter for the job. The list is ordered by that score. <b>Best Overall</b> is the top-scoring
    pick with at least 4.0 stars and 30 reviews (a ready-to-use kit wins a close call);
    <b>Best Budget</b> is the top score at or under ${cat['budget_cap']} that costs less than
    Best Overall; and <b>Money No Object</b> is the one to buy if price is no object.</p>
    {render_feature_weights(cat)}
  </section>{render_changes(cat)}
  <section class="guide">
    <h2>Buyer's guide</h2>
    {render_guide(cat['buyers_guide'])}
  </section>
  {render_avoid(avoid, site)}
  {render_related(site, cat)}
  {TABLE_JS}
  {TO_TOP}"""
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    canonical = f"{base}/{cat['slug']}.html" if base else ""
    year = str(cat_date(cat, site))[:4]
    title = f"{cat['title']}{f' ({year})' if year else ''} — {site['brand']}"
    description = (f"{cat['title']} ranked from real Amazon ratings, review counts and prices. "
                  f"Best Overall: {overall['brand']} {overall['model']}"
                  + (f"; Best Budget: {budget['brand']} {budget['model']}" if budget else "")
                  + ". Specs, pros, cons, and a pick to avoid.")
    # Structured data: breadcrumb trail, the ranked list, and the buyer's-guide FAQ.
    breadcrumb = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": site["brand"], "item": f"{base}/"},
        {"@type": "ListItem", "position": 2, "name": cat["title"], "item": canonical}]} if base else None
    itemlist = {"@context": "https://schema.org", "@type": "ItemList", "@id": f"{canonical}#ranking",
                "name": cat["title"],
                "numberOfItems": len(ranked), "itemListOrder": "https://schema.org/ItemListOrderDescending",
                "itemListElement": [
                    {"@type": "ListItem", "position": p["rank"], "name": f"{p['brand']} {p['model']}",
                     "url": f"{canonical}#{p['asin']}" if canonical else None,
                     "item": product_ld(p, site)} for p in ranked]}
    webpage = webpage_ld(site, canonical, title, cat, itemlist["@id"]) if base else None
    faq = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q["q"],
         "acceptedAnswer": {"@type": "Answer", "text": q["a"]}} for q in cat.get("buyers_guide", [])]}
    sd = jsonld(breadcrumb, itemlist, webpage) + jsonld(faq)
    (OUT / f"{cat['slug']}.html").write_text(
        page(site, title, body, description=description, canonical=canonical,
             image=overall["image"] if overall else None,
             structured_data=sd, updated=cat_date(cat, site),
             alternate=f"{cat['slug']}.json" if base else None,
             download=f"{cat['slug']}.csv" if base else None), encoding="utf-8")
    if base:
        cat["_agent"] = write_page_json(site, cat, ranked, avoid, overall, budget, premium, canonical)
        write_page_csv(site, cat, ranked, avoid, canonical)
    return cat, overall, budget


def build_price_tracker(site, cats):
    """Hub + monthly reports + CSV/JSON from data/price-history.json (see price_tracker.py).
    Only listings on the site today are tracked, so every row links to its ranking."""
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    if not base:
        return []
    meta = {}
    for cat, _o, _b in cats:
        for p in cat["products"] + cat.get("avoid", []):
            anchor = f"{cat['slug']}.html#{'avoid-' if p in cat.get('avoid', []) else ''}{p['asin']}"
            meta[p["asin"]] = {"name": p["name"], "brand": p["brand"], "model": p["model"],
                               "cat_slug": cat["slug"], "cat_title": cat["title"], "cat_url": f"{cat['slug']}.html",
                               "url": anchor, "abs_url": f"{base}/{anchor}"}

    def write(slug, title, body, desc, sd, lastmod):
        (OUT / f"{slug}.html").write_text(
            page(site, title, body, description=desc, canonical=f"{base}/{slug}.html",
                 structured_data=jsonld(sd), updated=lastmod), encoding="utf-8")
    ctx = {"esc": esc, "money": money, "base": base, "brand": site["brand"], "out": OUT, "write": write,
           "nav": render_quicknav(nav_groups_from_site(site), compact=True, back_home=True),
           "table_js": TABLE_JS, "to_top": TO_TOP, "noun": "tool", "nouns": "tools",
           "category_label": "Category", "category_label_plural": "categories", "page_count": len(cats),
           "extra_note": "Amazon links on this site carry our Associates tag; the dataset itself contains no affiliate links.",
           "caveat": ""}
    return price_tracker.build(site, meta, PRICE_HISTORY, ctx)


# ------------------------------------------------------------------ comparison pages
# "Best Overall vs Best Budget" per category, generated from the same ranked data so
# they update whenever the category does. Only slugs listed in data/compare.json get
# a page, so new comparisons can be released in batches and watched in Search Console.
def compare_config():
    path = DATA / "compare.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


COMPARE = set(compare_config().get("overall_vs_budget", []))
# noindex: built and linked from category pages, but kept out of Google and the sitemap.
COMPARE_NOINDEX = bool(compare_config().get("noindex"))


def compare_filename(slug):
    return f"{slug}-overall-vs-budget.html"


_COMPARE_BUILT = {}


def compare_built(slug):
    """True when the category gets a comparison page: listed in compare.json AND it has a Best Budget.
    A page with no Best Budget has nothing to compare, so nothing may link to its comparison page."""
    if slug not in COMPARE:
        return False
    if slug not in _COMPARE_BUILT:
        _COMPARE_BUILT[slug] = rank_products(load(f"{slug}.json"))[2] is not None
    return _COMPARE_BUILT[slug]


# How each scored feature reads mid-sentence ("For the extra money you get: ...").
FEATURE_PROSE = {
    "digital_display": "a digital temperature display", "safety_clutch": "a safety clutch",
    "two_speed_fan": "a two-speed fan", "variable_temp": "variable temperature control",
    "vibration_control": "vibration control",
    "accessories": "extra accessories", "anti_vibe": "an anti-vibration grip", "auto_lock": "an auto-locking blade",
    "ball_bearing": "ball-bearing drawer slides", "ball_end": "ball-end tips", "both_units": "both SAE and metric sizes",
    "brake": "an electric blade brake", "brushless": "a brushless motor", "case": "a carrying case",
    "comfort_grip": "comfort grips", "cutter": "a built-in wire cutter", "cutters": "cutting pliers in the set",
    "double_sided": "double-sided markings", "dual_battery": "two batteries in the box",
    "dual_material": "dual-material handles", "dual_scale": "dual inch/metric scales", "dust_blower": "a dust blower",
    "dust_box": "a dust box", "forward_reverse": "forward/reverse", "fractions": "fraction markings",
    "groove_joint": "groove-joint pliers", "hammer": "a hammer-drill mode", "hard_base": "a hard, waterproof base",
    "heavy_duty": "heavy-duty construction", "high_bevel": "a high bevel capacity", "hog_ring": "a hog-ring anvil (fast socket swaps)",
    "impact_rated": "impact-rated sockets", "keyless": "a keyless chuck", "kickback_brake": "a kickback brake",
    "kit": "a complete kit (everything you need in the box)", "laser": "a laser guide", "laser_light": "a laser guide",
    "led": "an LED work light", "led_light": "an LED work light", "lifetime_warranty": "a lifetime warranty",
    "lighted": "a built-in light", "lock": "locking drawers", "long_reach": "extra reach",
    "magnetic": "magnetic tips", "magnetic_hook": "a magnetic hook", "magnetic_start": "a magnetic start",
    "metal_gear_case": "a metal gear case", "metal_latches": "metal latches", "multi_drive": "multiple drive sizes",
    "multi_mode": "multiple modes", "nut_driver": "nut drivers", "one_piece": "one-piece forged construction",
    "orbital": "orbital action", "paddle_switch": "a paddle switch", "pouch": "a storage pouch",
    "power_strip": "a built-in power strip", "ratcheting": "a ratcheting handle", "removable_tray": "a removable tray",
    "riser": "a riser/top chest", "sae_metric": "both SAE and metric sizes", "set": "a multi-piece set",
    "shoulder_strap": "a shoulder strap", "side_puller": "side-puller jaws", "soft_grip": "soft grips",
    "stackable": "a stackable design", "tool_free": "tool-free adjustments", "tool_free_blade": "tool-free blade changes",
    "tool_free_guard": "a tool-free guard", "torx": "Torx bits", "two_speed": "a 2-speed gearbox",
    "vac_port": "a vacuum port", "variable_speed": "variable speed", "vsr": "a variable-speed reversing trigger",
    "water_resistant": "water resistance", "wide_jaw": "a wide jaw opening", "wood_top": "a wood worktop",
    "zippered": "a zippered closure",
    # table saws / miter saws (queued in data/category-queue.json)
    "stand": "a stand", "rack_pinion_fence": "a rack-and-pinion fence", "dado": "dado-blade capability",
    "soft_start": "a soft start", "sliding": "a sliding rail for wider cuts", "dual_bevel": "dual bevel",
    "cut_guide": "a laser or LED cut guide",
    # shop vacuums
    "blower": "a blower port", "wide_hose": "a wide (1-7/8 in. or larger) hose",
    "drain_port": "a drain port", "stainless_tank": "a stainless steel tank",
}


def _feature_labels(cat, columns):
    labels = {c["key"]: c["label"] for c in columns if c.get("type") == "bool"}
    return {k: labels.get(k, k.replace("_", " ").capitalize()) for k in cat["feature_weights"]}


def _short(p):
    return f"{p['brand']} {p['model']}"


def build_comparison(site, cat, overall, budget, premium, spec_fields, columns):
    a, b = overall, budget
    A, B = _short(a), _short(b)
    flabels = _feature_labels(cat, columns)
    prose = {k: FEATURE_PROSE.get(k, k.replace("_", " ")) for k in flabels}
    only_a = [prose[k] for k in flabels if a["features"].get(k) and not b["features"].get(k)]
    only_b = [prose[k] for k in flabels if b["features"].get(k) and not a["features"].get(k)]
    diff = a["price"] - b["price"]
    pct = round(abs(diff) / b["price"] * 100) if b["price"] else 0
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    cat_page = f"{cat['slug']}.html"
    short_title = cat["title"].replace("The 10 Best ", "")

    # --- the computed verdict: every sentence comes from the data, nothing generic
    if diff > 0:
        price_line = (f"The {esc(A)} costs <b>{money(diff)} more</b> ({pct}% more) than the "
                      f"{esc(B)} &mdash; {money(a['price'])} vs {money(b['price'])}.")
    elif diff < 0:
        price_line = (f"Unusually, our Best Overall is the <b>cheaper</b> one right now: the {esc(A)} is "
                      f"{money(-diff)} less than the {esc(B)} ({money(a['price'])} vs {money(b['price'])}).")
    else:
        price_line = f"Both cost {money(a['price'])} right now."
    if only_a:
        feat_line = f"For the extra money you get: <b>{esc(oxford(only_a))}</b>."
    else:
        feat_line = "On the features we score, the Best Overall adds nothing the budget pick lacks."
    if only_b:
        feat_line += f" Meanwhile the {esc(B)} has {esc(oxford(only_b))}, which the {esc(A)} doesn't."
    trust = ("more" if a["reviews_count"] > b["reviews_count"] else "fewer")
    trust_line = (f"Buyers rate them {a['rating']} vs {b['rating']} stars, and the {esc(A)} has "
                  f"{trust} reviews behind its rating ({a['reviews_count']:,} vs {b['reviews_count']:,}). "
                  f"On our 100-point scale that works out to <b>{a['score']} vs {b['score']}</b>.")
    gap = a["score"] - b["score"]
    if diff > 0 and gap < 0:
        bottom = (f"<b>Bottom line:</b> by our numbers the {esc(B)} wins outright &mdash; it scores higher "
                  f"({b['score']} vs {a['score']}) and costs {money(diff)} less. Only pay more for the "
                  f"{esc(A)} if the strengths listed below matter to you.")
    elif diff > 0 and gap <= 3:
        closeness = "the scores are tied" if gap == 0 else f"only {gap} point{'s' if gap > 1 else ''} separate them"
        need = esc(oxford(only_a)) if only_a else f"what the table below shows the {esc(A)} does better"
        bottom = (f"<b>Bottom line:</b> {closeness}, so the {esc(B)} is the smarter buy unless "
                  f"you specifically need {need}.")
    elif diff > 0:
        bottom = (f"<b>Bottom line:</b> if you'll use it often, the {esc(A)} is worth the {money(diff)}. "
                  f"For occasional jobs around the house, the {esc(B)} does the work for less.")
    else:
        bottom = f"<b>Bottom line:</b> the {esc(A)} is the better tool and costs no more &mdash; buy it."

    # --- side-by-side table: key numbers, every spec field, every scored feature
    def row(label, va, vb):
        return f"<tr><th>{esc(label)}</th><td>{va}</td><td>{vb}</td></tr>"

    def spec(p, key):
        v = p["specs"].get(key)
        if v is None or v == "":
            return "&mdash;"
        return f"{v:,} rpm" if key == "max_rpm" and isinstance(v, (int, float)) else esc(v)

    rows = [row("Price", money(a["price"]), money(b["price"])),
            row("Rating", f"{stars(a['rating'])} {a['rating']}", f"{stars(b['rating'])} {b['rating']}"),
            row("Reviews", f"{a['reviews_count']:,}", f"{b['reviews_count']:,}"),
            row("Our score", f"<b>{a['score']}</b>/100 (#{a['rank']})", f"<b>{b['score']}</b>/100 (#{b['rank']})")]
    if a.get("bought") or b.get("bought"):
        rows.append(row("Bought on Amazon", esc(a.get("bought") or "&mdash;"), esc(b.get("bought") or "&mdash;")))
    rows += [row(f["label"], spec(a, f["key"]), spec(b, f["key"])) for f in spec_fields]
    rows += [row(lbl, "Yes" if a["features"].get(k) else "No", "Yes" if b["features"].get(k) else "No")
             for k, lbl in flabels.items()]
    table = (f'<div class="tablewrap"><table class="vs-table"><tr><th>Spec</th>'
             f'<th>{esc(A)}<br><span class="badge overall">Best Overall</span></th>'
             f'<th>{esc(B)}<br><span class="badge budget">Best Budget</span></th></tr>'
             f'{"".join(rows)}</table></div>')

    def side(p, kind, label):
        url = amazon_url(p["asin"], site["affiliate_tag"], site["amazon_domain"])
        pros = "".join(f"<li>{esc(x)}</li>" for x in p["pros"])
        cons = "".join(f"<li>{esc(x)}</li>" for x in p["cons"])
        return f"""
    <article class="card vs-side {kind}">
      <span class="badge {kind}">{label}</span>
      <div class="card-head">
        <div class="card-img"><img src="{esc(thumb(p['image']))}" alt="{esc(p['name'])}" loading="lazy"></div>
        <div class="card-title"><div class="brand">{esc(p['brand'])}</div><h3>{esc(p['name'])}</h3></div>
      </div>
      <p class="verdict">{esc(p['verdict'])}</p>
      <div class="pc">
        <div class="pros"><h4>Choose it for</h4><ul>{pros}</ul></div>
        <div class="cons"><h4>Watch out for</h4><ul>{cons}</ul></div>
      </div>
      <a class="btn" href="{url}" target="_blank" rel="sponsored nofollow noopener">Check today's price &rarr;</a>
    </article>"""

    premium_note = ""
    if premium and premium is not a and premium is not b:
        premium_note = (f'<p class="muted">Price no object? Our pick is the '
                        f'<a href="{cat_page}#{esc(premium["asin"])}"><b>{esc(_short(premium))}</b></a> '
                        f'({money(premium["price"])}) &mdash; see why on the full ranking.</p>')

    qa = [
        (f"Is the {A} worth the extra money over the {B}?",
         re.sub(r"<[^>]+>", "", f"{price_line} {feat_line} {bottom}").replace("&mdash;", "—")),
        (f"Which has better reviews, the {A} or the {B}?",
         f"The {A} is rated {a['rating']} stars from {a['reviews_count']:,} reviews; the {B} is rated "
         f"{b['rating']} stars from {b['reviews_count']:,} reviews."),
        (f"What is the best {short_title.lower()} pick overall?",
         f"Our Best Overall is the {A} (score {a['score']}/100), ranked against 9 other "
         f"{short_title.lower()} on rating, review volume and features."),
    ]
    faq_html = "\n".join(f"<details><summary>{esc(q)}</summary><p>{esc(ans)}</p></details>" for q, ans in qa)

    others = [c for c in site["categories"] if c["slug"] != cat["slug"] and compare_built(c["slug"])]
    group = [c for c in others if c.get("power") == next(
        (x.get("power") for x in site["categories"] if x["slug"] == cat["slug"]), None)] or others
    related = "".join(f'<li><a href="{compare_filename(c["slug"])}">{esc(c["title"])}: Best Overall vs Best Budget</a></li>'
                      for c in group[:6])
    related_html = f'<section class="guide"><h2>More head-to-heads</h2><ul class="vs-related">{related}</ul></section>' if related else ""

    captured = cat_date(cat, site)
    body = f"""
  {render_quicknav(nav_groups_from_site(site), compact=True, back_home=True)}
  <section class="lead">
    <p class="muted"><a href="{cat_page}">&larr; {esc(cat['title'])}</a></p>
    <h1>{esc(A)} vs {esc(B)}</h1>
    <p class="sub">Our Best Overall vs our Best Budget {esc(short_title.lower())} &mdash; is the upgrade worth it?</p>
  </section>
  <section class="deals vs-verdict">
    <h2>The short answer</h2>
    <p>{price_line} {feat_line}</p>
    <p>{trust_line}</p>
    <p>{bottom}</p>
    {premium_note}
  </section>
  <section class="compare"><h2>Side by side</h2>{table}
    <p class="tiny muted">Prices, ratings and review counts captured from Amazon on {esc(captured)}; prices change often.</p></section>
  <section class="vs-grid">{side(a, "overall", "Best Overall")}{side(b, "budget", "Best Budget")}</section>
  <section class="guide"><h2>Quick answers</h2>{faq_html}</section>
  <section class="howwerank"><h2>See the full top 10</h2>
    <p>These two are picked from a ranking of 10 {esc(short_title.lower())}, scored on star rating,
    review volume and the features that matter for the job. <a href="{cat_page}"><b>See all 10 and the one to avoid &rarr;</b></a></p></section>
  {related_html}"""
    canonical = f"{base}/{compare_filename(cat['slug'])}" if base else ""
    title = f"{A} vs {B}: Best Overall vs Best Budget {short_title} ({captured[:4]})"
    description = (f"{A} vs {B} compared: price, rating, specs and features side by side. "
                   f"Is the {money(diff) + ' ' if diff > 0 else ''}upgrade worth it? Our verdict from real Amazon data.")
    breadcrumb = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": site["brand"], "item": f"{base}/"},
        {"@type": "ListItem", "position": 2, "name": cat["title"], "item": f"{base}/{cat_page}"},
        {"@type": "ListItem", "position": 3, "name": f"{A} vs {B}", "item": canonical}]} if base else None
    faq = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": ans}} for q, ans in qa]}
    (OUT / compare_filename(cat["slug"])).write_text(
        page(site, title, body, description=description, canonical=canonical, image=a["image"],
             structured_data=jsonld(breadcrumb) + jsonld(faq), updated=captured,
             noindex=COMPARE_NOINDEX), encoding="utf-8")


# --------------------------------------------------------------- seasonal hub pages
# Gift guides and the Black Friday page, generated from the already-ranked category
# data so every pick stays in step with its category. Copy lives in data/seasonal.json.
def load_seasonal():
    path = DATA / "seasonal.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


SEASONAL = load_seasonal()
# data/holiday-prices.json: {asin: {price, rating, reviews_count, checked}} written by
# scripts/holiday_picks.py apply (a daily re-read of just the award listings while a holiday
# page is visible). Overlaid on the holiday pages only; category pages keep their own numbers.
HOLIDAY_PRICES = (json.loads((DATA / "holiday-prices.json").read_text(encoding="utf-8"))
                  if (DATA / "holiday-prices.json").exists() else {})


def holiday_price(p, cat, site):
    """(pick, date): the pick with holiday-prices numbers when that check is newer than the
    category's own capture, else the pick as ranked and the category's capture date."""
    hp = HOLIDAY_PRICES.get(p["asin"]) if p else None
    own = price_date(cat, site, p) if p else price_date(cat, site)
    if not hp or hp["checked"] < own or (hp["checked"] == own and hp["price"] != p.get("price")):
        return p, own
    if hp["checked"] == own:  # the same morning's check: page numbers stand, the list price applies
        return ({**p, "list_price": hp["list_price"]} if hp.get("list_price") else p), own
    q = {**p, "price": hp["price"], "rating": hp["rating"], "reviews_count": hp["reviews_count"]}
    return ({**q, "list_price": hp["list_price"]} if hp.get("list_price") else q), hp["checked"]


def list_note(p):
    """' · Amazon list price $X (N% off)' for a holiday card, when that check had a List Price above
    the price shown; else ''. The percentage is worked out from the two prices on the card."""
    lp, price = p.get("list_price"), p.get("price")
    if not isinstance(lp, (int, float)) or not isinstance(price, (int, float)) or lp <= price:
        return ""
    return f" &middot; Amazon list price {money(lp)} ({round((lp - price) / lp * 100)}% off)"


TYPICAL_DAYS = 90  # how far back a holiday card's "typical" price looks


def typical_price(asin, before):
    """Median of our price checks in the TYPICAL_DAYS before `before` (the holiday page's
    link_from, when early deals start), so a holiday card compares against what a pick usually
    sells for, not a price already cut for the sale. None with fewer than 2 checks in that window."""
    lo = (datetime.date.fromisoformat(before) - datetime.timedelta(days=TYPICAL_DAYS)).isoformat()
    pts = sorted(v for d, v in PRICE_HISTORY.get(asin, [])
                 if lo <= d < before and isinstance(v, (int, float)) and v > 0)
    if len(pts) < 2:
        return None
    m = len(pts) // 2
    return pts[m] if len(pts) % 2 else round((pts[m - 1] + pts[m]) / 2, 2)


def _day(iso):
    d = datetime.date.fromisoformat(iso)
    return f"{d:%b} {d.day}"


def holiday_note(p, day, before):
    """Small line under a holiday card's price: when it was checked, and the typical price before
    the sale started (with how far below it the price already is)."""
    note = f"price on {esc(day)}"
    t = typical_price(p["asin"], before)
    price = p.get("price")
    if t is not None and isinstance(price, (int, float)):
        note += f" &middot; typical before {_day(before)}: {money(t)}"
        if price <= t * 0.95:
            note += f" ({round((t - price) / t * 100)}% lower now)"
    return note + list_note(p)


def seasonal_pages():
    """[(slug, label, (link_from, link_until))] of enabled seasonal pages, for cross-links,
    the home strip and sitemap. On-site links show only from link_from up to (not including)
    link_until; see reveal_attr. The page itself stays live and indexed either way."""
    out = [(g["slug"], g.get("label") or g["title"].split(" (")[0], (g.get("link_from"), g.get("link_until")))
           for g in SEASONAL.get("gifts", []) if g.get("enabled")]
    out += [(h["slug"], h["label"], (h.get("link_from"), h.get("link_until"))) for h in holiday_configs()]
    return out


def holiday_configs():
    """Every enabled holiday deal page, normalized: the black_friday block (kept under its own
    key because make_pins.py reads it) plus each entry of the holidays list. Each config has
    slug, label, key_dates [{label, date}], dates_note, deal_name and faq_heading."""
    out = []
    bf = SEASONAL.get("black_friday")
    if bf and bf.get("enabled"):
        out.append({**bf, "label": f"Black Friday Tool Deals {bf['year']}",
                    "key_dates": [{"label": "Black Friday", "date": bf["black_friday"]},
                                  {"label": "Cyber Monday", "date": bf["cyber_monday"]}],
                    "dates_note": "Early deals usually start the week before.",
                    "deal_name": "Black Friday", "faq_heading": "Black Friday tool questions"})
    out += [dict(h) for h in SEASONAL.get("holidays", []) if h.get("enabled")]
    for h in out:  # a phase that has started replaces the fields it names; one still ahead waits
        ph = h.get("phase")
        h["_phase_pending"] = ph if ph and NOW < when(ph["from"]) else None
        if ph and not h["_phase_pending"]:
            h.update({k: v for k, v in ph.items() if k != "from"})
    return out


NOW = datetime.datetime.now()  # local time; phases switch on the minute


def when(s):
    """datetime from 'YYYY-MM-DD' (midnight) or 'YYYY-MM-DDTHH:MM'."""
    return datetime.datetime.fromisoformat(s if "T" in s else s + "T00:00")


def phase_attrs(cfg, text=None, cls=None, doc=None):
    """data-phase-* attributes for an element that changes when cfg's pending phase starts."""
    ph = cfg.get("_phase_pending")
    if not ph:
        return ""
    out = f' data-phase-from="{esc(ph["from"])}"'
    if text is not None:
        out += f' data-phase-text="{esc(text)}"'
    if cls is not None:
        out += f' data-phase-cls="{esc(cls)}"'
    if doc is not None:
        out += f' data-phase-doc="{esc(doc)}"'
    return out


def phase_value(cfg, key):
    """What cfg[key] becomes once its pending phase starts."""
    ph = cfg.get("_phase_pending") or {}
    return ph.get(key, cfg.get(key))


def link_phase_attrs(slug, arrow=False, themed=False):
    """Phase attributes for a link to a holiday page: new label (and theme class for strip buttons)."""
    for h in holiday_configs():
        if h.get("slug") == slug and h["_phase_pending"]:
            nh = {**h, **h["_phase_pending"]}
            label = nh["label"] + (" \u2192" if arrow else "")
            return phase_attrs(h, text=label, cls=f" hol hol-{holiday_theme(nh)}" if themed else None)
    return ""



# Holiday buttons wear their holiday: a seasonal.json holiday entry may set "theme" explicitly;
# otherwise the slug picks one below (first keyword match wins). A holiday that matches nothing
# gets the generic "festive" look and the build prints a warning, so add a keyword (and CSS in
# HOLIDAY_THEME_CSS) or set "theme" on the entry. Gift guides are year-round and stay plain.
HOLIDAY_THEMES = [
    ("patriotic", ("veterans", "memorial", "july-4", "4th-of-july", "fourth-of-july", "independence",
                   "presidents", "labor-day", "flag-day")),
    ("christmas", ("christmas", "xmas")),
    ("new-year", ("new-year", "new-years")),
    ("black-friday", ("black-friday",)),
    ("cyber-monday", ("cyber-monday",)),
    ("prime-day", ("prime-day", "prime-big-deal")),
    ("thanksgiving", ("thanksgiving",)),
    ("halloween", ("halloween",)),
    ("valentines", ("valentine",)),
    ("st-patricks", ("st-patrick", "saint-patrick")),
    ("easter", ("easter",)),
    ("mothers-day", ("mothers-day", "mother-s-day")),
    ("fathers-day", ("fathers-day", "father-s-day")),
    ("back-to-school", ("back-to-school",)),
]
HOLIDAY_THEME_NAMES = {t for t, _ in HOLIDAY_THEMES} | {"festive"}


def holiday_theme(cfg):
    """Theme name for a holiday config: its "theme" key, else the first slug keyword match."""
    if cfg.get("theme") in HOLIDAY_THEME_NAMES:
        return cfg["theme"]
    slug = cfg.get("slug", "")
    for theme, words in HOLIDAY_THEMES:
        if any(w in slug for w in words):
            return theme
    print(f"  WARNING: holiday {slug!r} has no button theme; using 'festive'. "
          f"Set \"theme\" in seasonal.json or add it to HOLIDAY_THEMES.")
    return "festive"


def seasonal_theme_class(slug):
    """' hol hol-<theme>' for a holiday page's strip button, '' for gift guides."""
    for h in holiday_configs():
        if h.get("slug") == slug:
            return f" hol hol-{holiday_theme(h)}"
    return ""


# Header logo wears the same holiday theme while that holiday's strip button is visible
# (link_from up to link_until; when windows overlap the later-starting holiday wins), plus an
# optional one-line "logo_note" from seasonal.json under the logo. Build time renders today's
# state; HOL_HEAD_JS re-checks the date in the browser so it flips on the right day without a build.
# Per theme: (background, border, outer ring, logo text, note text, stripe band or none).
HOLIDAY_LOGO = {
    "patriotic": ("radial-gradient(circle,rgba(255,255,255,.3) 1px,transparent 1.6px) 0 0/12px 12px,#0a3161",
                  "#fff", "#b22234", "#fff", "#fff", "repeating-linear-gradient(180deg,#b22234 0 3px,#fff 3px 6px)"),
    "christmas": ("#0b5d2a", "#c8102e", "#fff", "#fff", "#ff5a6e", "repeating-linear-gradient(135deg,#c8102e 0 6px,#fff 6px 12px)"),
    "new-year": ("radial-gradient(circle,rgba(245,215,110,.75) 1px,transparent 1.6px) 0 0/14px 14px,linear-gradient(135deg,#0b0b1e,#2a1f5c)",
                 "#d4af37", "#d4af37", "#f5d76e", "#f5d76e", "none"),
    "black-friday": ("#000", "#ffd400", "#ffd400", "#ffd400", "#ffd400", "none"),
    "cyber-monday": ("linear-gradient(135deg,#0f0c29,#302b63)", "#ff00c8", "#00e5ff", "#00e5ff", "#00e5ff", "none"),
    "prime-day": ("linear-gradient(135deg,#0b3d91,#00a8e1)", "#ffb400", "#ffb400", "#fff", "#4fc3f7", "none"),
    "thanksgiving": ("linear-gradient(135deg,#7a3e12,#c2601d)", "#e8a33d", "#e8a33d", "#ffe8c2", "#e8a33d", "none"),
    "halloween": ("#1a1023", "#ff8c1a", "#ff8c1a", "#ff8c1a", "#ff8c1a", "repeating-linear-gradient(135deg,#ff8c1a 0 6px,#111 6px 12px)"),
    "valentines": ("linear-gradient(135deg,#c9184a,#ff4d6d)", "#ffccd5", "#c9184a", "#fff", "#ff8fa3", "none"),
    "st-patricks": ("#0b6e3a", "#f5c542", "#f5c542", "#fff", "#5fd38d", "none"),
    "easter": ("linear-gradient(135deg,#ffd6e8,#cde7ff,#e2f7d0)", "#b39ddb", "#b39ddb", "#3b2a5a", "#cbb8f0", "none"),
    "mothers-day": ("linear-gradient(135deg,#f8bbd0,#e1bee7)", "#ec407a", "#ec407a", "#4a1942", "#f48fb1", "none"),
    "fathers-day": ("linear-gradient(135deg,#1b2a41,#324a5f)", "#c08a52", "#c08a52", "#f2d0a4", "#f2d0a4", "none"),
    "back-to-school": ("#f2c200", "#1d1d1d", "#f2c200", "#1d1d1d", "#f2c200", "none"),
    "festive": ("linear-gradient(135deg,#7b1e3a,#c0392b)", "#f1c40f", "#f1c40f", "#fff", "#f1c40f", "none"),
}

HOL_HEAD_JS = ("<script>(function(){var L=%s,n=new Date(),a=null;"
               "function d(s){var p=s.split(/[-T:]/);return new Date(+p[0],p[1]-1,+p[2],+(p[3]||0),+(p[4]||0));}"
               "L.forEach(function(x){if(n>=d(x[0])&&n<d(x[1]))a=x;});"
               "var h=document.currentScript.parentNode;"
               "h.className=h.className.replace(/\\s*hol-\\S+/g,'');if(a)h.className+=' hol-head hol-'+a[2];"
               "h.querySelectorAll('.hol-note').forEach(function(e){"
               "e.hidden=!(a&&e.getAttribute('data-hol-from')==a[0]);});})();</script>")

_HOL_HEAD = None


def hol_head():
    """(extra header classes, notes + script html) for the holiday logo theme."""
    global _HOL_HEAD
    if _HOL_HEAD is not None:
        return _HOL_HEAD
    today = datetime.date.today()
    items = []
    for h in holiday_configs():
        if not (h.get("link_from") and h.get("link_until")
                and today < datetime.date.fromisoformat(h["link_until"])):
            continue
        ph = h["_phase_pending"]
        if ph:  # split the window at the phase start so the header flips on that minute
            items.append((h["link_from"], ph["from"], holiday_theme(h), h.get("logo_note", "")))
            items.append((ph["from"], h["link_until"], holiday_theme({**h, **ph}),
                          ph.get("logo_note", h.get("logo_note", ""))))
        else:
            items.append((h["link_from"], h["link_until"], holiday_theme(h), h.get("logo_note", "")))
    items.sort()
    for lf, lu, th, note in items:
        if not note:
            print(f"  WARNING: holiday window {lf}..{lu} ({th}) has no logo_note; every holiday "
                  f"needs a one-line message under the logo. Add it in seasonal.json.")
    if not items:
        _HOL_HEAD = ("", "")
        return _HOL_HEAD
    active = None
    for it in items:
        if when(it[0]) <= NOW:
            active = it
    cls = f" hol-head hol-{active[2]}" if active else ""
    notes = "".join(f'<p class="hol-note" data-hol-from="{esc(lf)}"{"" if active and lf == active[0] else " hidden"}>{esc(note)}</p>'
                    for lf, lu, th, note in items if note)
    js = HOL_HEAD_JS % json.dumps([[lf, lu, th] for lf, lu, th, _ in items], separators=(",", ":"))
    _HOL_HEAD = (cls, "\n  " + notes + js)
    return _HOL_HEAD


def hol_logo_img():
    """Transparent-background logo copy (docs/assets/logo-clear.webp) shown on the holiday
    background instead of the standard logo's black box; only emitted while a holiday window is set."""
    return ('<img class="logo-hol" src="assets/logo-clear.webp" width="336" height="112" alt="ToolboxTop10" loading="lazy">'
            if hol_head()[1] else "")


def hol_logo_css():
    out = []
    for t, (bg, bd, ring, ink, note, band) in HOLIDAY_LOGO.items():
        out.append(f"header.hol-{t}{{--hol-bg:{bg};--hol-bd:{bd};--hol-ring:{ring};--hol-ink:{ink};"
                   f"--hol-note:{note};--hol-band:{band}}}")
    return "\n".join(out) + "\n"

def reveal_attr(window):
    """Show a link only inside its (link_from, link_until) window (YYYY-MM-DD, either may be
    None). The page itself stays live and in the sitemap, so search engines index it;
    REVEAL_JS shows/hides the link on the day, and any build after that renders it plainly."""
    link_from, link_until = window if isinstance(window, tuple) else (window, None)
    today = datetime.date.today()
    if link_until and today >= datetime.date.fromisoformat(link_until):
        return " hidden"
    out = ""
    if link_from and today < datetime.date.fromisoformat(link_from):
        out += f' hidden data-show-from="{esc(link_from)}"'
    if link_until:
        out += f' data-hide-from="{esc(link_until)}"'
    return out


# A holiday "phase" (seasonal.json: "phase": {"from": "YYYY-MM-DDTHH:MM", theme, label, title,
# subtitle, intro, logo_note, deal_name, faq_heading}) swaps a holiday page's look and wording at
# that minute, e.g. Black Friday -> Cyber Monday. A build after "from" renders the phase plainly;
# pages built before it carry data-phase-* attributes and PHASE_JS flips them in the browser.
PHASE_JS = ("document.querySelectorAll('[data-phase-from]').forEach(function(e){"
            "if(n<d(e.getAttribute('data-phase-from')))return;"
            "var c=e.getAttribute('data-phase-cls');"
            "if(c!==null)e.className=e.className.replace(/(^|\\s)hol(-\\S+)?(?=\\s|$)/g,'')+c;"
            "var t=e.getAttribute('data-phase-text');"
            "if(t!==null){var f=e.firstChild;if(f&&f.nodeType==3&&e.children.length)f.nodeValue=t+' ';else e.textContent=t;}"
            "var x=e.getAttribute('data-phase-doc');if(x)document.title=x;});")

REVEAL_JS = ("<script>function d(s){var p=s.split(/[-T:]/);return new Date(+p[0],p[1]-1,+p[2],+(p[3]||0),+(p[4]||0));}"
             "var n=new Date();"
             "document.querySelectorAll('[data-show-from]').forEach(function(e){"
             "if(n>=d(e.getAttribute('data-show-from')))e.hidden=false;});"
             "document.querySelectorAll('[data-hide-from]').forEach(function(e){"
             "if(n>=d(e.getAttribute('data-hide-from')))e.hidden=true;});" + PHASE_JS + "</script>")


def gift_pick(cat, lo, hi):
    """Best-scoring product in [lo, hi]. Where a category sells kits, only kits
    qualify — nobody wants to unwrap a cordless tool with no battery. Unbranded
    ("Generic") listings are skipped: fine to buy for yourself, a poor gift."""
    pool = cat["products"]
    if any("kit" in p["features"] for p in pool):
        pool = [p for p in pool if p["features"].get("kit")]
    pool = [p for p in pool if lo <= p["price"] <= hi and p["brand"].lower() != "generic"]
    return max(pool, key=lambda p: (p["score"], p["reviews_count"])) if pool else None


def cat_name(cat):
    """'The 10 Best Cordless Drills' -> 'Cordless Drills'."""
    return re.sub(r"^The \d+ Best ", "", cat["title"])


def render_pick_card(p, cat, site, label=None, price_note="", tags="", anchor=None):
    url = amazon_url(p["asin"], site["affiliate_tag"], site["amazon_domain"])
    tag = f'<span class="badge {esc(p["badge_kind"] or "")}">{esc(label)}</span>' if label else ""
    return f"""
      <article class="card pick-card" id="{esc(anchor or cat['slug'])}">
        <div class="card-head">
          <div class="card-img"><img src="{esc(thumb(p['image']))}" alt="{esc(p['name'])}" loading="lazy"></div>
          <div class="card-title">
            {best_of.ribbons(p['asin'])}
            {tag}
            <div class="brand">{esc(cat_name(cat))} &middot; {esc(p['brand'])}</div>
            <h3>{esc(p['name'])}</h3>
            <div class="rate">{stars(p['rating'])} <b>{p['rating']}</b>
              <span class="muted">{p['reviews_count']:,} reviews &middot; score {p['score']}/100</span></div>
            {f'<div class="tags">{tags}</div>' if tags else ''}
          </div>
          <div class="card-buy">
            <div class="price">{money(p['price'])}</div>
            <a class="btn" href="{url}" target="_blank" rel="sponsored nofollow noopener">Check today's price</a>{render_also_at(p, site)}
            <div class="tiny muted">{price_note}</div>
          </div>
        </div>
        <p class="verdict">{esc(p['verdict'])}</p>
        <p class="tiny"><a class="pick-more" href="{esc(cat['slug'])}.html#{esc(p['asin'])}">Ranked #{p['rank']} of {len(cat['products'])} {esc(cat_name(cat).lower())} &mdash; see the full list &rarr;</a></p>
      </article>"""


TOOLS_FIRST = {"wireless": 0, "wired": 1, "hand": 2, "measure": 3, "garage": 4, "yard": 5, "air": 6, "storage": 7}


def _grouped(site, by_slug, pick, order=None):
    """Picks per home group, in home-page order (or by `order`). pick(cat) -> html or ''."""
    out = []
    groups = sorted(HOME_GROUPS, key=lambda g: order.get(g[2], 9)) if order else HOME_GROUPS
    for label, _sub, key in groups:
        cards = [pick(by_slug[c["slug"]]) for c in site["categories"]
                 if c.get("power") == key and c["slug"] in by_slug]
        cards = [c for c in cards if c]
        if cards:
            out.append(f'<section class="pick-group"><h2>{esc(label)}</h2>{"".join(cards)}</section>')
    return "".join(out)


def _seasonal_related(current):
    links = "".join(f'<li{reveal_attr(lf)}><a href="{s}.html"{link_phase_attrs(s)}>{esc(t)}</a></li>'
                    for s, t, lf in seasonal_pages() if s != current)
    return f'<section class="guide"><h2>More holiday guides</h2><ul class="vs-related">{links}</ul></section>' if links else ""


def _write_hub(site, cfg, body, captured_dates, extra_sd=None, image=None):
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    canonical = f"{base}/{cfg['slug']}.html" if base else ""
    faq = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q["q"], "acceptedAnswer": {"@type": "Answer", "text": q["a"]}}
        for q in cfg.get("faq", [])]}
    breadcrumb = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": site["brand"], "item": f"{base}/"},
        {"@type": "ListItem", "position": 2, "name": cfg["title"], "item": canonical}]} if base else None
    updated = max(captured_dates) if captured_dates else site["updated"]
    (OUT / f"{cfg['slug']}.html").write_text(
        page(site, f"{cfg['title']} — {site['brand']}", body, description=cfg["subtitle"],
             canonical=canonical, image=image, structured_data=jsonld(breadcrumb, extra_sd) + jsonld(faq),
             updated=updated, noindex=bool(cfg.get("noindex"))), encoding="utf-8")
    return updated


def _itemlist(name, items, base):
    return {"@context": "https://schema.org", "@type": "ItemList", "name": name,
            "numberOfItems": len(items), "itemListElement": [
                {"@type": "ListItem", "position": i, "name": f"{p['brand']} {p['model']}",
                 "url": f"{base}/{cat['slug']}.html#{p['asin']}"} for i, (cat, p) in enumerate(items, 1)]}


def premium_tags(p, cat, cordless):
    """Battery platform + bare-tool warning for a cordless premium pick (pro cordless
    tools are often sold tool-only, which is only a good gift for a brand owner)."""
    if not cordless:
        return ""
    tags = []
    brand = next((b for b in BRANDS if b["brand"].lower() == p["brand"].lower()), None)
    plat = brand_platform(p, brand) if brand else None
    if plat:
        tags.append(f'<span class="tag">{esc(p["brand"])} {esc(plat)}</span>')
    if any("kit" in x["features"] for x in cat["products"]):
        tags.append('<span class="tag">Kit: battery + charger</span>' if p["features"].get("kit")
                    else '<span class="tag">Bare tool: battery sold separately</span>')
    return "".join(tags)


def build_gift_page(site, cfg, by_slug):
    premium = cfg.get("kind") == "premium"
    lo, hi = cfg.get("min_price", 0), cfg.get("max_price", 0)
    power = {c["slug"]: c.get("power") for c in site["categories"]}
    chosen = []

    def pick(cat):
        if premium:
            p = next((x for x in sorted(cat["products"], key=lambda x: x["rank"]) if x.get("premium")), None)
        else:
            p = gift_pick(cat, lo, hi)
        if not p:
            return ""
        chosen.append((cat, p))
        note = f"price on {esc(price_date(cat, site, p))}"
        # Air tools are useless without a compressor; say so on the card.
        air = ('<span class="tag">Needs an air compressor</span>'
               if power.get(cat["slug"]) == "air" and cat["slug"] != "air-compressors" else "")
        if premium:
            return render_pick_card(p, cat, site, "Money No Object", note,
                                    premium_tags(p, cat, power.get(cat["slug"]) == "wireless") + air)
        return render_pick_card(p, cat, site, price_note=note, tags=air)

    groups = _grouped(site, by_slug, pick, TOOLS_FIRST if premium else None)
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    dates = [cat_date(cat, site) for cat, _ in chosen]  # page date: captures only, never price-only passes
    body = f"""
  {render_quicknav(nav_groups_from_site(site), compact=True, back_home=True)}
  <section class="lead">
    <h1>{esc(cfg['title'])}</h1>
    <p class="sub">{esc(cfg['subtitle'])}</p>
    <p class="intro">{esc(cfg['intro'])}</p>
    <p class="muted">{len(chosen)} gifts, one per category{f", from {money(min(p['price'] for _, p in chosen))} to {money(max(p['price'] for _, p in chosen))}" if premium and chosen else ""}. Prices were captured from Amazon
    {f"on {esc(min(dates))}" if dates and min(dates) == max(dates) else f"between {esc(min(dates))} and {esc(max(dates))}" if dates else ""}
    and change often, so check the live price before you buy.</p>
  </section>
  {groups}
  <section class="guide"><h2>Gift-buying questions</h2>{render_guide(cfg.get('faq', []))}</section>
  {_seasonal_related(cfg['slug'])}"""
    return _write_hub(site, cfg, body, dates, _itemlist(cfg["title"], chosen, base) if base else None,
                      chosen[0][1]["image"] if chosen else None)


def _long_date(iso):
    d = datetime.date.fromisoformat(iso)
    return f"{d:%A, %B} {d.day}, {d.year}"


def build_holiday(site, cfg, by_slug):
    rows, dates = [], []
    before = cfg["link_from"]  # early deals start about when the page goes visible

    def pick(entry):
        cat, overall, budget = entry
        overall, d_o = holiday_price(overall, cat, site)
        budget, d_b = holiday_price(budget, cat, site) if budget else (budget, d_o)
        dates.extend([d_o, d_b])
        rows.append((cat, overall, budget))
        cards = render_pick_card(overall, cat, site, "Best Overall", holiday_note(overall, d_o, before))
        if budget and budget["asin"] != overall["asin"]:
            cards += render_pick_card(budget, cat, site, "Best Budget", holiday_note(budget, d_b, before),
                                      anchor=f"{cat['slug']}-budget")
        return cards

    groups = _grouped(site, by_slug, pick)
    fallback = []

    def typical_cell(p):
        t = typical_price(p["asin"], before)
        if t is None:
            fallback.append(p["asin"])
            return f"{money(p['price'])}*"
        return money(t)

    table_rows = "".join(
        f'<tr><td><a href="#{esc(cat["slug"])}">{esc(cat_name(cat))}</a></td>'
        f'<td>{esc(_short(o))}</td><td>{typical_cell(o)}</td>'
        f'<td>{esc(_short(b)) if b else "&mdash;"}</td><td>{typical_cell(b) if b else "&mdash;"}</td></tr>'
        for cat, o, b in rows)
    star = " * Too few checks before then, so this is the latest price." if fallback else ""
    key_dates = " ".join(f"<b>{esc(k['label'])}:</b> {_long_date(k['date'])}." for k in cfg["key_dates"])
    body = f"""
  {render_quicknav(nav_groups_from_site(site), compact=True, back_home=True)}
  <section class="lead">
    <h1{phase_attrs(cfg, text=phase_value(cfg, 'title'), doc=f"{phase_value(cfg, 'title')} — {site['brand']}")}>{esc(cfg['title'])}</h1>
    <p class="sub"{phase_attrs(cfg, text=phase_value(cfg, 'subtitle'))}>{esc(cfg['subtitle'])}</p>
    <p class="intro"{phase_attrs(cfg, text=phase_value(cfg, 'intro'))}>{esc(cfg['intro'])}</p>
  </section>
  <section class="deals">
    <h2>Key dates</h2>
    <p>{key_dates} {esc(cfg.get('dates_note', ''))}
    Every button below opens the live Amazon listing, so you see
    today's price next to the typical price we recorded.</p>
  </section>
  <section class="compare" id="price-to-beat">
    <h2>Price-to-beat cheat sheet</h2>
    <p class="swipe-hint">Swipe the table sideways for more columns &rarr;</p>
    <div class="tablewrap"><table class="bf-table"><tr><th>Category</th><th>Best Overall</th><th>Typical</th>
      <th>Best Budget</th><th>Typical</th></tr>{table_rows}</table></div>
    <p class="tiny muted">"Typical" is the middle of our Amazon price checks in the {TYPICAL_DAYS} days
    before {_day(before)}, before the early deals. The cards show the latest price we saw
    ({esc(min(dates))} to {esc(max(dates))}). If the <span{phase_attrs(cfg, text=phase_value(cfg, 'deal_name'))}>{esc(cfg['deal_name'])}</span> price is at or above
    the typical price, it isn't a deal.{star}</p>
  </section>
  {groups}
  <section class="guide"><h2{phase_attrs(cfg, text=phase_value(cfg, 'faq_heading'))}>{esc(cfg['faq_heading'])}</h2>{render_guide(cfg.get('faq', []))}</section>
  {_seasonal_related(cfg['slug'])}"""
    return _write_hub(site, cfg, body, dates)


def build_best_of(site, cat_list, today):
    """Best of 2026 table (best_of.py). noindex and unlinked until best_of.REVEAL_DATE; returns the
    sitemap entry (slug, lastmod) once public, else None."""
    rows = best_of.rows_for_page(site, cat_list)  # the freeze itself is `python best_of.py freeze`
    live = {c["slug"] for c in site["categories"]}
    public = best_of.is_public(today)

    def cat_cell(r):
        return (f'<a href="{esc(r["slug"])}.html">{esc(r["category"])}</a>' if r["slug"] in live
                else esc(r["category"]))

    def as_of(iso):
        d = datetime.date.fromisoformat(iso)
        return f"{d:%b} {d.day}"

    table_rows = "".join(
        f'<tr id="{best_of.row_id(r)}"><td>{cat_cell(r)}</td><td>{best_of.ribbon(r, link=False, category=False)}</td><td>{esc(r["title"])}</td>'
        f'<td>{money(r["price"])}<br><span class="tiny muted">as of {as_of(r["price_date"])}</span></td>'
        f'<td>{r["rating"]}</td><td>{r["reviews_count"]:,}</td>'
        f'<td><a class="btn" href="{amazon_url(r["asin"], site["affiliate_tag"], site["amazon_domain"])}"'
        f' target="_blank" rel="sponsored nofollow noopener">View on Amazon</a></td>'
        f'<td>{best_of.badge_cell(r, site["brand"], "https://" + site["custom_domain"])}</td></tr>'
        for r in rows)
    locked = best_of.frozen_on()
    lock_note = (f"These picks were locked on {datetime.date.fromisoformat(locked):%B} "
                 f"{datetime.date.fromisoformat(locked).day}, {locked[:4]}." if locked else
                 "The picks lock on December 31, 2026. Until then this table follows each category's current awards.")
    body = f"""
  {render_quicknav(nav_groups_from_site(site), compact=True, back_home=True)}
  <section class="lead">
    <h1>Best of 2026</h1>
    <p class="sub">Every category's Best Overall, Best Budget and Money No Object pick for 2026.</p>
    <p class="intro">{lock_note} Prices are re-checked on Amazon regularly; each one shows the date it was last checked.</p>
  </section>
  <section class="compare" id="best-of-2026">
    <p class="swipe-hint">Swipe the table sideways for more columns &rarr;</p>
    <div class="tablewrap"><table class="bf-table"><tr><th>Category</th><th>Award</th><th>Product</th>
      <th>Current price</th><th>Rating</th><th>Reviews</th><th>Link</th><th>Badge</th></tr>{table_rows}</table></div>
  </section>"""
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    # Page date from captures only: daily price checks never move the sitemap lastmod.
    updated = max((cat_date(c, site) for c in cat_list), default=site["updated"])
    (OUT / f"{best_of.SLUG}.html").write_text(
        page(site, f"Best of 2026 — {site['brand']}", body,
             description="Every category's Best Overall, Best Budget and Money No Object pick for 2026.",
             canonical=f"{base}/{best_of.SLUG}.html" if base else "", updated=updated, noindex=not public),
        encoding="utf-8")
    return (best_of.SLUG, updated) if public else None


def build_seasonal(site, cats):
    """Build every enabled seasonal page; returns [(slug, lastmod)] for the sitemap
    (pages flagged noindex are built but left out)."""
    by_slug = {cat["slug"]: (cat, overall, budget) for cat, overall, budget in cats}
    built = []
    for g in SEASONAL.get("gifts", []):
        if g.get("enabled"):
            lastmod = build_gift_page(site, g, {s: v[0] for s, v in by_slug.items()})
            if not g.get("noindex"):
                built.append((g["slug"], lastmod))
    for h in holiday_configs():
        lastmod = build_holiday(site, h, by_slug)
        if not h.get("noindex"):
            built.append((h["slug"], lastmod))
    return built


def render_best_of_link():
    """Home-page link to the Best of 2026 table, hidden until best_of.REVEAL_DATE (REVEAL_JS shows it on the day)."""
    return (f'<section class="deals seasonal-strip"{reveal_attr((best_of.REVEAL_DATE, None))}>'
            '<h2>Best of 2026</h2><p>Every category&rsquo;s 2026 award winners in one table.</p>'
            f'<div class="strip-links"><a class="btn" href="{best_of.SLUG}.html">See the Best of 2026 &rarr;</a></div></section>')


def render_seasonal_strip():
    pages = seasonal_pages()
    if not pages:
        return ""
    links = "".join(f'<a class="btn{seasonal_theme_class(s)}" href="{s}.html"{reveal_attr(lf)}{link_phase_attrs(s, arrow=True, themed=True)}>{esc(t)} &rarr;</a>' for s, t, lf in pages)
    return f"""
  <section class="deals seasonal-strip">
    <h2>Holiday gift guides</h2>
    <p>Our top-ranked tool picks, sorted by budget.</p>
    <div class="strip-links">{links}</div>
  </section>"""


# ------------------------------------------------------------------ brand hub pages
# "Best DEWALT tools" etc.: the brand's top-ranked product in every category where it
# made our top 10, for readers staying on one battery platform. Copy in data/brands.json.
def load_brands():
    path = DATA / "brands.json"
    return json.loads(path.read_text(encoding="utf-8")).get("brands", []) if path.exists() else []


BRANDS = [b for b in load_brands() if b.get("enabled")]
for _b in BRANDS:
    for _k in ("button", "button_text"):
        if _b.get(_k) and not re.fullmatch(r"#[0-9A-Fa-f]{6}", _b[_k]):
            raise SystemExit(f"data/brands.json: {_b['brand']} {_k}={_b[_k]!r} is not a #RRGGBB color")


def brand_style(cfg):
    """Inline CSS variables so this brand's buttons use its own colors."""
    if not cfg.get("button"):
        return ""
    return f' style="--brand-btn:{cfg["button"]};--brand-btn-ink:{cfg.get("button_text", "#000000")}"'


def brand_platform(p, cfg):
    for rule in cfg.get("platforms", []):
        if re.search(rule["match"], p["name"], re.I):
            return rule["label"]
    return None


def render_brand_card(p, cat, site, cfg, others, cordless):
    url = amazon_url(p["asin"], site["affiliate_tag"], site["amazon_domain"])
    name = cat_name(cat)
    ranked = sorted(cat["products"], key=lambda x: x["rank"])
    top = ranked[0]
    tags = []
    plat = brand_platform(p, cfg)
    if plat:
        tags.append(f'<span class="tag">{esc(plat)}</span>')
    # "kit" means battery + charger only for cordless tools (corded kits are case/accessory kits).
    if cordless and any("kit" in x["features"] for x in cat["products"]):
        tags.append('<span class="tag">Kit: battery + charger</span>' if p["features"].get("kit")
                    else '<span class="tag">Bare tool: battery sold separately</span>')
    if p["badge"]:
        tags.append(f'<span class="badge {esc(p["badge_kind"])}">{esc(p["badge"])}</span>')
    if p["badge_kind"] == "overall":
        verdict = f"This is also our <b>Best Overall</b> {esc(name.lower())} pick, from any brand."
    elif p["rank"] == 1:
        verdict = f"The <b>highest score of any brand</b> in our {esc(name.lower())} list."
    else:
        verdict = (f'Top score from any brand: the <a href="{esc(cat["slug"])}.html#{esc(top["asin"])}">'
                   f'{esc(_short(top))}</a> ({top["score"]}/100), {top["score"] - p["score"]} '
                   f'point{"s" if top["score"] - p["score"] != 1 else ""} ahead.')
    also = ""
    if others:
        links = ", ".join(f'<a href="{esc(cat["slug"])}.html#{esc(o["asin"])}">{esc(o["model"])}</a> (#{o["rank"]})'
                          for o in others)
        also = f'<p class="tiny muted brand-also">Also in our top 10: {links}</p>'
    return f"""
      <article class="card pick-card brand-card" id="{esc(cat['slug'])}">
        <div class="card-head">
          <div class="card-img"><img src="{esc(thumb(p['image']))}" alt="{esc(p['name'])}" loading="lazy"></div>
          <div class="card-title">
            <div class="brand">{esc(name)} &middot; ranked #{p['rank']} of {len(cat['products'])}</div>
            <h3>{esc(p['name'])}</h3>
            <div class="rate">{stars(p['rating'])} <b>{p['rating']}</b>
              <span class="muted">{p['reviews_count']:,} reviews &middot; score {p['score']}/100</span></div>
            <div class="tags">{"".join(tags)}</div>
          </div>
          <div class="card-buy">
            <div class="price">{money(p['price'])}</div>
            <a class="btn" href="{url}" target="_blank" rel="sponsored nofollow noopener">Check today's price</a>{render_also_at(p, site)}
            <div class="tiny muted">price on {esc(price_date(cat, site, p))}</div>
          </div>
        </div>
        <p class="verdict">{esc(p['verdict'])}</p>
        <p class="brand-vs">{verdict}</p>
        {also}
        <p class="tiny"><a class="pick-more" href="{esc(cat['slug'])}.html">See all 10 {esc(name.lower())} &rarr;</a></p>
      </article>"""


def build_brand_page(site, cfg, by_slug):
    want = cfg["brand"].lower()
    chosen, missing, dates, total, n_top, n_overall = [], [], [], 0, 0, 0
    sections = []
    # Battery platform is why people stay loyal, so cordless leads; storage goes last.
    for label, _sub, key in sorted(HOME_GROUPS, key=lambda g: TOOLS_FIRST.get(g[2], 9)):
        cards = []
        for c in site["categories"]:
            if c.get("power") != key or c["slug"] not in by_slug:
                continue
            cat = by_slug[c["slug"]]
            mine = sorted((p for p in cat["products"] if p["brand"].lower() == want), key=lambda p: p["rank"])
            if not mine:
                missing.append(cat)
                continue
            p = mine[0]
            chosen.append((cat, p))
            dates.append(cat_date(cat, site))
            total += len(mine)
            n_top += p["rank"] == 1
            n_overall += p["badge_kind"] == "overall"
            cards.append(render_brand_card(p, cat, site, cfg, mine[1:], key == "wireless"))
        if cards:
            sections.append(f'<section class="pick-group"><h2>{esc(label)}</h2>{"".join(cards)}</section>')
    brand = esc(cfg["brand"])
    miss = ""
    if missing:
        links = "".join(f'<li><a href="{esc(c["slug"])}.html">{esc(cat_name(c))}</a></li>' for c in missing)
        miss = (f'<section class="guide"><h2>Where {brand} didn\'t make our top 10</h2>'
                f'<p class="muted">No {brand} product made these lists when we last checked. '
                f'Here are the best picks from any brand:</p><ul class="vs-related brand-missing">{links}</ul></section>')
    others = [b for b in BRANDS if b["slug"] != cfg["slug"]]
    related = "".join(f'<li><a href="{b["slug"]}.html">Best {esc(b["brand"])} tools</a></li>' for b in others)
    related += "".join(f'<li{reveal_attr(lf)}><a href="{s}.html"{link_phase_attrs(s)}>{esc(t)}</a></li>' for s, t, lf in seasonal_pages())
    related_html = f'<section class="guide"><h2>More guides</h2><ul class="vs-related">{related}</ul></section>' if related else ""
    body = f"""
  {render_quicknav(nav_groups_from_site(site), compact=True, back_home=True)}
  <div class="brand-theme"{brand_style(cfg)}>
  <section class="lead">
    <h1>{esc(cfg['title'])}</h1>
    <p class="sub">{esc(cfg['subtitle'])}</p>
    <p class="intro">{esc(cfg['intro'])}</p>
  </section>
  <section class="deals brand-stats">
    <h2>{brand} at a glance</h2>
    <p><b>{total} {brand} tools</b> made our top-10 lists, across <b>{len(chosen)} of {len(by_slug)}</b> categories.
    {brand} scores highest of any brand in <b>{n_top}</b> of them and is our Best Overall pick in <b>{n_overall}</b>.
    Below is the best {brand} in each category, with an honest note wherever another brand ranked higher.</p>
  </section>
  {''.join(sections)}
  {miss}
  <section class="guide"><h2>{brand} questions</h2>{render_guide(cfg.get('faq', []))}</section>
  {related_html}
  </div>"""
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    return _write_hub(site, cfg, body, dates, _itemlist(cfg["title"], chosen, base) if base else None,
                      chosen[0][1]["image"] if chosen else None)


def build_brands(site, cats):
    by_slug = {cat["slug"]: cat for cat, _o, _b in cats}
    built = [(b, build_brand_page(site, b, by_slug)) for b in BRANDS]
    return [(b["slug"], lastmod) for b, lastmod in built if not b.get("noindex")]


def render_brand_link(ranked):
    """One line under a category page's quick answer: the brand pages for brands ranked on it."""
    here = {p["brand"].lower() for p in ranked}
    mine = [bd for bd in BRANDS if bd["brand"].lower() in here]
    if not mine:
        return ""
    links = ", ".join(f'<a href="{bd["slug"]}.html">{esc(bd["brand"])}</a>' for bd in mine)
    return f'\n  <p class="vs-link brand-link">Sticking with one brand? Our top pick in every category for {links}.</p>'


def render_brand_strip():
    # "home_strip": false keeps a brand off the classic home page (Adam, 2026-12-11: new brand
    # pages are linked from category and brand pages only, never added to the home page).
    strip = [b for b in BRANDS if b.get("home_strip", True)]
    if not strip:
        return ""
    links = "".join(f'<a class="btn ghost-btn brand-btn" href="{b["slug"]}.html"{brand_style(b)}>Best {esc(b["brand"])} tools &rarr;</a>' for b in strip)
    return f"""
  <section class="deals seasonal-strip brand-strip">
    <h2>Shop by brand</h2>
    <p>Staying on one battery platform? The top-ranked tool from each brand, in every category.</p>
    <div class="strip-links">{links}</div>
  </section>"""


# Home-page groups (label, blurb, power-key). Shared by the home sections and the
# quick-navigation dropdown so both stay in sync.
HOME_GROUPS = [
    ("Tool storage", "Boxes, chests, cabinets, and bags &mdash; keep every tool organized, portable, and secure.", "storage"),
    ("Wireless tools", "Battery powered &mdash; cut, drive, and drill anywhere, no cord.", "wireless"),
    ("Wired tools", "Corded &mdash; full unlimited power for the least money, never a dead battery.", "wired"),
    ("Air tools", "Compressors and the pneumatic nailers they drive &mdash; light tools, steady power.", "air"),
    ("Hand tools", "No batteries, no cords &mdash; the essentials every toolbox needs.", "hand"),
    ("Measuring & layout", "Levels, stud finders, and tape measures &mdash; mark it right before you cut.", "measure"),
    ("Garage & auto shop", "Shop equipment for working on your own vehicles &mdash; lifting, tires, diagnostics, and inspection.", "garage"),
    ("Yard & outdoor", "Battery and plug-in yard tools &mdash; blow, trim, cut, mow and clear snow without gas or a pull cord.", "yard"),
]


def nav_groups_from_site(site):
    """[(label, key, members)] straight from site.json — for pages that don't
    build the ranked results (category pages) but still need the nav dropdown."""
    out = []
    for label, _sub, key in HOME_GROUPS:
        members = [c for c in site["categories"] if c.get("power") == key]
        if members:
            out.append((label, key, members))
    return out


def twin_of(site, slug):
    """The corded/cordless counterpart of a category, if the site has one."""
    for a, b in (("corded-", "cordless-"), ("cordless-", "corded-")):
        if slug.startswith(a):
            other = b + slug[len(a):]
            return next((c for c in site["categories"] if c["slug"] == other), None)
    return None


RELATED_COUNT = 5


def render_related(site, cat):
    """Plain <a> links to the twin plus the next few categories in the same home group,
    wrapping around, so every category page gets crawlable links from its neighbours
    (the quick-nav dropdown is JavaScript and search engines don't follow it)."""
    power = next((c.get("power") for c in site["categories"] if c["slug"] == cat["slug"]), None)
    group = [c for c in site["categories"] if c.get("power") == power]
    i = next((n for n, c in enumerate(group) if c["slug"] == cat["slug"]), None)
    twin = twin_of(site, cat["slug"])
    picks = [twin] if twin else []
    if i is not None:
        for c in group[i + 1:] + group[:i]:
            if len(picks) >= RELATED_COUNT + bool(twin):
                break
            if c not in picks:
                picks.append(c)
    if not picks:
        return ""
    items = "".join(f'<li><a href="{c["slug"]}.html">The 10 best {esc(c["title"].lower())}</a></li>' for c in picks)
    return f'<section class="guide" id="related"><h2>Related tools</h2><ul class="vs-related">{items}</ul></section>'


def render_quicknav(nav_groups, compact=False, back_home=False):
    """Linked dropdowns (category -> sub-category) + Go button.

    nav_groups: list of (label, key, members).
    compact:    omit the heading/blurb; render as a slim top-of-page toolbar.
    back_home:  prepend a "Home" button that returns to the homepage (./).
    """
    if not nav_groups:
        return ""
    cat_opts = "".join(
        f'<option value="{esc(key)}">{esc(label)}</option>'
        for label, key, _ in nav_groups)
    data = {key: [{"slug": c["slug"], "title": c["title"]} for c in members]
            for label, key, members in nav_groups}
    js = """
    (function(){
      var cats = __DATA__;
      var catSel = document.getElementById('qn-category');
      var subSel = document.getElementById('qn-subcategory');
      var go = document.getElementById('qn-go');
      if(!catSel || !subSel || !go){ return; }
      function fillSubs(){
        var list = cats[catSel.value] || [];
        subSel.innerHTML = '<option value="">Sub-category\\u2026</option>';
        list.forEach(function(c){
          var o = document.createElement('option');
          o.value = c.slug; o.textContent = c.title;
          subSel.appendChild(o);
        });
        subSel.disabled = list.length === 0;
        updateGo();
      }
      function updateGo(){ go.disabled = !subSel.value; }
      function navigate(){ if(subSel.value){ window.location.href = subSel.value + '.html'; } }
      catSel.addEventListener('change', fillSubs);
      subSel.addEventListener('change', updateGo);
      go.addEventListener('click', navigate);
      subSel.addEventListener('keydown', function(e){ if(e.key === 'Enter'){ navigate(); } });
    })();
    """.replace("__DATA__", json.dumps(data))
    back = ('<a class="back-home" href="./">&larr; Home</a>\n      '
            if back_home else "")
    controls = f"""<div class="quicknav-controls">
      {back}<select id="qn-category" aria-label="Category">
        <option value="">Category&hellip;</option>
        {cat_opts}
      </select>
      <select id="qn-subcategory" aria-label="Sub-category" disabled>
        <option value="">Sub-category&hellip;</option>
      </select>
      <button type="button" id="qn-go" class="btn" disabled>Go</button>
    </div>"""
    if compact:
        return f"""
  <nav class="quicknav quicknav-bar" aria-label="Quick navigation">
    {controls}
    <script>{js}</script>
  </nav>"""
    return f"""
  <section class="quicknav" aria-labelledby="qn-h">
    <h2 id="qn-h">Quick navigation</h2>
    <p class="group-sub">Pick a category, choose a tool, and jump straight to its top&#8209;10 list.</p>
    {controls}
    <script>{js}</script>
  </section>"""


def render_request_form(site):
    return request_form.render(
        site.get("request_endpoint", ""),
        "Missing a tool type or feature?",
        "Tell us what you'd like ranked or added, and we'll email you when it's live.",
        "A tool type, brand or comparison you couldn't find here")


def build_home(site, cats):
    by_slug = {cat["slug"]: (cat, overall, budget) for cat, overall, budget in cats}

    def card(c):
        cat, overall, budget = by_slug[c["slug"]]
        return f"""
      <a class="cat-card" href="{esc(c['slug'])}.html">
        <h3>{esc(c['title'])}</h3>
        <p>{esc(c['blurb'])}</p>
        <div class="cat-picks">
          <span><b>Best Overall:</b> {esc(overall['brand'])} {esc(overall['model'])}</span>
          {f"<span><b>Best Budget:</b> {esc(budget['brand'])} {esc(budget['model'])}</span>" if budget else ""}
        </div>
        <span class="btn ghost">See the top {c['count']} &rarr;</span>
      </a>"""

    sections = []
    nav_groups = []
    for label, sub, key in HOME_GROUPS:
        members = [c for c in site["categories"] if c.get("power") == key and c["slug"] in by_slug]
        if not members:
            continue
        cards = "".join(card(c) for c in members)
        sections.append(
            f'\n  <details class="cats">'
            f'\n    <summary><h2>{esc(label)}</h2></summary>'
            f'\n    <button type="button" class="cats-collapse" hidden>Collapse</button>'
            f'\n    <p class="group-sub">{sub}</p>'
            f'\n    <div class="cat-grid">{cards}</div>\n  </details>')
        nav_groups.append((label, key, members))
    # "Major" brands = those appearing across more than one category, most-common first.
    counts, order = {}, []
    for c in site["categories"]:
        entry = by_slug.get(c["slug"])
        if not entry:
            continue
        for b in entry[0].get("_brands", []):
            if b not in counts:
                counts[b] = 0
                order.append(b)
            counts[b] += 1
    major = [b for b in order if counts[b] >= 2]
    major.sort(key=lambda b: (-counts[b], order.index(b)))
    if len(major) < 4:  # fallback for a small site: most-common brands overall
        major = sorted(order, key=lambda b: (-counts[b], order.index(b)))
    major = major[:10]
    dates = [cat_date(entry[0], site) for entry in by_slug.values()] or [site["updated"]]
    # Groups open on hover or click/tap and stay open; only the Collapse button
    # closes one. (Without JS the native <details> toggle still works.)
    hover_js = ("(function(){document.querySelectorAll('details.cats')"
                ".forEach(function(d){"
                "var s=d.querySelector('summary'),c=d.querySelector('.cats-collapse');"
                "c.hidden=false;"
                "d.addEventListener('mouseenter',function(){d.open=true;});"
                "s.addEventListener('click',function(e){e.preventDefault();d.open=true;});"
                "c.addEventListener('click',function(){d.open=false;s.focus();});"
                "});})();")
    body = f"""
  <section class="lead home">
    <h1>{esc(site['brand'])}</h1>
    <p class="sub">{esc(site['description'])}</p>
  </section>
  {render_seasonal_strip()}
  {render_best_of_link()}
  {render_brand_strip()}
  {render_quicknav(nav_groups)}
  <h2 class="shop-head">Shop by category</h2>
  {''.join(sections)}
  {render_home_deals(major, site, min(dates), max(dates))}
  {render_request_form(site)}
  <script>{hover_js}</script>"""
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    org = {"@context": "https://schema.org", "@type": "Organization", "name": site["brand"],
           "url": f"{base}/" if base else "", "logo": f"{base}/assets/logo.png" if base else ""}
    if site.get("same_as"):
        org["sameAs"] = site["same_as"]
    if site.get("contact_email"):
        org["email"] = site["contact_email"]
    website = {"@context": "https://schema.org", "@type": "WebSite", "name": site["brand"],
               "url": f"{base}/" if base else "", "description": site["description"]}
    # The public home (docs/index.html) is the React page react_home.py builds at the end of main().
    # This classic page stays as docs/index-classic.html (noindex, canonical to the home): the React
    # home reads its group subtitles and major-brands list, and it is the fallback if Node is missing.
    def classic(noindex):
        return page(site, f"{site['brand']} — {site['tagline']}", body, is_home=True,
                    canonical=f"{base}/" if base else "", structured_data=jsonld(org, website),
                    updated=max(dates), download=ALL_CSV if base else None, noindex=noindex)
    (OUT / "index-classic.html").write_text(classic(True), encoding="utf-8")
    # Indexable copy: react_home uses it for the head tags, and writes it as docs/index.html
    # when the React build can't run (no Node, rollback with TBT_HOME_SKIP=1).
    return classic(False)


def build_about(site, cats):
    """About & methodology page: no personal details, just how the site works."""
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    email = site.get("contact_email", "")
    storefront = site.get("storefront_url")
    storefront_para = f"""
    <p>Our badge picks are also collected in lists on our Amazon storefront:
    <a href="{esc(storefront)}" target="_blank" rel="sponsored nofollow noopener">Shop our picks on Amazon</a>.
    Purchases made there can earn {esc(site['brand'])} a commission too, the same way as the links on
    this site.</p>""" if storefront else ""
    rows = []
    for cat, _, _ in sorted(cats, key=lambda t: t[0]["title"]):
        w, fw = cat["weights"], cat.get("feature_weights", {})
        feats = ", ".join(re.sub(r" \(.*\)$", "", FEATURE_PROSE.get(k, k.replace("_", " "))) for k, _ in
                          sorted(fw.items(), key=lambda kv: -kv[1]))
        rows.append(f'<tr><td><a href="{esc(cat["slug"])}.html">{esc(cat["title"])}</a></td>'
                    f'<td class="c">{round(w["rating"] * 100)}%</td><td class="c">{round(w["reviews"] * 100)}%</td>'
                    f'<td class="c">{round(w["features"] * 100)}%</td><td>{esc(feats)}</td>'
                    f'<td class="c">{listing_age.review_ceiling(cat, 60000):,}</td><td class="c">${cat["budget_cap"]}</td></tr>')
    newest = max(c.get("data_captured") or site["updated"] for c, _, _ in cats)
    body = f"""
  {render_quicknav(nav_groups_from_site(site), compact=True, back_home=True)}
  <section class="lead about">
    <h1>About {esc(site['brand'])} and how we rank</h1>
    <p class="intro">{esc(site['brand'])} ranks tools and shop gear using published Amazon data: price,
    star rating, number of reviews, and the specs and features on each listing. Every category page
    lists 10 picks and 1 tool to avoid, scored on one scale, with the numbers behind every score shown
    on the page.</p>
  </section>
  <section class="about-body">
    <h2>Where the numbers come from</h2>
    <p>Every price, rating, review count and spec comes from the product's live Amazon listing. If a
    listing doesn't publish a spec, the page shows a dash instead of a guess. Each page shows the date its
    data was captured, and prices move daily, so check the current price on Amazon before you buy.</p>
    <p>We re-check every listing on a rotation. Listings that go unavailable, lose their featured offer,
    or drop out of Amazon's best-sellers for that tool get replaced, and each page's
    <b>What changed</b> section records what moved and when. We also keep every price we capture, which is
    where the "lowest in our checks" line under each price comes from.</p>

    <h2>How the score works</h2>
    <p>Each product gets one score from 0 to 100, built from three parts:</p>
    <ul>
      <li><b>Star rating.</b> The Amazon average, out of 5.</li>
      <li><b>Number of reviews.</b> More reviews mean more confidence that the rating is real. This part
      is on a log scale, so each tenfold jump in reviews adds the same amount, and it tops out at
      {listing_age.FULL_CREDIT} reviews (lower on a few niche categories). Past that, more reviews add
      nothing, so between well-proven tools the rating and features decide. Newer tools get
      credit for having had less time to collect reviews: if a listing has been on Amazon for under two
      years and has at least 30 reviews, its count is scaled up by 24 divided by its age in months (a
      one-year-old listing's reviews count double), never more than double. Older listings keep their
      count as is. We use Amazon's &ldquo;Date First Available&rdquo; when the listing shows it; most
      don't, so we estimate the date from the product's Amazon ID, which Amazon assigns in roughly date
      order (checked against {len(listing_age.load_dates()):,} listings with a known date, the estimate is
      usually within two months).</li>
      <li><b>Features.</b> The features that matter for that kind of tool, each with its own weight. A
      product only gets credit for a feature its listing states.</li>
    </ul>
    <p>Open <b>Why this score</b> on any product to see its three sub-scores and the features it has and
    lacks. The weights for every category are below.</p>

    <h2>The badges</h2>
    <p>Best Overall and Best Budget come from the scores. Nobody picks them by hand, and they move
    when the numbers move.</p>
    <ul>
      <li><b>Best Overall</b> is the highest score among picks with at least 4.0 stars and 30 reviews.
      If a ready-to-use kit (battery and charger included) scores within 5 points of that pick, the
      kit gets the badge, because most buyers need the battery too.</li>
      <li><b>Best Budget</b> is the highest score at or under the category's price cap that also costs
      less than Best Overall. A page has no Best Budget when nothing fits.</li>
      <li><b>Money No Object</b> is the one badge we choose ourselves: the tool to buy if price doesn't
      matter. It only appears when it costs more than Best Overall.</li>
    </ul>
    <p>The <a href="best-of-2026.html">Best of 2026</a> ribbons are separate and permanent. They were locked on
    December 31, 2026, and a winner keeps its ribbon whatever its score does later. Each ribbon names the award
    and the category it was won in.</p>

    <h2>Tools to avoid</h2>
    <p>Every page names one listing to skip, and the reason is always something on the listing itself: a
    spec that contradicts another spec, a tool that's wrong for the job, a third-party body sold under
    another brand's battery name, or a claim the listing can't back up. We never mark a product as one to
    avoid just because it's new or has few reviews.</p>

    <h2>What we don't do</h2>
    <ul>
      <li>We don't test tools hands-on yet. The rankings are built from published data, and the pages say so.</li>
      <li>No brand pays to be listed, ranked or badged.</li>
      <li>We don't write deal prices we can't see. Sale periods are named, and prices captured during one
      are flagged on the page.</li>
    </ul>

    <h2>How the site makes money</h2>
    <p>Links to {oxford(retailer_names(site))} are affiliate links. If you buy through one,
    {esc(site['brand'])} may earn a commission at no extra cost to you. Retailers pay a percentage of
    the sale, so a pricier tool earns more, but the score never looks at price or commission. Rankings
    come only from the rating, review count and features described above. Full details are on our
    <a href="disclosure.html">affiliate disclosure</a> page.</p>{storefront_para}

    <h2>Corrections and contact</h2>
    <p>Spotted a wrong spec, a dead link or a price that's way off? Email
    <a href="mailto:{esc(email)}">{esc(email)}</a> and we'll check the listing and fix the page.</p>

    <h2>Weights by category</h2>
    <div class="tablewrap"><table><tr><th>Category</th><th>Rating</th><th>Reviews</th><th>Features</th>
    <th>Features scored (most weight first)</th><th>Review ceiling</th><th>Budget cap</th></tr>{"".join(rows)}</table></div>
  </section>"""
    canonical = f"{base}/about.html" if base else ""
    sd = jsonld({"@context": "https://schema.org", "@type": "AboutPage", "name": f"About {site['brand']}",
                 "url": canonical or None,
                 "publisher": {"@type": "Organization", "name": site["brand"], "url": f"{base}/",
                               "email": email or None}})
    (OUT / "about.html").write_text(
        page(site, f"About {site['brand']} and how we rank", body,
             description=f"How {site['brand']} ranks tools: where the data comes from, how the 0-100 score "
                         f"is built, how picks to avoid are chosen, and how to report a correction.",
             canonical=canonical, structured_data=sd, updated=newest), encoding="utf-8")
    return newest


# Bump a page's date when its wording changes (it's the sitemap lastmod). Privacy and terms: policy_text.py.
POLICY_UPDATED = {"disclosure": "2026-10-19", "privacy": policy_text.PRIVACY_UPDATED,
                  "terms": policy_text.TERMS_UPDATED}


def _policy_date(slug):
    d = datetime.date.fromisoformat(POLICY_UPDATED[slug])
    return f"{d:%B} {d.day}, {d.year}"


def _policy_page(site, slug, title, description, body):
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    canonical = f"{base}/{slug}.html" if base else ""
    body = f"""
  {render_quicknav(nav_groups_from_site(site), compact=True, back_home=True)}
  <section class="lead about"><h1>{esc(title)}</h1></section>
  <section class="about-body">{body}
  </section>"""
    sd = jsonld({"@context": "https://schema.org", "@type": "WebPage", "name": title,
                 "url": canonical or None, "dateModified": POLICY_UPDATED[slug],
                 "publisher": {"@type": "Organization", "name": site["brand"], "url": f"{base}/"}})
    (OUT / f"{slug}.html").write_text(
        page(site, f"{title} | {site['brand']}", body, description=description, canonical=canonical,
             structured_data=sd, updated=POLICY_UPDATED[slug]), encoding="utf-8")


def build_disclosure(site):
    brand, email = esc(site["brand"]), esc(site.get("contact_email", ""))
    others = live_retailers(site)
    other_para = ""
    if others:
        items = "".join(f"<li><b>{esc(r['name'])}</b>, through the {esc(r.get('network', ''))} "
                        f"affiliate network.</li>" for _, r in others)
        other_para = f"""
    <p>Some products also link to other retailers. Those links are affiliate links too:</p>
    <ul>{items}</ul>"""
    _policy_page(site, "disclosure", "Affiliate disclosure",
                 f"How {site['brand']} makes money: which retailer links are affiliate links and how "
                 f"commissions do and don't affect the rankings.", f"""
    <p>{brand} is reader-supported. Most links to products on this site are affiliate links. If you
    click one and buy something, the retailer pays {brand} a small commission. The price you pay is
    the same either way.</p>

    <h2>Amazon</h2>
    <p>As an Amazon Associate, {brand} earns from qualifying purchases. Every "Check price" and "View on
    Amazon" button is an Amazon affiliate link, and so are the lists on our Amazon storefront.</p>
    {other_para}

    <h2>What commissions don't change</h2>
    <p>Rankings come from each product's star rating, number of reviews and listed features. The score
    never looks at price, commission rate or which retailer sells the product. No brand or retailer pays
    to be listed, ranked, badged or left off the "avoid" list. The full method is on the
    <a href="about.html">About &amp; how we rank</a> page.</p>

    <h2>How the links are marked</h2>
    <p>Affiliate links carry <code>rel="sponsored"</code>, the label search engines use for paid links,
    and open in a new tab.</p>

    <h2>Questions</h2>
    <p>Email <a href="mailto:{email}">{email}</a>.</p>
    <p class="muted">Last updated {_policy_date("disclosure")}.</p>""")


def build_privacy(site):
    if TRACKING.get("ga4_measurement_id"):  # cookies: policy_text's "no cookies" section would be wrong
        raise SystemExit("Google Analytics sets cookies: rewrite policy_text.privacy() and add consent for UK/EU "
                         "visitors before turning on ga4_measurement_id")
    _policy_page(site, "privacy", "Privacy policy",
                 f"What {site['brand']} collects, how the request form uses your email address, and how to have "
                 f"it deleted.",
                 policy_text.privacy(site["brand"], site["contact_email"], "which battery platform you own",
                                     'See our <a href="disclosure.html">affiliate disclosure</a>.')
                 + f"""
    <p class="muted">Last updated {_policy_date("privacy")}.</p>""")


def build_terms(site):
    _policy_page(site, "terms", "Terms of use",
                 f"The terms for using {site['brand']}: rankings, Amazon prices, affiliate links and liability.",
                 policy_text.terms(site["brand"], site["contact_email"], "about.html",
                                   "Tools can injure you. Read the manual, wear the safety gear it calls for, and "
                                   "follow the manufacturer's instructions.")
                 + f"""
    <p class="muted">Last updated {_policy_date("terms")}.</p>""")


def build_builds(site, today):
    """Build-list pages for the ToolboxTop10 YouTube Shorts (data/builds/<slug>.json, written by the tool-shorts
    pipeline, outputs/tool-shorts/pipeline/video_docs.py). Each video's end card says toolboxtop10.com/build/<slug>,
    so the page lives at build-<slug>.html (root, where every relative link works) and build/<slug>.html redirects
    to it. build.html lists them all and build/index.html sends /build/ there. Returns [(slug, lastmod)]."""
    src = sorted((DATA / "builds").glob("*.json"))
    if not src:
        return []
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    (OUT / "build").mkdir(exist_ok=True)
    link = 'style="color:var(--brand-ink);text-decoration:underline;text-underline-offset:2px"'

    def redirect(target, title):
        return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>{esc(title)}</title>\n'
                f'<link rel="canonical" href="{esc(f"{base}/{target}" if base else "../" + target)}">\n'
                f'<meta name="robots" content="noindex, follow">\n'
                f'<meta http-equiv="refresh" content="0; url=../{target}">\n'
                f'<script>location.replace("../{target}" + location.search + location.hash);</script>\n'
                f'</head><body><p><a href="../{target}">{esc(title)}</a></p></body></html>\n')

    # Growth freeze (Adam, 2026-12-27): while data/builds-indexed.json exists, only the build pages it lists
    # stay indexable and in the sitemap. A build page added later is still built and linked from its video,
    # but carries noindex and stays out of the sitemap. Delete the file to end the freeze.
    _keep = DATA / "builds-indexed.json"
    indexed = set(json.loads(_keep.read_text(encoding="utf-8"))["slugs"]) if _keep.exists() else None
    out, cards, dates = [], [], []
    for f in src:
        b = json.loads(f.read_text(encoding="utf-8"))
        slug, name = b["slug"], f"build-{b['slug']}"
        hidden = indexed is not None and slug not in indexed
        dates.append(b["checked"])
        # one row per tool: name and job on the left, price and buy button on the right (phone-first: people
        # arrive here from a Short)
        rows = "".join(
            f'<li style="display:flex;align-items:center;gap:12px;padding:12px 14px;margin:0 0 8px;'
            f'background:var(--card);border:1px solid var(--line);border-radius:10px">'
            f'<div style="flex:1;min-width:0"><b>{i}.</b> <a href="{esc(t["review"])}.html" {link}>{esc(t["label"])}</a>'
            f'<div class="muted tiny">{esc(t["model"])}. Job in the video: {esc(t["role"])}.</div></div>'
            f'<b style="white-space:nowrap">{money(t["price"])}</b>'
            f'<a class="btn" href="{esc(amazon_url(t["asin"], site["affiliate_tag"], site["amazon_domain"]))}" '
            f'target="_blank" rel="sponsored nofollow noopener">Amazon</a></li>'
            for i, t in enumerate(b["tools"], 1))
        video = (f'<p><a href="{esc(b["video"])}" target="_blank" rel="noopener" {link}>Watch the video on YouTube</a></p>'
                 if b.get("video") else "")
        body = f"""
  <section class="lead">
    <h1>{esc(b['title'])}: the tools</h1>
    <p class="intro">{esc(b['hook'])} Every tool in the video, in the order it shows up. {esc(b['extra'])}</p>
    {video}
  </section>
  <section>
    <ul style="list-style:none;padding:0;margin:0">{rows}</ul>
    <p>Total: <b>{money(b['total'])}</b> at Amazon prices checked {esc(_short_date(b['checked']))}. Each tool name links to
    our ranking of its category, where you can compare it against nine others.</p>
  </section>
  <section>
    <h2>Good to know</h2>
    {"".join(f"<p>{esc(n)}</p>" for n in b['notes'])}
    <p><a href="build.html" {link}>More builds from our videos</a></p>
  </section>"""
        (OUT / f"{name}.html").write_text(
            page(site, f"{b['title']}: the tools and prices", body,
                 description=f"{b['hook']} Every tool from the video with its price.",
                 canonical=f"{base}/{name}.html" if base else None, updated=_short_date(b["checked"]),
                 noindex=hidden),
            encoding="utf-8")
        (OUT / "build" / f"{slug}.html").write_text(redirect(f"{name}.html", f"{b['title']} tools"), encoding="utf-8")
        if not hidden:
            out.append((name, b["checked"]))
        cards.append(f'<li><a href="{name}.html" {link}><b>{esc(b["title"])}</b></a> ({money(b["total"])}): '
                     f'{esc(b["hook"])}</li>')
    hub = f"""
  <section class="lead">
    <h1>Builds from our videos</h1>
    <p class="intro">Each of our YouTube Shorts builds something ridiculous with real tools from our rankings.
    These pages list every tool, what it does in the video and what it costs.</p>
  </section>
  <section><ul>{"".join(cards)}</ul></section>"""
    newest = max(dates)
    (OUT / "build.html").write_text(
        page(site, "Builds from our videos", hub,
             description="Every tool and price from the ToolboxTop10 YouTube Shorts.",
             canonical=f"{base}/build.html" if base else None, updated=_short_date(newest)), encoding="utf-8")
    (OUT / "build" / "index.html").write_text(redirect("build.html", "Builds from our videos"), encoding="utf-8")
    return out + [("build", newest)]


def build_redirects(site):
    """Stub pages for old URLs listed in data/redirects.json (see its _readme)."""
    path = DATA / "redirects.json"
    if not path.exists():
        return
    base = f"https://{site['custom_domain']}" if site.get("custom_domain") else ""
    for old, new in json.loads(path.read_text(encoding="utf-8")).get("redirects", {}).items():
        target = f"{base}/{new}" if base else new
        (OUT / old).write_text(f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Moved: {esc(new)}</title>
<link rel="canonical" href="{esc(target)}">
<meta http-equiv="refresh" content="0; url={esc(target)}">
</head>
<body>
<p>This page has moved to <a href="{esc(target)}">{esc(target)}</a>.</p>
</body>
</html>
""", encoding="utf-8")


def write_favicon_ico(png_path, out_path):
    """Root /favicon.ico for clients that ask for it by name (crawlers, feed readers, bookmarks):
    the square PNG icon wrapped in an ICO container, which every current browser reads."""
    png = png_path.read_bytes()
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        return
    w, h = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    ico = (struct.pack("<HHH", 0, 1, 1)
           + struct.pack("<BBBBHHII", w % 256, h % 256, 0, 0, 1, 32, len(png), 22) + png)
    if not out_path.exists() or out_path.read_bytes() != ico:
        out_path.write_bytes(ico)


def main():
    site = load("site.json")
    OUT.mkdir(exist_ok=True)
    ASSETS.mkdir(exist_ok=True)
    (ASSETS / "styles.css").write_text(CSS_TEXT, encoding="utf-8")
    # GitHub Pages: custom-domain file + disable Jekyll processing
    if site.get("custom_domain"):
        (OUT / "CNAME").write_text(site["custom_domain"], encoding="utf-8")
    (OUT / ".nojekyll").write_text("", encoding="utf-8")
    write_favicon_ico(ASSETS / "favicon.png", OUT / "favicon.ico")
    record_prices(site)
    # Top up the known Amazon listing dates (they calibrate the review-age weighting) from every scrape.
    added = listing_age.update_dates(sorted((ROOT / "scrape-results").glob("*.json")))
    if added:
        print(f"Listing dates: {added} new or earlier from scrapes")
    cats = [build_category(site, f"{c['slug']}.json") for c in site["categories"]]
    if CSV_ROWS:
        print(f"CSV downloads: {len(cats)} page files + {ALL_CSV} ({write_all_csv()} rows)")
    classic_home = build_home(site, cats)
    seasonal = build_seasonal(site, cats) + build_brands(site, cats)
    best = build_best_of(site, [c for c, _, _ in cats], datetime.date.today().isoformat())
    if best:  # public from best_of.REVEAL_DATE: sitemap + agent index, same as the seasonal pages
        seasonal.append(best)
    about_date = build_about(site, cats)
    build_disclosure(site)
    build_privacy(site)
    build_terms(site)
    tracker = build_price_tracker(site, cats)
    builds = build_builds(site, datetime.date.today().isoformat())
    # sitemap.xml + robots.txt (SEO / Search Console)
    if site.get("custom_domain"):
        base = f"https://{site['custom_domain']}"
        # Per-page lastmod = the date that page's data was captured/audited, so Google
        # can trust it (a site-wide "today" on every URL teaches it to ignore lastmod).
        # Home changes whenever any category does, so it takes the newest date.
        cat_dates = [(cat["slug"], cat.get("data_captured") or site["updated"]) for cat, _, _ in cats]
        urls = ([(f"{base}/", "1.0", max(d for _, d in cat_dates))]
                + [(f"{base}/{slug}.html", "0.8", d) for slug, d in cat_dates]
                + [(f"{base}/{compare_filename(slug)}", "0.6", d) for slug, d in cat_dates
                   if compare_built(slug) and not COMPARE_NOINDEX]
                + [(f"{base}/{slug}.html", "0.7", d) for slug, d in seasonal]
                + [(f"{base}/{slug}.html", "0.7" if slug == "price-tracker" else "0.6", d) for slug, d in tracker]
                + [(f"{base}/{slug}.html", "0.5", d) for slug, d in builds]
                + [(f"{base}/about.html", "0.5", about_date)]
                + [(f"{base}/{slug}.html", "0.3", POLICY_UPDATED[slug]) for slug in ("disclosure", "privacy", "terms")])
        entries = "\n".join(
            f"  <url><loc>{u}</loc><lastmod>{lastmod}</lastmod>"
            f"<changefreq>weekly</changefreq><priority>{pr}</priority></url>" for u, pr, lastmod in urls)
        (OUT / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{entries}\n</urlset>\n", encoding="utf-8")
        write_robots(base)
        # Agent-readable index of the same public pages the sitemap lists.
        brand_slugs = {b["slug"] for b in BRANDS}
        other = ([{"title": f"{b['brand']} tools", "url": f"{base}/{b['slug']}.html"}
                  for b in BRANDS if not b.get("noindex")]
                 + [{"title": slug.replace("-", " ").capitalize(), "url": f"{base}/{slug}.html"}
                    for slug, _d in seasonal if slug not in brand_slugs]
                 + [{"title": "Builds from our YouTube Shorts" if slug == "build" else f"Video build: {slug[6:].replace('-', ' ')}",
                     "url": f"{base}/{slug}.html"} for slug, _d in builds]
                 + [{"title": "Price tracker: tracked Amazon prices, biggest drops and rises, dataset download",
                     "url": f"{base}/price-tracker.html"}]
                 + [{"title": f"Price report {slug[-7:]}", "url": f"{base}/{slug}.html"} for slug, _d in tracker if slug != "price-tracker"]
                 + [{"title": "Price history dataset (CSV)", "url": f"{base}/price-history.csv"},
                    {"title": "Every category's products, prices, ratings and scores (CSV)", "url": f"{base}/{ALL_CSV}"}])
        write_agent_index(site, [cat["_agent"] for cat, _, _ in cats if cat.get("_agent")], other)
        st = agent_extras.build(OUT, site["brand"], base, site["affiliate_tag"], LINK_NOTE, site["description"],
                                site.get("mcp_endpoint"))
        print(f"Agent files: products.json ({st['products']} products), {st['markdown']} .md twins, llms-full.txt, "
              f"changes.json + feed.xml ({st['changes']} notes), openapi.json; {st['amazon_links']} Amazon links, all tagged")
    build_redirects(site)
    # IndexNow ownership key (Bing/Yandex/Seznam/Naver); pinged by .github/workflows/indexnow.yml
    if TRACKING.get("indexnow_key"):
        (OUT / f"{TRACKING['indexnow_key']}.txt").write_text(TRACKING["indexnow_key"], encoding="utf-8")
    # The React home last: it reads the twins, price history and classic home written above.
    react_home.build(site, sys.modules[__name__], classic_home)
    print(f"Built {len(cats)} category page(s) + home into {OUT}")
    warn_long_names()
    for cat, overall, budget in cats:
        print(f"  {cat['slug']}: Best Overall = {overall['brand']} {overall['model']} "
              f"(score {overall['score']}); Best Budget = "
              + (f"{budget['brand']} {budget['model']} (score {budget['score']})" if budget else "none"))


CSS = r"""
:root{
  --bg:#000000; --card:#14181f; --card-2:#1b2029; --ink:#eaeef4; --muted:#9aa6b7; --line:#282f3a;
  --brand:#ff9526; --brand-ink:#ffb35a; --overall:#37c07d; --budget:#5b9bff; --premium:#a78bfa;
  --star:#f5a623; --shadow:0 1px 2px rgba(0,0,0,.5),0 12px 34px rgba(0,0,0,.55);
  --radius:14px; --max:1060px;
}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);
  font:16px/1.6 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;-webkit-font-smoothing:antialiased}
a{color:inherit;text-decoration:none}
main{max-width:var(--max);margin:0 auto;padding:0 20px 40px}
h1{font-size:2.1rem;line-height:1.15;margin:.2em 0}
h2{font-size:1.5rem;margin:2.2rem 0 1rem}
.muted{color:var(--muted)} .tiny{font-size:.8rem} .c{text-align:center}
/* header */
header.site{max-width:var(--max);margin:0 auto;padding:16px 20px;display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.logo{display:inline-flex;align-items:center;line-height:0}
.logo img{height:56px;width:auto;max-width:72vw;display:block}
.slogan{color:var(--muted);font-size:.95rem}
.data-dl{font-size:.8rem;color:var(--muted);margin:0 0 14px}
.data-dl .csv-dl{color:var(--brand-ink);text-decoration:underline;text-underline-offset:2px;white-space:nowrap}
.notice{max-width:var(--max);margin:0 auto 8px;padding:8px 20px;color:var(--brand-ink);font-size:.85rem}
/* lead */
.lead{padding:14px 0 8px}
.lead .sub{font-size:1.15rem;color:var(--muted);margin:.3em 0}
.lead .intro{max-width:70ch}
.home h1{font-size:2.6rem}
/* stars */
.stars{--pct:100%;display:inline-block;width:88px;height:16px;vertical-align:-2px;
  background:linear-gradient(90deg,var(--star) var(--pct),#3a4150 var(--pct));
  -webkit-mask:repeat-x left/17.6px 16px;mask:repeat-x left/17.6px 16px;
  -webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='17.6' height='16' viewBox='0 0 20 20'%3E%3Cpath d='M10 1l2.6 5.3 5.9.9-4.3 4.1 1 5.8L10 14.9 4.8 17.6l1-5.8L1.5 7.7l5.9-.9z'/%3E%3C/svg%3E");
  mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='17.6' height='16' viewBox='0 0 20 20'%3E%3Cpath d='M10 1l2.6 5.3 5.9.9-4.3 4.1 1 5.8L10 14.9 4.8 17.6l1-5.8L1.5 7.7l5.9-.9z'/%3E%3C/svg%3E")}
/* hero cards */
.heroes{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:18px;margin-top:14px}
.hero-card{display:flex;gap:14px;background:var(--card);border-radius:var(--radius);
  box-shadow:var(--shadow);padding:18px;border-top:4px solid var(--overall);position:relative;transition:transform .1s}
.hero-card.budget{border-top-color:var(--budget)}
.hero-card.premium{border-top-color:var(--premium)}
.hero-card:hover{transform:translateY(-2px)}
.hero-card img{width:104px;height:104px;object-fit:contain;flex:none;background:#fff;border-radius:10px}
.hero-tag{position:absolute;top:-11px;left:16px;background:var(--overall);color:#06101f;
  font-size:.72rem;font-weight:700;letter-spacing:.03em;text-transform:uppercase;padding:3px 10px;border-radius:20px}
.hero-card.budget .hero-tag{background:var(--budget)}
.hero-card.premium .hero-tag{background:var(--premium)}
.hero-brand{font-size:.8rem;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.hero-name{font-weight:700;margin:2px 0 6px}
.hero-meta b{margin-left:4px}
.hero-price{font-size:1.5rem;font-weight:800;margin:8px 0}
/* buttons */
.btn{display:inline-block;background:var(--brand);color:#231400;font-weight:700;
  padding:9px 16px;border-radius:9px;font-size:.92rem}
.btn.ghost{background:transparent;color:var(--brand);padding:6px 0;font-weight:700}
/* comparison table */
.tablewrap{overflow-x:auto;border:1px solid var(--line);border-radius:var(--radius);background:var(--card)}
table{border-collapse:collapse;width:100%;min-width:760px;font-size:.9rem}
th,td{padding:10px 12px;text-align:left;border-bottom:1px solid var(--line);white-space:nowrap}
th{background:rgba(128,128,128,.06);font-size:.8rem;text-transform:uppercase;letter-spacing:.03em;color:var(--muted)}
tbody tr:last-child td{border-bottom:0}
table a{color:var(--budget);font-weight:600}
/* product cards */
.card{background:var(--card);border-radius:var(--radius);box-shadow:var(--shadow);
  padding:22px;margin:18px 0;position:relative;overflow:hidden}
.rank{position:absolute;top:0;left:0;background:var(--ink);color:var(--bg);
  font-weight:800;font-size:.95rem;padding:4px 12px;border-bottom-right-radius:12px}
.card-head{display:grid;grid-template-columns:132px 1fr auto;gap:18px;align-items:start}
.card-img img{width:132px;height:132px;object-fit:contain;background:#fff;border-radius:10px}
.card-title .brand{font-size:.78rem;color:var(--muted);text-transform:uppercase;letter-spacing:.04em;margin-top:6px}
.card-title h3{margin:.1em 0 .4em;font-size:1.15rem}
.rate b{margin:0 4px 0 6px}
.badge{display:inline-block;background:var(--overall);color:#06101f;font-size:.7rem;font-weight:700;
  text-transform:uppercase;letter-spacing:.03em;padding:2px 9px;border-radius:20px}
.badge.budget{background:var(--budget)} .badge.premium{background:var(--premium)}
.card:has(.badge) .rank{background:var(--overall)}
.card:has(.badge.budget) .rank{background:var(--budget)}
.card:has(.badge.premium) .rank{background:var(--premium)}
.scorebar{position:relative;height:8px;background:var(--line);border-radius:6px;margin:12px 0 0;max-width:280px}
.scorebar span{position:absolute;left:0;top:0;bottom:0;background:var(--brand);border-radius:6px}
.scorebar em{position:absolute;right:-2px;top:12px;font-size:.75rem;color:var(--muted);font-style:normal}
.breakdown{margin-top:30px;font-size:.85rem;max-width:520px}
.breakdown summary{cursor:pointer;color:var(--brand-ink);font-weight:700}
.breakdown ul{list-style:none;padding:0;margin:10px 0 6px}
.breakdown li{display:grid;grid-template-columns:150px 1fr auto;gap:10px;align-items:center;margin:6px 0}
.bd-label i{display:block;color:var(--muted);font-style:normal;font-size:.72rem}
.bd-bar{position:relative;height:6px;background:var(--line);border-radius:4px;min-width:50px}
.bd-bar span{position:absolute;left:0;top:0;bottom:0;background:var(--brand);border-radius:4px}
.bd-num{white-space:nowrap;color:var(--muted)}
.bd-num b,.bd-total b{color:var(--ink)}
.bd-feat,.bd-total{margin:6px 0;color:var(--muted)}
.bd-total a{color:var(--brand-ink)}
.tfilter{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:0 0 10px}
.tfilter button{background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:999px;
  padding:4px 12px;font:inherit;font-size:.8rem;cursor:pointer}
.tfilter button.on{background:var(--brand);border-color:var(--brand);color:#231400;font-weight:700}
.sortbtn{all:unset;cursor:pointer;white-space:nowrap}
.sortbtn::after{content:" \2195";opacity:.35;font-size:.8em}
th[aria-sort=ascending] .sortbtn::after{content:" \25B2";opacity:1}
th[aria-sort=descending] .sortbtn::after{content:" \25BC";opacity:1}
.sortbtn:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
.sort-hint{margin:6px 0 0}
.changes ul{list-style:none;padding:0;margin:8px 0 0}
.changes li{padding:8px 0;border-top:1px solid var(--line)}
.changes time{display:inline-block;min-width:110px;color:var(--brand-ink);font-weight:700}
@media (max-width:720px){
  .breakdown li{grid-template-columns:1fr auto}
  .bd-bar{grid-column:1/-1;order:3}
}
.card-buy{text-align:right}
.price{font-size:1.6rem;font-weight:800}
.lowprice{font-size:.75rem;color:var(--muted);margin-top:2px}
.byline{font-size:.85rem;color:var(--muted);margin:4px 0 10px}
.byline a,.footlinks a,.fitlist a,.platforms a,.about-body a{color:var(--brand-ink)}
.fit{margin:10px 0 4px;font-size:.92rem}
.fit p{margin:4px 0}
.fit-yes{color:var(--overall)}
.fit-no{color:#ff7b72}
.fitlist ul{list-style:none;padding:0;margin:8px 0 0}
.fitlist li{padding:9px 0;border-top:1px solid var(--line);display:flex;flex-wrap:wrap;gap:6px 10px;align-items:baseline}
.fitlist .fit-for{color:var(--muted);flex-basis:100%}
.fitlist .badge{font-size:.65rem}
.platforms td,.platforms th{white-space:normal}
.about-body h2{margin-top:28px}
.about-body li{margin:6px 0}
.footlinks{margin:6px 0}
.lowprice.best{color:var(--overall);font-weight:700}
.card-buy .btn{margin:8px 0 6px}
.also-at{margin:0 0 6px}
.also-at a{color:var(--brand-ink);font-weight:700}
.verdict{margin:18px 0 14px;font-size:1.02rem}
.specs{display:grid;grid-template-columns:repeat(4,1fr);gap:10px 18px;margin:0 0 16px;
  padding:14px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.spec dt{font-size:.72rem;color:var(--muted);text-transform:uppercase;letter-spacing:.03em}
.spec dd{margin:2px 0 0;font-weight:600;font-size:.92rem}
.pc{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.pc h4{margin:0 0 6px} .pc ul{margin:0;padding-left:18px} .pc li{margin:3px 0}
.pros h4{color:var(--overall)} .cons h4{color:#ff7a6b}
/* guide + home */
details{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin:8px 0}
summary{font-weight:700;cursor:pointer}
details p{margin:.6em 0 0;color:var(--muted)}
.group-sub{color:var(--muted);margin:-6px 0 16px}
.cat-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:18px}
.cat-card{display:block;background:var(--card);border-radius:var(--radius);box-shadow:var(--shadow);padding:22px;transition:transform .1s}
.cat-card:hover{transform:translateY(-2px)}
.cat-card h3{margin:.2em 0}
.cat-picks{display:flex;flex-direction:column;gap:4px;margin:12px 0;font-size:.9rem;color:var(--muted)}
/* quick navigation */
.quicknav{margin-top:8px}
.quicknav-controls{display:flex;flex-wrap:wrap;gap:12px;align-items:center}
.quicknav select{appearance:none;-webkit-appearance:none;background-color:var(--card-2);color:var(--ink);
  border:1px solid var(--line);border-radius:9px;padding:10px 40px 10px 14px;font-family:inherit;font-size:.95rem;
  min-width:220px;cursor:pointer;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8' viewBox='0 0 12 8'%3E%3Cpath fill='none' stroke='%239aa6b7' stroke-width='1.6' d='M1 1.5l5 5 5-5'/%3E%3C/svg%3E");
  background-repeat:no-repeat;background-position:right 14px center}
.quicknav select:disabled{opacity:.5;cursor:not-allowed}
.quicknav select:focus-visible{outline:2px solid var(--brand);outline-offset:1px}
.quicknav .btn{border:0;cursor:pointer;font-family:inherit;font-size:.95rem}
.quicknav .btn:disabled{opacity:.5;cursor:not-allowed}
.back-home{display:inline-flex;align-items:center;gap:6px;background-color:var(--card-2);color:var(--ink);
  border:1px solid var(--line);border-radius:9px;padding:10px 16px;font-size:.95rem;font-weight:600;white-space:nowrap}
.back-home:hover{border-color:var(--brand);color:var(--brand-ink)}
.back-home:focus-visible{outline:2px solid var(--brand);outline-offset:1px}
/* compact top-of-page toolbar (category pages) */
.quicknav-bar{margin:6px 0 4px;padding-bottom:14px;border-bottom:1px solid var(--line)}
/* deals note */
.pick-group h2{border-top:1px solid var(--line);padding-top:1.2rem}
.pick-card .badge{margin-bottom:4px} .pick-card .verdict{margin:14px 0 6px}
.pick-more{color:var(--brand-ink)}
.seasonal-strip .strip-links{display:flex;flex-wrap:wrap;gap:10px;margin-top:12px}
.bf-table a:not(.btn){color:var(--brand-ink)}
.tags{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}
.tag{display:inline-block;border:1px solid var(--line);background:var(--card-2);color:var(--ink);font-size:.72rem;font-weight:700;padding:2px 9px;border-radius:20px}
.brand-vs{margin:0 0 6px;color:var(--muted)} .brand-vs b{color:var(--ink)} .brand-vs a,.brand-also a{color:var(--brand-ink)}
.brand-missing{columns:2} .brand-missing a{color:var(--brand-ink)}
.ghost-btn{background:var(--card-2);color:var(--ink);border:1px solid var(--line)} .ghost-btn:hover{border-color:var(--brand)}
/* brand pages: buy buttons and the home "Shop by brand" buttons take the brand's own colors */
.brand-theme .brand-card .btn,.brand-btn[style]{background:var(--brand-btn);color:var(--brand-btn-ink);border-color:var(--brand-btn)}
.brand-theme .brand-card .btn:hover,.brand-btn[style]:hover{filter:brightness(1.1)}
.brand-theme .brand-card .btn:focus-visible,.brand-btn[style]:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
.vs-link{margin:14px 0 0;color:var(--muted)} .vs-link a{color:var(--brand-ink)}
.vs-verdict p{margin:.5em 0 0} .vs-verdict a{color:var(--brand-ink)}
.vs-table{min-width:0;table-layout:fixed} .vs-table th,.vs-table td{white-space:normal;overflow-wrap:anywhere;padding:10px 8px}
.vs-table th:first-child{text-align:left;color:var(--muted);font-weight:600;width:30%;font-size:.7rem;letter-spacing:0;overflow-wrap:normal;hyphens:auto}
.vs-table .stars{width:66px;height:12px;-webkit-mask-size:13.2px 12px;mask-size:13.2px 12px}
.vs-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:18px;margin-top:2rem}
.vs-side .badge{margin-bottom:8px;display:inline-block} .vs-side .btn{margin-top:14px}
.vs-related{padding-left:18px} .vs-related li{margin:6px 0} .vs-related a,.howwerank a{color:var(--brand-ink)}
.deals{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--brand);
  border-radius:var(--radius);padding:16px 20px;margin:22px 0}
.deals h2{margin:0 0 .4rem;font-size:1.15rem}
.deals p{margin:0;color:var(--muted);max-width:80ch}
.deals b{color:var(--ink)}
/* collapsible home groups (heading only until hover/click) */
.shop-head{margin:2.4rem 0 0}
details.cats{--cats-top:1.1rem;--cats-side:16px;position:relative;margin:1.2rem 0 0;border-top:1px solid var(--line);padding-top:var(--cats-top)}
details.cats>summary{cursor:pointer;list-style:none;display:flex;align-items:center;gap:12px}
details.cats>summary::-webkit-details-marker{display:none}
details.cats>summary h2{margin:0}
details.cats>summary::after{content:"";margin-left:auto;flex:none;width:9px;height:9px;
  border-right:2px solid var(--muted);border-bottom:2px solid var(--muted);
  transform:rotate(45deg);transition:transform .15s}
details.cats[open]>summary::after{transform:rotate(-135deg)}
/* open groups swap the chevron for a Collapse button in the same spot */
details.cats[open]>summary{padding-right:120px}
details.cats[open]:has(.cats-collapse:not([hidden]))>summary::after{display:none}
.cats-collapse{display:none;position:absolute;top:var(--cats-top);right:var(--cats-side);margin-top:3px;
  background:var(--card-2);color:var(--ink);border:1px solid var(--line);border-radius:9px;
  padding:6px 12px;font:600 .85rem/1.2 inherit;font-family:inherit;cursor:pointer}
details.cats[open]>.cats-collapse:not([hidden]){display:inline-flex;align-items:center;gap:6px}
.cats-collapse::after{content:"";width:7px;height:7px;border-right:2px solid currentColor;border-bottom:2px solid currentColor;
  transform:rotate(-135deg);margin-top:4px}
.cats-collapse:hover{border-color:var(--brand);color:var(--brand-ink)}
.cats-collapse:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
details.cats>summary:hover h2{color:var(--brand-ink)}
details.cats>summary:hover::after{border-color:var(--brand-ink)}
details.cats>summary:focus-visible{outline:2px solid var(--brand);outline-offset:3px;border-radius:6px}
details.cats .group-sub{margin-top:14px}
@media (max-width:720px){
  .quicknav-controls{flex-direction:column;align-items:stretch}
  .quicknav select,.quicknav .btn,.back-home{width:100%;text-align:center;justify-content:center}
}
/* avoid — comparison row */
tr.avoid-row td{background:#2a1414;color:#ff9d94;font-weight:600;border-bottom:1px solid #4a2222}
tr.avoid-row a{color:#ff9d94;text-decoration:underline}
tr.avoid-row td b{color:#ff6b5c;letter-spacing:.04em}
/* avoid — section + card */
.avoid h2{color:#ff6b5c}
.avoid-lead{max-width:75ch;color:var(--muted)}
.avoid-card{position:relative;background:var(--card);border:2px solid #e0483c;
  border-radius:var(--radius);padding:22px;margin:14px 0;box-shadow:var(--shadow)}
.avoid-card::before{content:"";position:absolute;inset:0;border-radius:var(--radius);
  background:linear-gradient(180deg,rgba(224,72,60,.10),transparent 120px);pointer-events:none}
.avoid-flag{position:absolute;top:-13px;left:18px;background:#c0261e;color:#fff;font-weight:800;
  font-size:.78rem;letter-spacing:.05em;text-transform:uppercase;padding:4px 14px;border-radius:20px;
  box-shadow:0 2px 6px rgba(192,38,30,.4)}
.avoid-head{display:grid;grid-template-columns:110px 1fr;gap:16px;align-items:center}
.avoid-card .card-img img{width:110px;height:110px;object-fit:contain;background:#fff;border-radius:10px;filter:grayscale(.15)}
.avoid-card .verdict{color:#ff9d94}
.reasons h4{margin:0 0 6px;color:#ff6b5c}
.reasons ul{margin:0 0 16px;padding-left:20px} .reasons li{margin:6px 0}
/* footer */
footer{max-width:var(--max);margin:0 auto;padding:24px 20px 50px;border-top:1px solid var(--line)}
.disclosure{font-size:.85rem;color:var(--muted);max-width:80ch}
/* responsive */
@media (max-width:720px){
  .heroes{grid-template-columns:1fr}
  .card-head{grid-template-columns:96px 1fr}
  .card-img img{width:96px;height:96px}
  .card-buy{grid-column:1/-1;text-align:left;display:flex;align-items:center;gap:14px}
  .card-buy .btn{margin:0}
  .specs{grid-template-columns:repeat(2,1fr)}
  .pc{grid-template-columns:1fr}
  .hero-card img{width:88px;height:88px}
}
/* mobile layer: jump bar, swipe hint and back-to-top are phone-only; desktop is unchanged */
.jump,.swipe-hint,.to-top{display:none}
@media (max-width:720px){
  /* header */
  header.site{padding:10px 16px;gap:8px}
  .logo img{height:40px}
  .slogan{display:none}
  main{padding:0 16px 32px}
  h1{font-size:1.7rem}
  .home h1{font-size:1.9rem}
  h2{font-size:1.3rem;margin:1.8rem 0 .8rem}
  .lead{padding:8px 0 4px}
  .lead .sub{font-size:1rem}

  /* compact quick nav: selects side by side, Home + Go side by side */
  .quicknav-controls{display:grid;grid-template-columns:1fr 1fr;gap:8px}
  .quicknav select{min-width:0;width:100%;padding:9px 28px 9px 10px;font-size:.88rem;text-align:left;
    background-position:right 10px center}
  .quicknav .btn,.back-home{padding:9px 12px;font-size:.9rem}
  .quicknav #qn-category{order:1} .quicknav #qn-subcategory{order:2}
  .quicknav .back-home{order:3} .quicknav #qn-go{order:4}
  .quicknav:not(.quicknav-bar) #qn-go{grid-column:1/-1}
  .quicknav-bar{margin:0 0 4px;padding-bottom:10px}

  /* on-this-page jump bar, sticks to the top while scrolling */
  .jump{display:flex;gap:8px;overflow-x:auto;position:sticky;top:0;z-index:20;
    margin:10px -16px 0;padding:8px 16px;background:rgba(0,0,0,.92);backdrop-filter:blur(6px);
    border-bottom:1px solid var(--line);scrollbar-width:none}
  .jump::-webkit-scrollbar{display:none}
  .jump a{flex:none;background:var(--card-2);border:1px solid var(--line);border-radius:20px;
    padding:6px 13px;font-size:.85rem;font-weight:600;color:var(--ink)}
  .jump a.avoid-link{color:#ff9d94;border-color:#4a2222}
  section[id]{scroll-margin-top:60px}

  /* hero picks */
  .heroes{gap:16px}
  .hero-card{padding:14px}
  .hero-card img{width:76px;height:76px}
  .hero-price{font-size:1.3rem;margin:6px 0}

  /* comparison table: pin # and Tool, hint that it scrolls */
  .swipe-hint{display:block;margin:-4px 0 8px;font-size:.8rem;color:var(--muted)}
  #compare table{font-size:.85rem}
  #compare th,#compare td{padding:9px 10px}
  #compare tr>:nth-child(1),#compare tr>:nth-child(2){position:sticky;z-index:1;background:var(--card)}
  #compare tr>:nth-child(1){left:0;width:38px;min-width:38px;max-width:38px}
  #compare tr>:nth-child(2){left:37px;white-space:normal;min-width:120px;max-width:130px;
    box-shadow:6px 0 8px -6px rgba(0,0,0,.9)}
  #compare tr>th:nth-child(-n+2){background:#181c23}
  #compare tr.avoid-row>:nth-child(-n+2){background:#2a1414}

  /* product cards: price + sales note on one line, full-width buy button under */
  .card{padding:16px;margin:14px 0}
  .card-head{gap:12px}
  .card-title h3{font-size:1.05rem}
  .card-buy{display:grid;grid-template-columns:1fr auto;align-items:center;gap:8px 12px;margin-top:4px}
  .card-buy .price{grid-row:1;grid-column:1;font-size:1.45rem}
  .card-buy .tiny{grid-row:1;grid-column:2}
  .card-buy .btn{grid-row:2;grid-column:1/-1;text-align:center;padding:13px 16px;font-size:1rem;margin:0}
  .verdict{margin:14px 0 12px;font-size:.98rem}
  .avoid-card{padding:18px 16px}

  /* home: less nested padding */
  details.cats{padding:12px;--cats-top:12px;--cats-side:12px}
  .cat-grid{gap:12px}
  .cat-card{padding:16px}
  .cat-picks{margin:8px 0}

  /* holiday strip on home */
  .seasonal-strip .strip-links .btn{flex:1 1 100%;text-align:center}

  /* back to top */
  .to-top{display:flex;align-items:center;justify-content:center;position:fixed;right:16px;bottom:18px;z-index:30;
    width:44px;height:44px;border-radius:50%;background:var(--brand);color:#231400;font-weight:800;font-size:1.2rem;
    box-shadow:0 4px 14px rgba(0,0,0,.6);opacity:0;pointer-events:none;transition:opacity .2s}
  .to-top.show{opacity:1;pointer-events:auto}
}
/* holiday-themed strip buttons (see HOLIDAY_THEMES in build.py) */
.seasonal-strip a.hol{position:relative;font-weight:800;color:#fff;border:2px solid #fff;
  text-shadow:0 1px 2px rgba(0,0,0,.55);transition:transform .15s,filter .15s}
.seasonal-strip a.hol:hover{filter:brightness(1.15);transform:translateY(-1px)}
.seasonal-strip a.hol:focus-visible{outline:3px solid #fff;outline-offset:2px}
.seasonal-strip a.hol::before{margin-right:.45em;text-shadow:none}
.seasonal-strip a.hol.hol-patriotic{border-color:#fff;box-shadow:0 0 0 2px #b22234;padding-bottom:18px;
  background:repeating-linear-gradient(180deg,#b22234 0 3px,#fff 3px 6px) left bottom/100% 9px no-repeat,
    radial-gradient(circle,rgba(255,255,255,.3) 1px,transparent 1.6px) 0 0/12px 12px,#0a3161}
.seasonal-strip a.hol.hol-patriotic::before{content:"\2605\2605\2605";color:#fff;letter-spacing:1px}
.seasonal-strip a.hol.hol-christmas{border-color:#c8102e;padding-bottom:16px;
  background:repeating-linear-gradient(135deg,#c8102e 0 6px,#fff 6px 12px) left bottom/100% 7px no-repeat,#0b5d2a}
.seasonal-strip a.hol.hol-christmas::before{content:"\2744"}
.seasonal-strip a.hol.hol-new-year{color:#f5d76e;border-color:#d4af37;
  background:radial-gradient(circle,rgba(245,215,110,.75) 1px,transparent 1.6px) 0 0/14px 14px,
    linear-gradient(135deg,#0b0b1e,#2a1f5c)}
.seasonal-strip a.hol.hol-new-year::before{content:"\2726";color:#f5d76e}
.seasonal-strip a.hol.hol-black-friday{color:#ffd400;border-color:#ffd400;background:#000}
.seasonal-strip a.hol.hol-black-friday::before{content:"%";font-weight:900}
.seasonal-strip a.hol.hol-cyber-monday{color:#00e5ff;border-color:#ff00c8;
  box-shadow:0 0 10px rgba(0,229,255,.45);background:linear-gradient(135deg,#0f0c29,#302b63)}
.seasonal-strip a.hol.hol-cyber-monday::before{content:"\00BB"}
.seasonal-strip a.hol.hol-prime-day{border-color:#ffb400;background:linear-gradient(135deg,#0b3d91,#00a8e1)}
.seasonal-strip a.hol.hol-prime-day::before{content:"\2713";color:#ffb400}
.seasonal-strip a.hol.hol-thanksgiving{color:#ffe8c2;border-color:#e8a33d;background:linear-gradient(135deg,#7a3e12,#c2601d)}
.seasonal-strip a.hol.hol-thanksgiving::before{content:"\2766"}
.seasonal-strip a.hol.hol-halloween{color:#ff8c1a;border-color:#ff8c1a;padding-bottom:16px;
  background:repeating-linear-gradient(135deg,#ff8c1a 0 6px,#111 6px 12px) left bottom/100% 6px no-repeat,#1a1023}
.seasonal-strip a.hol.hol-halloween::before{content:"\263E"}
.seasonal-strip a.hol.hol-valentines{border-color:#ffccd5;background:linear-gradient(135deg,#c9184a,#ff4d6d)}
.seasonal-strip a.hol.hol-valentines::before{content:"\2665"}
.seasonal-strip a.hol.hol-st-patricks{border-color:#f5c542;background:#0b6e3a}
.seasonal-strip a.hol.hol-st-patricks::before{content:"\2618";color:#f5c542}
.seasonal-strip a.hol.hol-easter{color:#3b2a5a;text-shadow:none;border-color:#b39ddb;
  background:linear-gradient(135deg,#ffd6e8,#cde7ff,#e2f7d0)}
.seasonal-strip a.hol.hol-easter::before{content:"\273F"}
.seasonal-strip a.hol.hol-mothers-day{color:#4a1942;text-shadow:none;border-color:#ec407a;
  background:linear-gradient(135deg,#f8bbd0,#e1bee7)}
.seasonal-strip a.hol.hol-mothers-day::before{content:"\273F";color:#ec407a}
.seasonal-strip a.hol.hol-fathers-day{color:#f2d0a4;border-color:#c08a52;background:linear-gradient(135deg,#1b2a41,#324a5f)}
.seasonal-strip a.hol.hol-fathers-day::before{content:"\2605"}
.seasonal-strip a.hol.hol-back-to-school{color:#1d1d1d;text-shadow:none;border-color:#1d1d1d;background:#f2c200}
.seasonal-strip a.hol.hol-back-to-school::before{content:"\270E"}
.seasonal-strip a.hol.hol-festive{border-color:#f1c40f;background:linear-gradient(135deg,#7b1e3a,#c0392b)}
.seasonal-strip a.hol.hol-festive::before{content:"\2726";color:#f1c40f}
/* holiday logo theme (see hol_head in build.py) */
header.hol-head .logo{position:relative;overflow:hidden;background:var(--hol-bg);border:2px solid var(--hol-bd);
  box-shadow:0 0 0 2px var(--hol-ring);border-radius:12px;padding:6px 14px 13px}
header.hol-head .logo::after{content:"";position:absolute;left:0;right:0;bottom:0;height:7px;background:var(--hol-band)}
header.hol-head .logo span{color:var(--hol-ink)}
header.hol-head .banner{position:relative;border-radius:var(--radius);box-shadow:0 0 0 3px var(--hol-bd),0 0 0 6px var(--hol-ring)}
header.hol-head .banner img{border:0;display:block}
header.hol-head .banner::after{content:"";display:block;height:10px;background:var(--hol-band);border-radius:0 0 var(--radius) var(--radius)}
.hol-note{flex:1 1 100%;order:10;margin:4px 0 0;text-align:center;font-weight:700;font-size:1rem;
  color:var(--hol-note);line-height:1.4}
.hol-note::before,.hol-note::after{content:"\2605";margin:0 .5em;color:var(--hol-ring)}
.hol-note{text-align:left;padding-left:4px}
.home-head .hol-note{order:1;margin-top:16px;text-align:center}
.logo .logo-hol{display:none}
header.hol-head .logo .logo-std{display:none}
header.hol-head .logo .logo-hol{display:block}
.home-head .site-search{order:2}
"""

QUICK_ANSWER_CSS = """
/* quick answer block at the top of each ranking page */
.quick-answer{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--brand);border-radius:var(--radius);padding:14px 18px;margin:14px 0 18px}
.quick-answer h2{margin:0 0 6px;font-size:1.1rem}
.quick-answer p{margin:0 0 8px;max-width:75ch}
.quick-answer ul{margin:0;padding-left:18px} .quick-answer li{margin:4px 0;max-width:80ch}
.quick-answer a{color:var(--brand-ink)}
"""
A11Y_CSS = """
/* accessibility: links in running text are underlined, not marked by color alone */
main p a:not([class]),main li a:not([class]),.crumbs a,footer p a:not(.btn){text-decoration:underline;text-underline-offset:2px}
.skip{position:absolute;left:-9999px;top:8px;z-index:100;background:var(--brand);color:#14100a;padding:10px 14px;border-radius:10px;font-weight:700}
.skip:focus{left:8px}
a:focus-visible,button:focus-visible,select:focus-visible,summary:focus-visible,input:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
"""
CSS_TEXT = CSS + price_tracker.CSS + hol_logo_css() + request_form.css("var(--brand)") + QUICK_ANSWER_CSS + A11Y_CSS + best_of.CSS
CSS_VERSION = __import__("hashlib").md5(CSS_TEXT.encode("utf-8")).hexdigest()[:8]  # stylesheet cache-buster

if __name__ == "__main__":
    main()
