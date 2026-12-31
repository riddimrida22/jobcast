"""Pages for partner colleges: /college/<slug> and /college/<slug>/<soc>.

A college links to its own page. Its students pick a career and see everything the full plan holds for it, free
until the date agreed. The pages stand apart from the public site: no payment, no prices, no advertising tags and no
accounts. Every figure comes from the same engine and data as the rest of the site, and no
language model is called.

Colleges are listed in the JOBCAST_COLLEGES environment variable (JSON, never in this public repository):
  {"<slug>": {"name": "...", "ends": "2027-06-30", "domains": ["students.college.edu", "college.edu"],      these are needed
              "office": "Career Services", "color": "#1f3a5f", "groups": [["Health", ["29-1141.00", ...]], ...]}}
JOBCAST_COLLEGE_SAMPLE=1 adds /college/sample, a made-up college to link to from flyers. It opens five careers in full.

Signing in: a student types an email address that ends in one of the college's domains, and we email a code. The code is
worked out from the address, the time and the site's secret, so no address or code is stored. Typing it sets a cookie
that is the same for everyone at the college. It needs JOBCAST_SECRET and RESEND_API_KEY; without the first, no real
college page exists.

What is counted: a random number in a cookie limited to /college, the day, the college and the career looked at. It
holds nothing about the person. Reports to a college are totals, and careers seen by fewer than five are grouped."""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from . import brand, nations

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{1,39}")
COLOR = "#1f3a5f"
COOKIE = "jb_cv"
PASS = "jb_college"
WINDOW = 1800                                       # a code works in the half hour it was made in and the next one
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # nothing that looks like something else; 32 letters, 8 of them in a code
OPEN_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "outlook.com", "hotmail.com", "live.com", "msn.com", "icloud.com", "me.com", "aol.com", "proton.me", "protonmail.com"}
MIN_GROUP = 5
BOTS = ("bot", "spider", "crawl", "slurp", "bingpreview", "facebookexternalhit", "headless", "python-", "curl", "wget")

GROUPS = [
    ["Health", ["29-1141.00", "31-9092.00", "29-2034.00", "29-2056.00"]],
    ["Business and law", ["11-1021.00", "13-2011.00", "43-3031.00", "23-2011.00"]],
    ["Technology and design", ["15-1252.00", "15-1254.00", "49-2011.00", "27-1024.00"]],
    ["Skilled trades", ["47-2111.00", "49-9021.00", "49-3023.00", "51-4121.00"]],
    ["Education and public service", ["25-2011.00", "21-1093.00", "33-3051.00", "25-2021.00"]],
]
# A sample opens only these careers in full. The others say that they open on a partner's own page, so the sample cannot stand in for one.
SAMPLE = {"name": "Example City College", "office": "Career Services", "ends": "2027-06-30", "sample": True,
          "open": ["29-1141.00", "13-2011.00", "15-1252.00", "49-9021.00", "25-2021.00"]}

# A trial opens the whole portal to people Bertrand sends its link to (31 Dec 2026). The link ends in ?code=...; only a scramble of the
# code is kept here, because this repository is public. A new code shuts out the old links.
TRIAL = {"trial": {"name": "Your College", "office": "Career Services", "ends": "2027-06-30", "code_sha": "8446f6eac68506c178f31f562050777b61ed2027c4b9ebc87aa349fba79847b0"}}


def trial_ok(c: Dict[str, Any], typed: Any) -> bool:
    t = re.sub(r"[\s-]", "", str(typed or "")).lower()[:60]
    return bool(c.get("trial")) and hmac.compare_digest(hashlib.sha256(t.encode()).hexdigest(), c["trial"])


# Shorter names for the cards. The career page also gives the official title.
SHORT = {"49-2011.00": "Computer and Office Machine Repairers", "49-9021.00": "Heating and Cooling Technicians", "43-3031.00": "Bookkeeping and Accounting Clerks",
         "29-2034.00": "Radiologic Technologists", "29-2056.00": "Veterinary Technologists", "23-2011.00": "Paralegals", "49-3023.00": "Automotive Technicians",
         "33-3051.00": "Police Officers", "25-2011.00": "Preschool Teachers", "25-2021.00": "Elementary School Teachers", "51-4121.00": "Welders", "29-2061.00": "Licensed Practical Nurses", "43-4061.00": "Government Benefits Interviewers",
         "49-2097.00": "Audiovisual Equipment Installers", "49-2021.00": "Radio and Cell Tower Technicians",
         "13-1161.00": "Marketing Specialists", "13-1121.00": "Event Planners"}

# Safer careers picked by hand from the ones that pass the tests in moves(). An empty list means: looked, none was good enough.
PICKED = {"11-1021.00": ["11-9151.00", "11-9161.00"], "43-3031.00": [], "49-2011.00": ["49-2097.00", "49-2021.00"], "27-1013.00": ["27-1025.00"], "29-2061.00": ["29-1141.00"],
          "27-2012.00": ["27-4031.00"], "23-2011.00": ["43-4061.00"], "11-9051.00": ["11-9179.02"], "17-3023.00": [], "17-3011.00": ["17-2051.01", "17-1022.00"],
          "27-1024.00": ["27-1025.00", "27-3031.00"], "15-1255.00": ["15-1299.09"], "49-3011.00": [], "47-2111.00": [], "13-2011.00": ["13-1111.00", "13-2052.00"],
          "27-4011.00": ["27-4031.00", "49-2097.00"], "49-3023.00": ["49-2021.00", "49-3092.00"], "15-1211.00": [], "17-3013.00": ["17-3022.00", "17-2051.02"],
          "37-3011.00": ["47-4051.00"], "47-2031.00": [], "49-3021.00": ["49-2021.00"], "51-4041.00": [], "15-1231.00": [], "51-4121.00": [], "49-9021.00": ["49-2021.00"],
          "13-1161.00": ["13-1111.00", "11-2022.00"], "17-2141.00": ["17-2199.11", "17-2051.02"], "17-2071.00": ["17-2199.11"], "27-3041.00": ["27-2012.00"], "15-2051.00": [], "23-1011.00": [],
          "35-2014.00": [], "33-3012.00": []}


# ---------------------------------------------------------------- the colleges
def _contrast_with_white(c: str) -> float:
    v = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
    return 1.05 / (0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05)


def _clean(slug: str, c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The college's settings, or None if something needed is missing or wrong (the page then does not exist)."""
    try:
        if not SLUG.fullmatch(slug) or not str(c["name"]).strip():
            return None
        color = str(c.get("color") or COLOR).lower()
        if not re.fullmatch(r"#[0-9a-f]{6}", color) or _contrast_with_white(color) < 4.5:
            color = COLOR                           # white text must stay readable on it
        groups = [[str(n), [str(s) for s in socs]] for n, socs in (c.get("groups") or GROUPS)]
        domains = c.get("domains") or []
        domains = sorted({str(d).strip().lower().lstrip("@") for d in domains}) if isinstance(domains, list) else []
        if any(not re.fullmatch(r"([a-z0-9-]+\.)+[a-z]{2,}", d) or d in OPEN_MAIL for d in domains):
            return None                             # one wrong domain could let anyone in
        return {"slug": slug, "name": str(c["name"]).strip()[:80], "office": str(c.get("office") or "Career Services").strip()[:60],
                "ends": date.fromisoformat(c["ends"]), "color": color, "groups": groups, "sample": bool(c.get("sample")), "open": list(c["open"]) if c.get("sample") else None, "domains": domains,
                "nat": nations.nation(c.get("country")), "trial": None, "kind": "college", "base": f"/college/{slug}", "find": "/v1/suggest", "layout": "college_base.html", "advisor": "advisor"}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def load() -> Dict[str, Dict[str, Any]]:
    try:
        raw = json.loads(os.environ.get("JOBCAST_COLLEGES") or "{}")
        raw = dict(raw) if isinstance(raw, dict) else {}
    except ValueError:
        print("[colleges] JOBCAST_COLLEGES is not valid JSON; no college pages", file=sys.stderr, flush=True)
        raw = {}
    raw.pop("sample", None)
    raw = {k: {**v, "sample": False} if isinstance(v, dict) else v for k, v in raw.items()}      # only the made-up college opens without signing in
    if os.environ.get("JOBCAST_COLLEGE_SAMPLE") == "1":
        raw["sample"] = SAMPLE
    if os.environ.get("JOBCAST_SECRET"):          # the pass in the cookie is only as good as the secret behind it
        raw.update(TRIAL)
    out = {}
    for slug, c in raw.items():
        ok = _clean(slug, c)
        if ok and TRIAL.get(slug) is c:
            out[slug] = {**ok, "trial": c["code_sha"]}
        elif ok and (ok["sample"] or (ok["domains"] and os.environ.get("JOBCAST_SECRET"))):
            out[slug] = ok
        else:
            print(f"[colleges] settings not usable for {str(slug)[:40]!r}; page left out", file=sys.stderr, flush=True)
    return out


# ---------------------------------------------------------------- the career page
def incomplete(o: Dict[str, Any]) -> bool:
    """Two inputs of the level are missing from the federal release for this job, so its level is not firm."""
    return o.get("interpersonal") is None or o.get("routine_structured") is None


def level_word(low: int, high: int) -> str:
    if low != high:
        return "Not settled"
    return "More exposed than most" if low <= 4 else "In the middle" if low <= 7 else "Safer than most"


def tone(low: int, high: int) -> str:
    return "open" if low != high else "low" if low <= 4 else "mid" if low <= 7 else "high"


class Careers:
    """What the pages say about each career. Kept for the life of the process: the data is fixed."""

    def __init__(self, engine):
        self.e, self.seen, self.levels = engine, {}, {}

    def level(self, o) -> tuple:
        """(low, high). Where inputs are missing, the job is scored again with the values of each job in the same
        family and the whole range is given, as in our printed reports."""
        soc = o["soc"]
        if soc not in self.levels:
            own = self.e.resilience_level(self.e.display_exposure(o))
            got = [own]
            if incomplete(o):
                kin = [k for k in self.e.snapshot.all_occupations() if k["soc"][:5] == soc[:5] and not incomplete(k)]
                got += [self.e.resilience_level(self.e.display_exposure({**o, "interpersonal": k["interpersonal"], "routine_structured": k["routine_structured"],
                                                                        "robo": o.get("robo") or k.get("robo")})) for k in kin]
                if len(kin) < 3:
                    got = [1, 10]                   # nothing to compare it with
            self.levels[soc] = (min(got), max(got))
        return self.levels[soc]

    def card(self, soc) -> Optional[Dict[str, Any]]:
        o = self.e.snapshot.occupation(soc)
        if not o:
            return None
        low, high = self.level(o)
        return {"soc": soc, "title": SHORT.get(soc, o["title"]), "official": o["title"], "low": low, "high": high, "word": level_word(low, high), "tone": tone(low, high)}

    def moves(self, o, low) -> List[Dict[str, Any]]:
        """Safer careers nearby. Each shares at least three core tasks, has a firm and higher level, and is not expected
        to shrink. Unless picked by hand it must also be related in O*NET, pay about the same or more, and need no
        more than one further step of education."""
        from riskcore import Profile
        out = {}
        pay, zone = o.get("median_wage_national"), o.get("job_zone") or 5
        hand = PICKED.get(o["soc"])
        for t in self.e.green_option(Profile(title=o["title"]), n=400).get("targets", []):
            c = self.e.snapshot.occupation(t["soc"])
            if not c or incomplete(c) or t["max_level"] <= low or t["growth"] is None or t["growth"] < 0 or t["qualified_k"] < 3 or not t["median_wage"]:
                continue
            if hand is None and (not t["adjacent"] or t["title"].startswith("First-Line") or t["title"] == "Chief Executives" or t["max_level"] < low + 2
                                 or (pay and t["median_wage"] < 0.9 * pay) or (t["job_zone"] or 9) > zone + 1):
                continue
            out[t["soc"]] = {"soc": t["soc"], "title": SHORT.get(t["soc"], t["title"]), "level": t["max_level"], "pay": t["median_wage"], "growth": t["growth"],
                             "k": t["qualified_k"], "m": t["qualified_m"], "more_school": (t["job_zone"] or 0) > zone}
        if hand is not None:
            return [{**out[s], "picked": True} for s in hand if s in out]
        return [{**m, "picked": False} for m in out.values()]

    def career(self, soc) -> Optional[Dict[str, Any]]:
        if soc in self.seen:
            return self.seen[soc]
        from riskcore import Profile
        o = self.e.snapshot.occupation(soc)
        a = self.e.assess(Profile(title=o["title"])) if o else {}
        if not a.get("ok") or a["occupation"]["soc"] != soc:
            return None
        r = self.card(soc)
        firm = r["low"] == r["high"]
        tasks = [{"name": t["name"].rstrip("."), "ai": round(t["ai"]), "much": "Most of it" if t["ai"] > 60 else "About half" if t["ai"] > 30 else "Little of it"}
                 for t in sorted(a["tasks"], key=lambda t: -t["ai"])]
        spread = bool(tasks) and tasks[0]["ai"] - tasks[-1]["ai"] >= 20
        band = a["timeline"]["band"]["id"]

        def quote(ts):
            """Short tasks, only ones that read well whole inside a sentence. Others are left to the list."""
            return [x[0].lower() + x[1:] for x in (t["name"] for t in ts) if not re.search(r"[,;:]", x) and len(x.split()) <= 16]

        r.update({
            "firm": firm, "tasks": tasks, "spread": spread, "pay": o.get("median_wage_national"), "growth": o.get("projection_pct"), "people": o.get("employment_national"),
            "when": None if not firm else {"near_term_high": 0, "partial_5_10yr": 1}.get(band, 2),
            "most": quote([t for t in tasks if t["ai"] >= 45]) if spread else [], "least": quote([t for t in tasks[::-1] if t["ai"] <= 30]) if spread else [],
            "moves_all": self.moves(o, r["low"]) if firm and r["low"] <= 7 else [], "look": firm and r["low"] <= 7})
        r["moves"] = r["moves_all"] if r["moves_all"] and r["moves_all"][0]["picked"] else r["moves_all"][:2]
        self.seen[soc] = r
        return r


# ---------------------------------------------------------------- counting
def _conn() -> sqlite3.Connection:
    from .datadir import data_dir
    c = sqlite3.connect(str(data_dir() / "colleges.db"), timeout=5.0)
    c.execute("CREATE TABLE IF NOT EXISTS college_use (day TEXT NOT NULL, slug TEXT NOT NULL, visitor TEXT NOT NULL, soc TEXT NOT NULL DEFAULT '', "
              "PRIMARY KEY (day, slug, visitor, soc))")
    return c


def count(slug: str, visitor: str, soc: str = "") -> None:
    """Best effort: a page never fails because it could not be counted."""
    try:
        c = _conn()
        try:
            with c:
                c.execute("INSERT OR IGNORE INTO college_use VALUES (?,?,?,?)", (datetime.now(timezone.utc).strftime("%Y-%m-%d"), slug, visitor, soc))
        finally:
            c.close()
    except sqlite3.Error as e:
        print(f"[colleges] count failed: {type(e).__name__}", file=sys.stderr, flush=True)


def usage(slug: str, title=lambda soc: soc) -> Dict[str, Any]:
    """The summary a college gets: totals only. Raises if the store cannot be read, so a failure never looks like no use."""
    c = _conn()
    try:
        people = c.execute("SELECT COUNT(DISTINCT visitor) FROM college_use WHERE slug=?", (slug,)).fetchone()[0]
        looked = c.execute("SELECT COUNT(DISTINCT visitor) FROM college_use WHERE slug=? AND soc<>''", (slug,)).fetchone()[0]
        rows = c.execute("SELECT soc, COUNT(DISTINCT visitor) n FROM college_use WHERE slug=? AND soc<>'' GROUP BY soc ORDER BY n DESC, soc", (slug,)).fetchall()
        months = c.execute("SELECT SUBSTR(day,1,7) m, COUNT(DISTINCT visitor) FROM college_use WHERE slug=? GROUP BY m ORDER BY m", (slug,)).fetchall()
    finally:
        c.close()
    return {"visitors": people, "looked_at_a_career": looked, "careers": [{"title": title(s), "visitors": n} for s, n in rows if n >= MIN_GROUP],
            "careers_seen_by_fewer_than_5": sum(n < MIN_GROUP for _, n in rows), "months": [{"month": m, "visitors": n} for m, n in months],
            "note": "A visitor is one browser. The same person on a phone and a computer counts twice."}


# ---------------------------------------------------------------- signing in
def address(c: Dict[str, Any], typed: Any) -> Optional[str]:
    """The address in plain form if it belongs to the college, else None."""
    m = re.fullmatch(r"([a-z0-9._%+'-]{1,64})@([a-z0-9.-]{4,120})", str(typed or "").strip().lower())
    return m.group(0) if m and m.group(2) in c["domains"] else None


def make_code(secret: str, slug: str, email: str, at: float) -> str:
    d = hmac.new(secret.encode(), f"college-code|{slug}|{email}|{int(at // WINDOW)}".encode(), hashlib.sha256).digest()
    return "".join(LETTERS[b % 32] for b in d[:8])


def right_code(secret: str, slug: str, email: str, typed: Any, at: float) -> bool:
    t = re.sub(r"[\s-]", "", str(typed or "")).upper()[:20].encode()
    return any([hmac.compare_digest(t, make_code(secret, slug, email, at - back).encode()) for back in (0, WINDOW)])


class Limit:
    """Stops the form being used to fill someone's inbox or use up our mail. Held in memory, as a scramble of the address."""

    def __init__(self, each=4, whole=400, span=3600):
        self.each, self.whole, self.span, self.sent = each, whole, span, []

    def ok(self, slug: str, key: str, now: float) -> bool:
        self.sent = [s for s in self.sent if now - s[0] < self.span]
        if sum(s[2] == key for s in self.sent) >= self.each or sum(s[1] == slug for s in self.sent) >= self.whole:
            return False
        self.sent.append((now, slug, key))
        return True


# ---------------------------------------------------------------- the pages
def today() -> date:
    """The date in the western US, so the last day runs to its end in every mainland state."""
    return (datetime.now(timezone.utc) - timedelta(hours=8)).date()


def register(app, engine) -> Careers:
    from flask import abort, jsonify, make_response, redirect, render_template, request
    from . import emailer
    colleges, careers, limit = load(), Careers(engine), Limit()
    app.extensions["jb_colleges"] = colleges

    def passed(c):
        """The same for everyone at the college, so it cannot be matched to an address."""
        return hmac.new(str(app.secret_key).encode(), f"college|{c['slug']}|{','.join(c['domains'])}{c['trial'] or ''}".encode(), hashlib.sha256).hexdigest()[:32]

    def allowed(c):
        return c["sample"] or hmac.compare_digest(request.cookies.get(PASS, "").encode(), passed(c).encode())

    def secure():
        return request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"

    def page(c, template, soc="", status=200, **ctx):
        over = today() > c["ends"]
        resp = make_response(render_template("college_over.html" if over else template, c=c, over=over, **ctx), 200 if over else status)
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        resp.headers["Cache-Control"] = "private, no-store"
        resp.headers["Referrer-Policy"] = "same-origin"
        ua = request.headers.get("User-Agent", "").lower()
        if not over and status == 200 and allowed(c) and request.method == "GET" and ua and not any(b in ua for b in BOTS):
            v = request.cookies.get(COOKIE, "")
            if not re.fullmatch(r"[0-9a-f]{32}", v):
                v = secrets.token_hex(16)
                left = max(1, (c["ends"] - today()).days + 1)
                resp.set_cookie(COOKIE, v, max_age=86400 * left, path="/college", httponly=True, samesite="Lax", secure=secure())
            count(c["slug"], v, soc)
        return resp

    def enter(c):
        resp = redirect(c["base"], 303)
        resp.headers["Cache-Control"] = "private, no-store"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.set_cookie(PASS, passed(c), max_age=86400 * min(180, (c["ends"] - today()).days + 1), path=c["base"], httponly=True, samesite="Lax", secure=secure())
        return resp

    def college(slug):
        return colleges.get(slug) or abort(404)

    @app.get("/college/<slug>")
    def college_home(slug):
        c = college(slug)
        if today() <= c["ends"] and trial_ok(c, request.args.get("code")):
            return enter(c)
        if not allowed(c):
            return page(c, "college_signin.html", step="email")
        q = (request.args.get("q") or "").strip()[:80]
        found = None
        if q:
            hit = [s["soc"] for s in engine.snapshot.suggest_titles(q)]
            found = [k for k in (careers.card(s) for s in hit) if k]
            exact = [k for k in found if q.lower() in (k["title"].lower(), k["official"].lower())]
            if len(exact) == 1 or len(found) == 1:
                return redirect(f"/college/{slug}/{(exact or found)[0]['soc']}")
        groups = [(n, [k for k in (careers.card(s) for s in socs) if k]) for n, socs in c["groups"]]
        return page(c, "college_home.html", groups=groups, q=q, found=found)

    @app.post("/college/<slug>")
    def college_enter(slug):
        """First the address, then the code we emailed to it."""
        c, now, secret = college(slug), time.time(), str(app.secret_key)
        if c["sample"] or c["trial"] or today() > c["ends"]:
            return redirect(c["base"], 303)
        email = address(c, request.form.get("email"))
        if not email:
            return page(c, "college_signin.html", status=400, step="email", wrong="address")
        if "code" in request.form:
            if not right_code(secret, slug, email, request.form["code"], now):
                return page(c, "college_signin.html", status=403, step="code", email=email, wrong="code")
            return enter(c)
        if not limit.ok(slug, hmac.new(secret.encode(), email.encode(), hashlib.sha256).hexdigest(), now):
            return page(c, "college_signin.html", status=429, step="code", email=email, wrong="often")
        code = make_code(secret, slug, email, now)
        sent = emailer.configured() and emailer.send(email, f"Your code for the {c['name']} career page", (
            f"Your code is {code[:4]}-{code[4:]}\n\nType it on the {c['name']} page on JobBreak, where you asked for it. Please use it within 30 minutes.\n\n"
            "If you did not ask for this code, you can ignore this email. We do not keep your address, and we will not write to you again unless you ask for another code.\n\n"
            "JobBreak, " + brand.site() + "\n"))[0]
        if not sent:
            print("[colleges] sign-in email not sent", file=sys.stderr, flush=True)
            return page(c, "college_signin.html", status=502, step="email", wrong="send")
        return page(c, "college_signin.html", step="code", email=email)

    @app.get("/college/<slug>/<soc>")
    def college_career(slug, soc):
        c = college(slug)
        if not allowed(c):
            return page(c, "college_signin.html", step="email")
        r = careers.career(soc) if re.fullmatch(r"\d\d-\d{4}\.\d\d", soc) else None
        if not r:
            return redirect(f"/college/{slug}")
        if c["open"] and soc not in c["open"]:
            return page(c, "sample_career.html", r=r, opens=[careers.card(s) for s in c["open"]])
        return page(c, "college_career.html", soc=soc, r=r if c["nat"]["code"] == "us" else nations.localize(engine, r, c["nat"]["code"]))

    @app.get("/admin/colleges.json")
    def admin_colleges():
        """The owner's totals per college. The key comes in the X-JobBreak-Key header, as for /admin/summary.json."""
        import hmac
        key, given = os.environ.get("JOBCAST_ADMIN_KEY"), request.headers.get("X-JobBreak-Key", "")
        if not key or not hmac.compare_digest(given.encode("utf-8"), key.encode("utf-8")):
            abort(404)

        def title(soc):
            k = careers.card(soc)
            return k["title"] if k else soc
        resp = jsonify({"as_of": int(time.time()), "colleges": [{"slug": s, "name": c["name"], "ends": c["ends"].isoformat(), **usage(s, title)} for s, c in colleges.items()]})
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Robots-Tag"] = "noindex"
        return resp

    return careers
