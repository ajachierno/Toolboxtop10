"""Data for the React home page (home/), written from this build's own output. react_home.py runs it.

Reads the JSON twins build.py just wrote in docs/, data/site.json, data/<slug>.json, brands.json,
seasonal.json and docs/price-history.json, and borrows build.py's own helpers for battery platforms,
"in the box", holiday windows and header themes so the home page follows the same rules as the site.
Group subtitles and the major-brands list are read off docs/index-classic.html (the classic home).
Exits non-zero if the platform test fails, so react_home.py keeps the last good page.

Usage: python home_snapshot.py <repo> <home/src/data dir>
"""
import json
import os
import re
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

REPO = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()
DOCS = REPO / "docs"
sys.path.insert(0, str(REPO))
os.chdir(REPO)  # build.py reads data/ relative to the working directory
import build as b  # noqa: E402  (module level only loads config; main() is behind __main__)


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


site = load(REPO / "data" / "site.json")
brands = load(REPO / "data" / "brands.json")

GROUPS = {  # live home order and headings
    "storage": "Tool storage", "wireless": "Wireless tools", "wired": "Wired tools", "air": "Air tools",
    "hand": "Hand tools", "measure": "Measuring & layout", "garage": "Garage & auto shop", "yard": "Yard & outdoor",
}

AMZ_IMG = re.compile(r"^https://m\.media-amazon\.com/images/I/([^./]+)\._[^/]*\.jpg$")


def img_id(u):
    m = AMZ_IMG.match(u or "")
    return m.group(1) if m else (u or "")


def listing_text(p):
    return " ".join([p["name"], p["model"]] + [str(v) for v in p.get("specs", {}).values() if v]).upper()


# Listings that can't run on a brand's swappable battery platform, whatever build.py's brand map says:
# corded tools (amp ratings), built-in 4V/USB packs, Milwaukee M4.
CORDED = re.compile(r"\bCORDED\b|\b\d+(\.\d+)?\s*-?\s*AMPS?\b(?!\s*-?\s*HOURS?)")
SMALL = re.compile(r"\b(3\.6|4|7\.2|8)\s*V\b|\bUSB\b|\bM4\b")
PACK_V = re.compile(r"\b(12|18|20)\s*V\b|\bM12\b|\bM18\b|\bV20\b")
DUAL = re.compile(r"2\s*X\s*(18|20)\s*V|\bX2\b|POWER\s*SHARE")


def not_platform(text):
    """Corded (unless also cordless, like hybrid vacs), or a small built-in pack with no 12/18/20V platform named."""
    return bool((CORDED.search(text) and "CORDLESS" not in text) or (SMALL.search(text) and not PACK_V.search(text)))


def platform_of(p):
    """build.py's battery_platform(), minus listings that aren't on a swappable pack, with 40V+ mapped honestly."""
    text, brand = listing_text(p), p["brand"].upper()
    if not_platform(text):
        return None
    if re.search(r"\b(36|40|56|60|80|82)\s*V\b", text) and "XGT" not in text and not DUAL.search(text):
        if brand == "BLACK+DECKER" and "40V" in text:
            return "BLACK+DECKER 40V MAX"
        if brand == "DEWALT" and ("60V" in text or "FLEXVOLT" in text):
            return "DEWALT 60V MAX FLEXVOLT"
        return None
    return b.battery_platform(p)


def kit_of(p):
    """True = battery and charger in the box, False = tool only, None = the listing doesn't say."""
    bat = str(p.get("specs", {}).get("battery", "")).lower()
    if re.search(r"not included|sold separately", bat):
        return False
    if "included" in bat:
        return True
    box = b.in_the_box(p)
    return True if box == "Battery included" else False if box == "Tool only" else None


def shows_platform_table(cat, data):
    """Mirror build.py render_platforms(): cordless- slugs only, honoring the category file's opt-out."""
    return cat["slug"].startswith("cordless-") and data.get("platform_table") is not False


pages, platforms, distinct = [], Counter(), set()
for cat in site["categories"]:
    tw = DOCS / f"{cat['slug']}.json"
    if not tw.exists():
        print("  skip (no twin):", cat["slug"])
        continue
    t = load(tw)
    dfile = REPO / "data" / f"{cat['slug']}.json"
    data = load(dfile) if dfile.exists() else {}
    checked = {x["asin"]: x.get("price_checked") for x in data.get("products", [])}
    ranked = sorted(t["products"], key=lambda p: p["rank"])
    is_cordless = shows_platform_table(cat, data)
    rows = []
    for p in ranked:
        plat = platform_of(p) if is_cordless else None
        kit = kit_of(p) if plat else None
        if plat:
            platforms[plat] += 1
        distinct.add(p["asin"])
        rows.append({
            "asin": p["asin"], "brand": p["brand"], "model": p["model"], "price": p["price"],
            "score": p["score"], "rating": p["rating"], "reviews": p["reviews_count"],
            "bought": p.get("bought_last_month"), "award": p.get("award"), "plat": plat,
            "kit": kit, "image": img_id(p.get("image")),
            "pdate": max(checked.get(p["asin"]) or "", t.get("data_captured") or ""),
        })
    # Routine price passes ("Prices re-checked...", "Prices, ratings and review counts re-checked...") aren't news.
    notes = [c for c in t.get("changelog", []) if not re.match(r"(prices\b|price pass)", c["note"], re.I)]
    pages.append({
        "slug": cat["slug"], "type": cat["title"], "blurb": cat.get("blurb", ""), "group": cat.get("power", ""),
        "title": t["title"], "captured": t.get("data_captured"), "audited": t.get("audited"),
        "weights": t["scoring"]["weights"], "cordless": is_cordless,
        "change": notes[0] if notes else None, "all": rows,
    })

# A category filed under a group the React home doesn't know would silently drop out of the
# picker and the All tools list. Stop the build instead.
_unknown = sorted({p["group"] for p in pages if p["group"] not in GROUPS})
if _unknown:
    sys.exit(f"categories use a home group the React home doesn't know: {_unknown} "
             "(set site.json 'power' to one of " + ", ".join(GROUPS) + ")")


# ---- price drops, day-weighted (psych review finding 1; the 16 CFR 233.1 former-price test).
# Checks are bunched (daily in some weeks, none in others), so counting checks over-weights busy weeks.
# Each check's price is carried forward day by day until the next check, never across a gap of more than
# GAP days. The "usual" price is the one that held on the most covered days in the 30 days before the
# current price started, and it must:
#   - cover at least 60% of those covered days (and at least 10 of them),
#   - be the price immediately before the drop,
# and the listing must have 14+ days of history. A price that already held on the two checks before the
# latest one isn't news and is skipped. "Lowest" is strict (no ties) and windowed to the first check.
GAP = 3
hist = load(DOCS / "price-history.json")["listings"]
where = {}
for pg in pages:
    for i, r in enumerate(pg["all"]):
        where.setdefault(r["asin"], (pg, i + 1, r))
latest = max(x["prices"][-1]["date"] for x in hist.values() if x["prices"])
start = (date.fromisoformat(latest) - timedelta(days=30)).isoformat()


def day_weights(ps, lo, hi):
    """Days each price held in [lo, hi), carrying each check forward up to GAP days."""
    w = Counter()
    d0, d1 = date.fromisoformat(lo), date.fromisoformat(hi)
    for k, x in enumerate(ps):
        a = date.fromisoformat(x["date"])
        nxt = date.fromisoformat(ps[k + 1]["date"]) if k + 1 < len(ps) else d1
        end = min(nxt, a + timedelta(days=GAP + 1), d1)
        a = max(a, d0)
        if end > a:
            w[x["usd"]] += (end - a).days
    return w


drops = []
for asin, l in hist.items():
    ps = l["prices"]
    if asin not in where or len(ps) < 4 or ps[-1]["date"] < latest:
        continue
    now = ps[-1]["usd"]
    if now < 10 or (ps[-2]["usd"] == now and ps[-3]["usd"] == now):
        continue
    if (date.fromisoformat(latest) - date.fromisoformat(ps[0]["date"])).days < 14:
        continue
    j = len(ps) - 1
    while j > 0 and ps[j - 1]["usd"] == now:
        j -= 1
    if j == 0:
        continue
    began = ps[j]["date"]
    w = day_weights(ps[:j], start, began)
    covered = sum(w.values())
    if covered < 10:
        continue
    usual, held = max(w.items(), key=lambda kv: (kv[1], -kv[0]))
    if held / covered < 0.6 or ps[j - 1]["usd"] != usual or not usual:
        continue
    pct = round((usual - now) / usual * 100)
    if pct < 5:
        continue
    pg, rank, r = where[asin]
    if rank > (len(pg["all"]) + 1) // 2:
        continue
    drops.append({"asin": asin, "page": pg["slug"], "was": round(usual, 2), "now": now, "pct": pct, "date": ps[-1]["date"],
                  "rank": rank, "of": len(pg["all"]), "held": held, "days": covered,
                  "lowest": now < min(x["usd"] for x in ps[:-1]), "since": ps[0]["date"]})
drops.sort(key=lambda d: -d["pct"])
per, kept = Counter(), []
for d in drops:
    br = where[d["asin"]][2]["brand"].lower()
    if per[br] < 2:
        kept.append(d)
        per[br] += 1


# ---- brand hubs (live "Shop by brand")
hubs = [{"slug": x["slug"], "brand": x["brand"], "button": x.get("button"), "ink": x.get("button_text"),
         "platforms": [p["label"] for p in x.get("platforms", [])]}
        for x in brands["brands"] if x.get("enabled", True) and x.get("home_strip", True)]
# home_strip: false keeps a brand page off the home page (Adam, 2026-12-11).

# Group subtitles exactly as the live home shows them.
import html as _html
_home = (DOCS / ("index-classic.html" if (DOCS / "index-classic.html").exists() else "index.html")).read_text(encoding="utf-8")
SUBS = {_html.unescape(m.group(1)): _html.unescape(m.group(2)) for m in
        re.finditer(r'<summary><h2>(.*?)</h2></summary>.*?<p class="group-sub">(.*?)</p>', _home, re.S)}

# "Deals on the major brands": build.py picks the brands; read its list off the live home.
_m = re.search(r"turn up across these lists:\s*(.*?)\.\s*Those brands", re.sub(r"<[^>]+>|\s+", " ", _home))
MAJOR = [x.strip() for x in re.split(r",\s*(?:and\s+)?|\s+and\s+", _html.unescape(_m.group(1))) if x.strip()] if _m else []
if len(SUBS) < len(GROUPS) or not MAJOR:
    sys.exit(f"could not read the group subtitles ({len(SUBS)}) or major brands ({len(MAJOR)}) off the classic home")

# Per-listing price history line, like the ranking pages' "Lowest price in our N checks since ...":
# [checks, first check date, current price is the strict lowest logged]. Null when there are under 3 checks.
for pg in pages:
    for r in pg["all"]:
        ps = (hist.get(r["asin"]) or {}).get("prices") or []
        r["hist"] = ([len(ps), ps[0]["date"], ps[-1]["usd"] == r["price"] and r["price"] < min(x["usd"] for x in ps[:-1])]
                     if len(ps) >= 3 else None)

# Snapshot test (psych review finding 2): no 4V/USB/M4/corded/Amp listing may carry a 12V/18V/20V platform,
# and no 40V listing may carry a 12V/18V/20V platform.
bad = []
for pg in pages:
    for r in pg["all"]:
        if not r["plat"]:
            continue
        p = next(x for x in load(DOCS / f"{pg['slug']}.json")["products"] if x["asin"] == r["asin"])
        text = listing_text(p)
        small = re.search(r"\b(12|18|20)V\b|M12|M18|V20|LXT|ONE\+|PWR CORE|POWERSHARE|MULTIVOLT", r["plat"].upper())
        if small and (not_platform(text) or (re.search(r"\b40\s*V\b", text) and not DUAL.search(text))):
            bad.append((pg["slug"], r["brand"], r["model"], r["plat"]))
if bad:
    sys.exit("platform test failed: " + repr(bad))

# Pack product rows as short arrays (the React side unpacks them in data.ts), like ThemisReviews' _pack().
PLATS = [p for p, _ in platforms.most_common()]
ROW = ["asin", "brand", "model", "price", "score", "rating", "reviews", "bought", "award", "plat", "kit", "image", "pdate", "hist"]
for pg in pages:
    pg["all"] = [[r[k] if k != "plat" else (PLATS.index(r["plat"]) if r["plat"] else -1) for k in ROW] for r in pg["all"]]

snap = {
    "row": ROW,
    "captured": max(p["captured"] for p in pages if p["captured"]),
    "distinct": len(distinct),
    "groups": [{"id": k, "label": v, "sub": SUBS.get(v, "")} for k, v in GROUPS.items()],
    "platforms": PLATS,
    "pages": pages, "drops": kept[:12], "drop_window": {"from": start, "to": latest}, "hubs": hubs, "major_brands": MAJOR,
}

# ---- site-live: holiday windows, header themes, Best of reveal (build.py's own helpers)
strip = [{"slug": g["slug"], "label": g.get("label") or g["title"].split(" (")[0], "holiday": False,
          "from": g.get("link_from"), "until": g.get("link_until"), "theme": None, "phase": None}
         for g in b.SEASONAL.get("gifts", []) if g.get("enabled")]
hol, today = [], date.today()
for h in b.holiday_configs():
    ph = h.get("_phase_pending")
    strip.append({"slug": h["slug"], "label": h.get("label") or h["title"], "holiday": True,
                  "from": h.get("link_from"), "until": h.get("link_until"), "theme": b.holiday_theme(h),
                  "phase": ({"from": ph["from"], "label": ph.get("label") or h.get("label"),
                             "theme": b.holiday_theme({**h, **ph})} if ph else None)})
    if not (h.get("link_from") and h.get("link_until") and today < date.fromisoformat(h["link_until"])):
        continue
    if ph:
        hol.append({"from": h["link_from"], "until": ph["from"], "theme": b.holiday_theme(h), "note": h.get("logo_note", "")})
        hol.append({"from": ph["from"], "until": h["link_until"], "theme": b.holiday_theme({**h, **ph}),
                    "note": ph.get("logo_note", h.get("logo_note", ""))})
    else:
        hol.append({"from": h["link_from"], "until": h["link_until"], "theme": b.holiday_theme(h), "note": h.get("logo_note", "")})
hol.sort(key=lambda w: w["from"])
live = {"built": b.NOW.strftime("%Y-%m-%d"), "updated": site["updated"], "request_endpoint": site.get("request_endpoint", ""),
        "tagline": site.get("tagline", ""), "description": site.get("description", ""), "storefront": site.get("storefront_url", ""),
        "email": site.get("contact_email", ""), "socials": site.get("socials", []), "strip": strip, "hol": hol,
        "hol_colors": {k: list(v) for k, v in b.HOLIDAY_LOGO.items()},
        "best_of": {"slug": b.best_of.SLUG, "reveal": b.best_of.REVEAL_DATE}}

OUT.mkdir(parents=True, exist_ok=True)
(OUT / "tbt.json").write_text(json.dumps(snap, separators=(",", ":")), encoding="utf-8")
(OUT / "site-live.json").write_text(json.dumps(live, indent=1), encoding="utf-8")
n = sum(len(p["all"]) for p in pages)  # rows are packed arrays here
for d in kept:
    r = where[d["asin"]][2]
    print(f"  drop {d['pct']}% {r['brand']} {r['model']}: {d['was']} -> {d['now']} (held {d['held']}/{d['days']} days)")
print(f"{len(pages)} pages, {n} rows, {len(distinct)} distinct, {len(kept)} drops ({len(drops)} qualified), {len(hubs)} brand hubs, "
      f"{len(snap['platforms'])} platforms, tbt.json {(OUT / 'tbt.json').stat().st_size // 1024} KB")
print("platforms:", platforms.most_common())
print("major brands:", MAJOR)
