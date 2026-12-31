"""Pages for partner high schools: /school/<slug>, and under it one page per career, one for counselors and one about the page.

The school links to its page, which carries its name, color and logo, its own career groups, a note from its
counselors, its own links and local pay. It opens with a school code that the school gives its students and staff.

Students are often under 18, so these pages collect nothing about them: no count of visits, no accounts, no email
field, no advertising tags, no prices and no way into the public site. The only cookie remembers that the code was
typed, and it is the same for everyone at the school. Every figure comes from the same engine and data as the rest of the site (see colleges.Careers), and no language model is called.

Schools are listed in the JOBCAST_SCHOOLS environment variable (JSON, never in this public repository):
  {"<slug>": {"name": "...", "ends": "2027-08-31", "code": "..."}}         these three are needed (the code: 6 or more
  letters or digits; capitals, spaces and dashes do not matter; a new code shuts out everyone who had the old one).
  Optional: "office": "College and Career Counseling", "color": "#7a1f2b", "logo": "data:image/png;base64,..." (up to 20 KB),
  "headline": "...", "note": "a few sentences from the counselors", "links": [["Book a meeting", "https://..."]],
  "groups": [["Health sciences", ["29-1141.00", ...]], ...], "area": "35620", "area_name": "New York area"
JOBCAST_SCHOOL_SAMPLE=1 adds /school/sample, a made-up school to link to from flyers. It opens five careers in full."""

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from . import colleges, nations

OFFICE = "College and Career Counseling"
HEADLINE = "Will AI change the career you have in mind?"
LOGO_MAX = 20 * 1024
COOKIE = "jb_school"
GROUPS = [
    ["Health and animals", ["29-1141.00", "31-2021.00", "29-2034.00", "29-2056.00"]],
    ["Business and law", ["13-2011.00", "13-1161.00", "13-1121.00", "23-1011.00"]],
    ["Computing and engineering", ["15-1252.00", "15-1255.00", "17-2051.00", "17-2141.00"]],
    ["Building and repair", ["47-2111.00", "49-9021.00", "49-3023.00", "47-2031.00"]],
    ["Arts, food and service", ["27-1024.00", "35-1011.00", "33-2011.00", "25-2021.00"]],
]
SAMPLE = {"name": "Example High School", "ends": "2027-08-31", "color": "#7a1f2b", "area": "35620", "area_name": "New York area", "sample": True,
          "open": ["29-1141.00", "13-2011.00", "15-1252.00", "49-9021.00", "27-1024.00"],
          "note": "Not sure where to start? Pick two careers you like, print both pages and bring them to your next meeting with us."}

# Trials: the whole portal, for people Bertrand sends the link to. See TRIAL in colleges.py.
_TRIAL = {"name": "Your High School", "ends": "2027-06-30", "color": "#1f3a5f",
          "note": "Not sure where to start? Pick two careers you like, print both pages and bring them to your next meeting with us."}
TRIALS = {"trial-us": {**_TRIAL, "area": "35620", "area_name": "New York area", "code_sha": "fff1e1e52f058ee7c512622066c504ab39d2a548614653e6d7f8c948e9d266e4"},
          "trial-canada": {**_TRIAL, "office": "Guidance and Career Services", "country": "ca", "area": "toronto", "code_sha": "655c6ecfeacbd8bc884b801969e630e06c9805b31b670759c75710b10ffa472e"},
          "trial-uk": {**_TRIAL, "name": "Your School", "office": "Careers Advice", "country": "uk", "code_sha": "9c0fe2c7379382e46a879c1d787fbe53c0d06f9521ce3987c0fd995a3e3a3108"}}

# How the government's wording for the schooling usually needed to start is shown: in a table, and inside a sentence.
SCHOOLING = {
    "No formal educational credential": ("No set requirement", None),
    "High school diploma or equivalent": ("High school diploma", "a high school diploma"),
    "Some college, no degree": ("Some college", "some college"),
    "Postsecondary nondegree award": ("Certificate", "a certificate earned after high school"),
    "Associate's degree": ("Associate degree", "an associate degree"),
    "Bachelor's degree": ("Bachelor's degree", "a bachelor's degree"),
    "Master's degree": ("Master's degree", "a master's degree"),
    "Doctoral or professional degree": ("Doctoral or professional degree", "a doctoral or professional degree"),
}
# The government publishes these together with closely related jobs, under the second code.
TOGETHER = {"13-1021": "13-1020", "13-1022": "13-1020", "13-1023": "13-1020", "13-2022": "13-2020", "13-2023": "13-2020", "21-1011": "21-1018", "21-1014": "21-1018",
            "25-2055": "25-2052", "25-2056": "25-2052", "25-9042": "25-9045", "25-9043": "25-9045", "25-9049": "25-9045", "29-2011": "29-2010", "29-2012": "29-2010",
            "31-1121": "31-1120", "31-1122": "31-1120", "39-7011": "39-7010", "39-7012": "39-7010", "47-4091": "47-4090", "47-4099": "47-4090",
            "51-2022": "51-2028", "51-2023": "51-2028", "51-2092": "51-2090", "51-2099": "51-2090",
            "53-1042": "53-1047", "53-1043": "53-1047", "53-1044": "53-1047", "53-1049": "53-1047"}
EDUCATION = json.loads((Path(__file__).resolve().parents[1] / "data" / "sources" / "entry_education.json").read_text(encoding="utf-8"))["education"]


def schooling(soc: str) -> tuple:
    """(for a table, for a sentence) for a career, such as ("Bachelor's degree", "a bachelor's degree")."""
    s = soc[:7]
    return SCHOOLING.get(EDUCATION.get(s) or EDUCATION.get(TOGETHER.get(s, "")), ("Not published", None))


def _https(u: Any) -> Optional[str]:
    u = str(u or "").strip()
    return u if re.fullmatch(r"https://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(:\d+)?(/[^\s\"'<>\\]*)?", u) and len(u) <= 300 else None


def _logo(v: Any) -> Optional[str]:
    """A small PNG held in the settings, so that no outside file is loaded."""
    m = re.fullmatch(r"data:image/png;base64,([A-Za-z0-9+/]+=*)", str(v or ""))
    try:
        raw = base64.b64decode(m.group(1), validate=True) if m else b""
    except (binascii.Error, ValueError):
        return None
    return m.group(0) if raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) <= LOGO_MAX else None


def plain(code: Any) -> str:
    return re.sub(r"[\s-]", "", str(code or "")).lower()[:60]


def _clean(slug: str, s: Any, metros: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """The school's settings, or None if something needed is missing or wrong (the page then does not exist)."""
    try:
        c = colleges._clean(slug, {**s, "office": s.get("office") or OFFICE, "groups": s.get("groups") or GROUPS})
        code, nat, trial = plain(s.get("code")), nations.nation(s.get("country")), s["code_sha"] if TRIALS.get(slug) is s else None
        if not c or not (c["sample"] or trial or re.fullmatch(r"[a-z0-9]{6,40}", code)):
            return None
        area = str(s.get("area") or "")
        metros = nat.get("areas") or (metros if nat["code"] == "us" else {})
        area = area if area in metros and area != "US" else None
        links = [(str(n).strip()[:60], _https(u)) for n, u in (s.get("links") or [])]
        c.update({"kind": "school", "base": f"/school/{slug}", "find": f"/school/{slug}/find", "layout": "school_base.html", "nat": nat, "trial": trial, "advisor": {"ca": "counsellor", "uk": "careers adviser"}.get(nat["code"], "counselor"),
                  "headline": str(s.get("headline") or HEADLINE).strip()[:90], "note": str(s.get("note") or "").strip()[:500], "logo": _logo(s.get("logo")),
                  "links": [x for x in links if all(x)][:6], "area": area, "area_name": str(s.get("area_name") or metros.get(area, "")).strip()[:60] if area else None, "code": code})
        return c
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def load(metros: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    try:
        raw = json.loads(os.environ.get("JOBCAST_SCHOOLS") or "{}")
        raw = dict(raw) if isinstance(raw, dict) else {}
    except ValueError:
        print("[schools] JOBCAST_SCHOOLS is not valid JSON; no school pages", file=sys.stderr, flush=True)
        raw = {}
    raw.pop("sample", None)
    raw = {k: {**v, "sample": False} if isinstance(v, dict) else v for k, v in raw.items()}      # only the made-up school opens without a code
    if os.environ.get("JOBCAST_SCHOOL_SAMPLE") == "1":
        raw["sample"] = SAMPLE
    raw.update(TRIALS)
    out = {}
    for slug, s in raw.items():
        ok = _clean(slug, s, metros)
        if ok:
            out[slug] = ok
        else:
            print(f"[schools] settings not usable for {str(slug)[:40]!r}; page left out", file=sys.stderr, flush=True)
    return out


class NoCookies:
    """Takes every cookie but the school pass off the answers under /school/, whatever part of the site set it."""

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        if not environ.get("PATH_INFO", "").startswith("/school/"):
            return self.app(environ, start_response)

        def start(status, headers, *rest):
            return start_response(status, [h for h in headers if h[0].lower() != "set-cookie" or h[1].startswith(COOKIE + "=")], *rest)
        return self.app(environ, start)


def register(app, engine, careers) -> None:
    from flask import abort, jsonify, make_response, redirect, render_template, request
    schools = load(engine.snapshot.data.get("metros", {}))
    app.extensions["jb_schools"] = schools
    app.wsgi_app = NoCookies(app.wsgi_app)

    def school(slug):
        return schools.get(slug) or abort(404)

    def facts(c, r):
        if c["nat"]["code"] != "us":
            return nations.localize(engine, r, c["nat"]["code"], c["area"])
        table, said = schooling(r["soc"])
        return {**r, "school": table, "school_said": said, "local": local_pay(c, r["soc"]), "moves": [{**m, "school": schooling(m["soc"])[0]} for m in r["moves"]]}

    def local_pay(c, soc):
        w = engine.snapshot.metro_wage(soc[:7], c["area"]) if c["area"] else None
        return (w or {}).get("median_wage")

    def passed(c):
        """The same for everyone at the school, so it says nothing about who the person is."""
        return hmac.new(str(app.secret_key).encode(), f"school|{c['slug']}|{c['code']}{c['trial'] or ''}".encode(), hashlib.sha256).hexdigest()[:32]

    def allowed(c):
        return c["sample"] or hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), passed(c).encode())

    def guard(c, resp):
        """Nothing may be loaded from or sent to another website, and no other website may show the page inside its own."""
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        resp.headers["Cache-Control"] = "private, no-store"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                                                   "form-action 'self'; base-uri 'none'; frame-ancestors 'self'")
        return resp

    def page(c, template, anyone=False, status=200, **ctx):
        if colleges.today() > c["ends"]:
            template, status = "college_over.html", 200
        elif not anyone and not allowed(c):
            template = "school_code.html"
        return guard(c, make_response(render_template(template, c=c, **ctx), status))

    def card(soc):
        k = careers.card(soc)
        return k

    @app.get("/school/<slug>")
    def school_home(slug):
        c = school(slug)
        if colleges.today() <= c["ends"] and colleges.trial_ok(c, request.args.get("code")):
            return enter(c)
        if not allowed(c):
            return page(c, "school_code.html")
        q = (request.args.get("q") or "").strip()[:80]
        found = None
        if q:
            found = [k for k in (card(s["soc"]) for s in engine.snapshot.suggest_titles(q)) if k]
            exact = [k for k in found if q.lower() in (k["title"].lower(), k["official"].lower())]
            if len(exact) == 1 or len(found) == 1:
                return guard(c, redirect(f"{c['base']}/{(exact or found)[0]['soc']}"))
        groups = [(n, [k for k in (card(s) for s in socs) if k]) for n, socs in c["groups"]]
        return page(c, "school_home.html", groups=groups, q=q, found=found)

    @app.post("/school/<slug>")
    def school_enter(slug):
        c = school(slug)
        if c["sample"] or colleges.today() > c["ends"]:
            return guard(c, redirect(c["base"], 303))
        typed = request.form.get("code")
        if not (colleges.trial_ok(c, typed) if c["trial"] else hmac.compare_digest(plain(typed).encode(), c["code"].encode())):
            return page(c, "school_code.html", anyone=True, status=403, wrong=True)
        return enter(c)

    def enter(c):
        resp = guard(c, redirect(c["base"], 303))
        resp.set_cookie(COOKIE, passed(c), max_age=86400 * min(300, (c["ends"] - colleges.today()).days + 1), path=c["base"], httponly=True, samesite="Lax",
                        secure=request.is_secure or request.headers.get("X-Forwarded-Proto") == "https")
        return resp

    @app.get("/school/<slug>/find")
    def school_find(slug):
        c = school(slug)
        if not allowed(c):
            abort(403)
        return guard(c, jsonify({"suggestions": [{"soc": s["soc"], "title": s["title"]} for s in engine.snapshot.suggest_titles(request.args.get("q", "")[:80])]}))

    @app.get("/school/<slug>/counselors")
    def school_counselors(slug):
        c = school(slug)
        rows = [(n, [facts(c, r)
                     for r in (careers.career(s) for s in socs if not c["open"] or s in c["open"]) if r]) for n, socs in c["groups"]]
        return page(c, "school_counselors.html", rows=rows)

    @app.get("/school/<slug>/about")
    def school_about(slug):
        return page(school(slug), "school_about.html", anyone=True)

    @app.get("/school/<slug>/<soc>")
    def school_career(slug, soc):
        c = school(slug)
        r = careers.career(soc) if re.fullmatch(r"\d\d-\d{4}\.\d\d", soc) else None
        if not r:
            return guard(c, redirect(c["base"]))
        if not allowed(c):
            return page(c, "school_code.html")
        if c["open"] and soc not in c["open"]:
            return page(c, "sample_career.html", r=r, opens=[careers.card(s) for s in c["open"]])
        return page(c, "school_career.html", r=facts(c, r))
