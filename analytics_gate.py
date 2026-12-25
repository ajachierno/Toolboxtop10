"""Cloudflare Web Analytics, loaded only where the analytics-region Worker allows it.

The page asks the Worker whether the visitor's region is allowed. California, the EEA, the UK,
Switzerland and unknown locations get "no", and a failed request counts as "no". The rules live in
the Worker, and policy_text.privacy() describes them: keep the two in step. This file is identical
in both site repos.
"""
import re

REGION_URL = "https://analytics-region.site-requests.workers.dev/"


def tag(token):
    """The inline loader, or "" when there is no token."""
    token = (token or "").strip()
    if not token:
        return ""
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise SystemExit(f"cloudflare_beacon_token={token!r} does not look valid")
    return ("<script>(function(){if(!window.fetch)return;"
            f"fetch('{REGION_URL}',{{credentials:'omit',cache:'no-store'}})"
            ".then(function(r){return r.ok?r.json():null;})"
            ".then(function(d){if(!d||d.analytics!==true)return;"
            "var s=document.createElement('script');s.defer=true;"
            "s.src='https://static.cloudflareinsights.com/beacon.min.js';"
            f"s.setAttribute('data-cf-beacon','{{\"token\":\"{token}\"}}');"
            "document.body.appendChild(s);}).catch(function(){});})();</script>")
