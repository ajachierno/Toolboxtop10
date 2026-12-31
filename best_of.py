"""Best of 2026: every category's Best Overall, Best Budget and Money No Object in one table.

Until the freeze the page shows the live awards. `python best_of.py freeze`, run by the master
routine on or after FREEZE_DATE after a git pull, writes data/best-of-2026.json once (build.py
never writes it, so a stale checkout can't lock a different set of picks). From then on the
picks, ratings and review counts come only from that file and never change. Prices keep moving: scripts/holiday_picks.py re-reads the
frozen ASINs too, and with_prices() lays the newer prices over the frozen rows at build time.
The page is noindex and unlinked until REVEAL_DATE.
"""
import datetime
import html
import json
import re
from pathlib import Path

SLUG = "best-of-2026"
FREEZE_DATE = "2026-12-31"
REVEAL_DATE = "2026-12-31"  # pulled forward a day (Adam, 2026-12-31)
DATA = Path(__file__).resolve().parent / "data"
FROZEN = DATA / "best-of-2026.json"
_HP = DATA / "holiday-prices.json"
HOLIDAY_PRICES = json.loads(_HP.read_text(encoding="utf-8")) if _HP.exists() else {}
AWARDS = ("Best Overall", "Best Budget", "Money No Object")


def rank(cat):
    """(ranked, overall, budget, premium) from build.py's own ranking (tests swap this out)."""
    import build
    return build.rank_products(cat)


def _cat_name(cat):
    return re.sub(r"^The \d+ Best ", "", cat["title"])


def live_rows(site, cats):
    """One row per award per category, in site order, from today's awards. A pick whose
    holiday-prices.json check is newer than the category's capture takes those numbers."""
    rows = []
    for cat in cats:
        _ranked, overall, budget, premium = rank(cat)
        captured = cat.get("data_captured") or site["updated"]
        for award, p in zip(AWARDS, (overall, budget, premium)):
            if not p:
                continue
            nums, date = p, max(p.get("price_checked") or "", captured)
            hp = HOLIDAY_PRICES.get(p["asin"])
            if hp and hp["checked"] > date:
                nums, date = hp, hp["checked"]
            rows.append({"slug": cat["slug"], "category": _cat_name(cat), "award": award, "asin": p["asin"],
                         "title": f"{p['brand']} {p['model']}", "brand": p["brand"], "rating": nums["rating"],
                         "reviews_count": nums["reviews_count"], "price": nums["price"], "price_date": date})
    return rows


def _frozen_file():
    return json.loads(FROZEN.read_text(encoding="utf-8")) if FROZEN.exists() else None


def load_frozen():
    """The frozen rows, or None before the freeze."""
    f = _frozen_file()
    return f["rows"] if f else None


def frozen_on():
    """The date the picks were locked (YYYY-MM-DD), or None before the freeze."""
    f = _frozen_file()
    return f["frozen_on"] if f else None


def ensure_frozen(site, cats, today):
    """Write the frozen file once, on the first call on or after FREEZE_DATE. True if written."""
    if today < FREEZE_DATE or FROZEN.exists():
        return False
    FROZEN.write_text(json.dumps({"frozen_on": today, "rows": live_rows(site, cats)}, indent=1) + "\n",
                      encoding="utf-8")
    return True


def with_prices(rows, holiday_prices):
    """Copies of rows with price and price_date from a newer holiday-prices check; nothing else changes."""
    out = []
    for r in rows:
        hp = holiday_prices.get(r["asin"])
        out.append({**r, "price": hp["price"], "price_date": hp["checked"]}
                   if hp and hp["checked"] > r["price_date"] else dict(r))
    return out


def rows_for_page(site, cats):
    frozen = load_frozen()
    return with_prices(frozen, HOLIDAY_PRICES) if frozen is not None else live_rows(site, cats)


def is_public(today):
    return today >= REVEAL_DATE


def frozen_asins():
    out = []
    for r in load_frozen() or []:
        if r["asin"] not in out:
            out.append(r["asin"])
    return out


# ---------------------------------------------------------------- permanent ribbons
# A Best of 2026 winner keeps its ribbon for good, on every page the product appears on. It is read
# from the frozen file only, so later scores, awards and swaps never add, move or remove one. The
# ribbon names the year, the award and the category, because the page's own (moving) award badge can
# sit on a different product later. One color and icon per award type.
_ICONS = {
    "overall": '<path d="M8 1l2.1 4.4 4.9.6-3.6 3.3.9 4.8L8 11.8l-4.3 2.3.9-4.8L1 6l4.9-.6z"/>',
    "budget": '<path d="M1 2v5.6L8.4 15 15 8.4 7.6 1H2a1 1 0 0 0-1 1zm3.5 3.7a1.2 1.2 0 1 1 0-2.4 1.2 1.2 0 0 1 0 2.4z"/>',
    "premium": '<path d="M4 2h8l3 4-7 8.5L1 6z"/>',
}
_BY_ASIN = {"key": None, "rows": {}}


def award_kind(label):
    """'overall', 'budget' or 'premium' for a frozen row's award label (Best Budget Kit is a budget award)."""
    low = label.lower()
    if "budget" in low:
        return "budget"
    if "premium" in low or "high-end" in low or "money no object" in low:
        return "premium"
    return "overall"


def row_id(r):
    """Anchor of a win on the Best of 2026 page; also the name of its badge image."""
    return f"{r['slug']}-" + re.sub(r"[^a-z0-9]+", "-", r["award"].lower()).strip("-")


def wins_for(asin):
    """The product's frozen 2026 wins, in site order."""
    if not FROZEN.exists():
        return []
    key = (str(FROZEN), FROZEN.stat().st_mtime_ns)
    if _BY_ASIN["key"] != key:
        by = {}
        for r in load_frozen():
            by.setdefault(r["asin"], []).append(r)
        _BY_ASIN.update(key=key, rows=by)
    return _BY_ASIN["rows"].get(asin, [])


def ribbon(r, link=True, category=True):
    """One ribbon. link=False inside a card that is itself a link; category=False where the row already names it."""
    kind = award_kind(r["award"])
    cat = html.escape(r["category"])
    award = html.escape(r["award"])
    inner = (f'<span class="bo26-y">Best of 2026</span><span class="bo26-a"><svg viewBox="0 0 16 16" aria-hidden="true">'
             f'{_ICONS[kind]}</svg>{award}</span>' + (f'<span class="bo26-c">{cat}</span>' if category else ''))
    if link:
        return (f'<a class="bo26 bo26-{kind}" href="{SLUG}.html#{row_id(r)}" '
                f'title="2026 award: {award}, {cat}. Locked {FREEZE_DATE}.">{inner}</a>')
    return f'<span class="bo26 bo26-{kind}">{inner}</span>'


def ribbons(asin, link=True, today=None):
    """Every permanent ribbon the product holds, or '' before the reveal date."""
    if not is_public(today or datetime.date.today().isoformat()):
        return ""
    out = "".join(ribbon(r, link) for r in wins_for(asin))
    return f'<div class="bo26-row">{out}</div>' if out else ""


def badge_cell(r, site_name, base):
    """The 'Get this badge' cell of the Best of 2026 table: image plus copy-and-paste HTML."""
    img = f"badges/{SLUG}/{row_id(r)}.png"
    alt = html.escape(f"{site_name} Best of 2026: {r['award']}, {r['category']}")
    code = (f'<a href="{base}/{SLUG}.html#{row_id(r)}"><img src="{base}/{img}" alt="{alt}" '
            f'width="300" height="150"></a>')
    return (f'<details class="bo26-get"><summary>Get this badge</summary><img src="{img}" alt="{alt}" loading="lazy" '
            f'width="300" height="150"><textarea readonly rows="4" aria-label="Badge HTML">{html.escape(code)}</textarea></details>')


CSS = """
/* Best of 2026 ribbons (best_of.py): permanent, one color + icon per award type */
.bo26-row{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 8px}
.bo26{display:inline-flex;flex-wrap:wrap;align-items:stretch;max-width:100%;color:#06101f;font-size:.74rem;font-weight:800;line-height:1.25;
  text-decoration:none;padding-right:14px;clip-path:polygon(0 0,100% 0,calc(100% - 10px) 50%,100% 100%,0 100%)}
.bo26 span{padding:5px 8px;display:inline-flex;align-items:center}
.bo26-y{background:#06101f;color:#fff;letter-spacing:.02em}
.bo26-a{gap:5px;text-transform:uppercase;letter-spacing:.03em}
.bo26-a svg{width:13px;height:13px;fill:currentColor;flex:none}
.bo26-c{font-weight:600}
.bo26-overall{background:#37c07d} .bo26-budget{background:#5b9bff} .bo26-premium{background:#a78bfa}
.bo26-overall .bo26-y{box-shadow:inset 0 0 0 1px #37c07d} .bo26-budget .bo26-y{box-shadow:inset 0 0 0 1px #5b9bff}
.bo26-premium .bo26-y{box-shadow:inset 0 0 0 1px #a78bfa}
a.bo26:hover,a.bo26:focus-visible{filter:brightness(1.12)}
@media (max-width:720px){.bo26{font-size:.68rem} .bo26-row .bo26-y{flex-basis:100%} .bo26-row .bo26-c{padding-top:0}}
.bo26-get summary{cursor:pointer;white-space:nowrap}
.bo26-get img{display:block;margin:8px 0;max-width:300px;height:auto}
.bo26-get textarea{width:300px;max-width:100%;font:.75rem/1.4 monospace}
tr:target td{background:rgba(55,192,125,.16)}
"""


if __name__ == "__main__":
    import sys
    import build
    if sys.argv[1:] != ["freeze"]:
        sys.exit("usage: python best_of.py freeze")
    site = build.load("site.json")
    cats = [build.load(f"{c['slug']}.json") for c in site["categories"]]
    today = datetime.date.today().isoformat()
    if ensure_frozen(site, cats, today):
        print(f"best-of-2026: froze {len(load_frozen())} picks on {today} -> {FROZEN}")
    else:
        print(f"best-of-2026: nothing written ({'already frozen on ' + frozen_on() if FROZEN.exists() else 'too early, freeze date ' + FREEZE_DATE})")
