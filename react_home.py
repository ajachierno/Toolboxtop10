"""Home page (React app in home/), rebuilt from this build's own data on every build.py run.

build.py calls build() at the end of main(), after the category pages, their JSON twins,
docs/index.json, llms.txt, the price tracker and the classic home (docs/index-classic.html) are written:

1. home_snapshot.py writes home/src/data/tbt.json (rankings, platforms, price drops) and
   site-live.json (holiday windows, header themes, Best of reveal, request endpoint) from the
   local build, never from the live site.
2. Copies home/ to a build folder outside OneDrive (node_modules must not sync), runs `npm ci`
   when package-lock.json changes, then `npm run build` (Vite + prerendered HTML).
3. Adds build.py's tracking tags (Cloudflare beacon, site verification) and writes docs/index.html,
   with the scripts and CSS in docs/home-assets/.

If any step fails it prints a WARNING and keeps the last good docs/index.html. Only when no React
home has ever been written does docs/index.html fall back to the classic page. Set
TBT_HOME_SKIP=1 to skip the React step for a quick build (the existing home page stays).
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent
HOME = ROOT / "home"
HDATA = HOME / "src" / "data"
OUT = ROOT / "docs"
MARK = "<!-- tbt-home: react -->"
WORK = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "tbt-home-build"
ASSETS = "home-assets"


def _npm():
    """npm on PATH, or a Node install a scheduled run's thinner PATH may miss."""
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        spots = sorted(local.glob("Microsoft/WinGet/Packages/OpenJS.NodeJS*/node-*/npm.cmd"), reverse=True)
        spots += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "npm.cmd"]
        npm = next((str(p) for p in spots if p.exists()), None)
    if not npm:
        raise RuntimeError("npm is not installed on this machine (Node.js is needed to build the home page)")
    return npm


def _run(cmd, cwd):
    env = dict(os.environ)
    env["PATH"] = str(Path(cmd[0]).parent) + os.pathsep + env.get("PATH", "")  # node beside npm
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise RuntimeError(f"{' '.join(map(str, cmd))} failed:\n{(r.stdout + r.stderr)[-1500:]}")
    return r.stdout


def _sync_dir(src, dest):
    """Copy src over dest, then drop files dest has that src no longer does (copying over the folder
    avoids the Access denied errors Windows gives when a just-deleted folder is recreated)."""
    shutil.copytree(src, dest, dirs_exist_ok=True)
    keep = {p.relative_to(src) for p in src.rglob("*")}
    for p in sorted(dest.rglob("*"), key=lambda q: len(q.parts), reverse=True):
        if p.relative_to(dest) not in keep:
            try:
                p.rmdir() if p.is_dir() else p.unlink()
            except OSError:
                pass


def snapshot():
    r = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "home_snapshot.py"), str(ROOT), str(HDATA)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise RuntimeError(f"home_snapshot.py failed:\n{(r.stdout + r.stderr)[-1500:]}")
    return next((ln for ln in r.stdout.splitlines() if " pages, " in ln), "").strip()


def compile_app():
    npm = _npm()
    WORK.mkdir(parents=True, exist_ok=True)
    for item in HOME.iterdir():
        if item.name in ("node_modules", "dist", "dist-ssr"):
            continue
        dest = WORK / item.name
        if item.is_dir():
            _sync_dir(item, dest)
        else:
            shutil.copy2(item, dest)
    lock = hashlib.sha256((HOME / "package-lock.json").read_bytes()).hexdigest()
    stamp = WORK / "node_modules" / ".lock-sha256"
    if not stamp.exists() or stamp.read_text() != lock:
        print("  home page: installing build tools (npm ci)")
        _run([npm, "ci", "--no-audit", "--no-fund"], WORK)
        stamp.write_text(lock)
    _run([npm, "run", "build"], WORK)
    return (WORK / "dist" / "index.html").read_text(encoding="utf-8")


def publish_assets():
    """Copy the hashed scripts and CSS into docs/home-assets/. Returns the file names this build uses."""
    src = WORK / "dist" / ASSETS
    dest = OUT / ASSETS
    dest.mkdir(exist_ok=True)
    names = set()
    for f in src.iterdir():
        shutil.copy2(f, dest / f.name)
        names.add(f.name)
    if not names:
        raise RuntimeError("the build produced no files in dist/" + ASSETS)
    return names


def prune_assets(keep):
    """Drop asset files no page refers to any more (only after the new index.html is written)."""
    for f in (OUT / ASSETS).iterdir():
        if f.name not in keep:
            f.unlink()


def finish(html, b):
    """build.py's own tracking tags (analytics beacon, site verification) replace the placeholder."""
    if "<!--tracking-->" not in html:
        raise RuntimeError("built page has no <!--tracking--> placeholder")
    html = html.replace("<!--tracking-->", b.tracking_head(b.TRACKING, True).strip(), 1)
    if not html.lower().startswith("<!doctype html>"):
        raise RuntimeError("built page does not start with <!doctype html>")
    return html.replace("<!doctype html>", "<!doctype html>\n" + MARK, 1)


_LD = re.compile(r'<script type="application/ld\+json">.*?</script>', re.S)
_HEAD_META = ("description", "og:title", "og:description", "og:url", "og:image", "og:type", "og:site_name",
              "twitter:card", "twitter:title", "twitter:description", "twitter:image")


def sync_head(html, classic):
    """Structured data, title and share/description meta from build.py's own home page (so edits to
    data/site.json, e.g. same_as or the description, reach the React home on the next build)."""
    head_c = classic.split("</head>", 1)[0]
    blocks = _LD.findall(head_c)
    if not blocks:
        raise RuntimeError("index-classic.html has no JSON-LD to copy")
    head, rest = html.split("</head>", 1)
    if not _LD.search(head):
        raise RuntimeError("built page has no JSON-LD block to replace")
    first = True

    def swap(_m):
        nonlocal first
        out = "\n".join(blocks) if first else ""
        first = False
        return out
    head = _LD.sub(swap, head)
    t = re.search(r"<title>.*?</title>", head_c, re.S)
    if t:
        head = re.sub(r"<title>.*?</title>", lambda _m: t.group(0), head, count=1, flags=re.S)
    for key in _HEAD_META:
        attr = "property" if key.startswith("og:") else "name"
        pat = rf'<meta {attr}="{re.escape(key)}" content="[^"]*"\s*/?>'
        c = re.search(pat, head_c)
        if c and re.search(pat, head):
            head = re.sub(pat, lambda _m: c.group(0), head, count=1)
    return head + "</head>" + rest


def build(site, b, classic_html):
    """Write docs/index.html from the React app. Returns True when the new page was written."""
    index = OUT / "index.html"
    have_react = index.exists() and MARK in index.read_text(encoding="utf-8", errors="replace")[:200]
    if os.environ.get("TBT_HOME_SKIP") == "1":
        print("  home page: TBT_HOME_SKIP=1, kept the existing docs/index.html")
        if not have_react:
            index.write_text(classic_html, encoding="utf-8")
        return False
    try:
        summary = snapshot()
        html = sync_head(finish(compile_app(), b), classic_html)
        used = publish_assets()
        js = [m for m in used if m.endswith(".js")]
        missing = [n for n in used if n.endswith((".js", ".css")) and n not in html
                   and not any(n in (WORK / "dist" / ASSETS / m).read_text(encoding="utf-8", errors="replace") for m in js)]
        if missing:
            raise RuntimeError(f"built page does not reference {missing}")
        index.write_text(html, encoding="utf-8")
        prune_assets(used)
        print(f"Built home page (React): {summary}")
        return True
    except Exception as ex:  # never break the site build over the home page
        print(f"  WARNING: home page (React) not rebuilt: {ex}")
        if have_react:
            print("  WARNING: docs/index.html still holds the last good React home; its prices are from that build. Fix and rebuild.")
        else:
            index.write_text(classic_html, encoding="utf-8")
            print("  WARNING: no React home existed yet, so docs/index.html is the classic home page.")
        return False
