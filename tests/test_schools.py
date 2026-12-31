import base64
import json
import re
from datetime import timedelta
from pathlib import Path

import pytest

from server import colleges, create_app, schools

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/130"}
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 40).decode()
CODE = "maple4827"
PAGES = ("", "/29-1141.00", "/13-2011.00", "/15-1252.00", "/counselors", "/about", "?q=nurse", "?q=zzzqqq")


@pytest.fixture
def make(monkeypatch, tmp_path):
    """make(listed=..., sample=...) gives an app on the live data with its own empty data folder."""
    import server.datadir as dd
    monkeypatch.setattr(dd, "data_dir", lambda: tmp_path)
    monkeypatch.setenv("JOBCAST_SNAPSHOT", str(Path(__file__).resolve().parents[1] / "data" / "demo" / "snapshot.json"))

    real = schools.TRIALS

    def _make(listed=None, sample=False, trials=False):
        monkeypatch.setattr(schools, "TRIALS", real if trials else {})
        monkeypatch.setenv("JOBCAST_SCHOOLS", listed if isinstance(listed, str) else json.dumps(listed or {}))
        monkeypatch.setenv("JOBCAST_SCHOOL_SAMPLE", "1" if sample else "")
        app = create_app()
        app.config.update(TESTING=True)
        return app
    return _make


def one(**kw):
    return {"north": {"name": "North High", "ends": "2099-06-30", "code": CODE, **kw}}


def enter(app, slug="north"):
    """A visitor who has typed the school code."""
    c = app.test_client()
    assert c.post("/school/" + slug, data={"code": CODE}, headers=UA).status_code == 303
    return c


def text(client, url):
    r = client.get(url, headers=UA)
    assert r.status_code == 200, url
    return r.get_data(as_text=True)


def test_off_unless_listed_and_sample_is_made_up(make):
    c = make().test_client()
    assert [c.get("/school/" + s).status_code for s in ("sample", "north", "north/about", "north/counselors", "north/find")] == [404] * 5
    assert "is a made-up high school" in text(make(sample=True).test_client(), "/school/sample")
    assert "made-up" not in text(enter(make(one())), "/school/north")


def test_nothing_opens_without_the_school_code(make):
    app = make({**one(), "south": {"name": "South High", "ends": "2099-06-30", "code": "other-9911"}})
    c = app.test_client()
    for u in PAGES:
        if u != "/about":
            h = text(c, "/school/north" + u)
            assert "School code" in h and "Type a career" not in h and "Registered Nurses" not in h and CODE not in h, u
    assert c.get("/school/north/find?q=nurse").status_code == 403
    assert "Your privacy" in text(c, "/school/north/about")                         # can be read before typing the code
    for bad in ("", "wrong1", "other-9911", "\u00e9" * 6):
        r = c.post("/school/north", data={"code": bad})
        assert r.status_code == 403 and "That code did not work" in r.get_data(as_text=True) and "Set-Cookie" not in r.headers
    r = c.post("/school/north", data={"code": " Maple-4827 "})                        # capitals, spaces and dashes do not matter
    ck = r.headers["Set-Cookie"]
    assert r.status_code == 303 and re.match(r"jb_school=[0-9a-f]{32};", ck) and "Path=/school/north" in ck and "HttpOnly" in ck and CODE not in ck
    assert "Type a career" in text(c, "/school/north") and "School code" in text(c, "/school/south")
    assert app.test_client().post("/school/north", data={"code": CODE}).headers["Set-Cookie"].split(";")[0] == ck.split(";")[0]      # the same for everyone
    other = make(one(code="birch5512")).test_client()
    other.set_cookie("jb_school", ck.split(";")[0].split("=")[1], path="/school/north")
    assert "School code" in text(other, "/school/north")                            # a new code shuts out the old one


def test_a_real_school_cannot_be_listed_without_a_code(make):
    for bad in ({"code": ""}, {"code": "abc"}, {"code": None}, {"code": "", "sample": True}):
        assert make(one(**bad)).extensions["jb_schools"] == {}, bad


def test_collects_nothing(make, tmp_path):
    """No cookie even when an address asks the rest of the site for one, and no visit is stored."""
    import sqlite3
    c = enter(make(one(area="35620")))
    for u in PAGES + ("/find?q=nur", "?lang=es&country=uk&r=abc123", "/99-9999.99"):
        assert "Set-Cookie" not in c.get("/school/north" + u, headers=UA).headers, u
    kept = []
    for db in tmp_path.glob("*.db"):
        con = sqlite3.connect(str(db))
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            kept += [(db.name, t) for r in con.execute(f'SELECT * FROM "{t}"') if "school" in str(r) or "north" in str(r).lower()]
        con.close()
    assert not kept
    assert "Set-Cookie" in c.get("/?lang=es", headers=UA).headers      # the rest of the site is unchanged


def test_no_sale_tracking_outside_files_or_way_into_the_public_site(make):
    c = make(one(area="35620", logo=PNG, links=[["Book", "https://north.example.org/book"]]))
    c = enter(c)
    for u in PAGES:
        r = c.get("/school/north" + u, headers=UA)
        h = r.get_data(as_text=True)
        assert r.status_code == 200 and "noindex" in r.headers["X-Robots-Tag"] and r.headers["Referrer-Policy"] == "no-referrer"
        for word in ("tiktok", "fbq(", "gtag", "stripe", "checkout", "$0.99", "$4.99", "coupon", "googleapis", 'type="email"', "document.cookie", "localstorage", "aged 18"):
            assert word not in h.lower(), (u, word)
        assert not re.search(r'(src|rel="stylesheet" href)="https?://', h)
        for link in re.findall(r'(?:href|action)="(/[^"]*)"', h):
            assert link.startswith(("/school/north", "/static/")), (u, link)
        for call in re.findall(r"fetch\('([^']*)", h) + re.findall(r"location\.href = '([^']*)", h):
            assert call.startswith("/school/north/"), (u, call)


def test_browser_is_told_to_load_nothing_from_elsewhere(make):
    csp = make(one()).test_client().get("/school/north", headers=UA).headers["Content-Security-Policy"]
    assert csp.endswith("frame-ancestors 'self'") and "default-src 'none'" in csp and "http" not in csp


def test_bad_settings(make):
    assert make("not json").test_client().get("/").status_code == 200
    assert make("[1]").extensions["jb_schools"] == {}
    bad = {"a1": {"name": "No date"}, "b1": None, "Bad Slug": {"name": "x", "ends": "2099-01-01"}, "d1": {"name": "x", "ends": "soon"},
           "e1": {"name": "x", "ends": "2099-01-01", "code": CODE, "links": ["x"]}, **one()}
    assert set(make(bad).extensions["jb_schools"]) == {"north"}


def test_customized(make):
    c = enter(make(one(office="Guidance", color="#7a1020", logo=PNG, headline="What is next for you?", note="Come and see us <b>soon</b>.", links=[["Book a meeting", "https://north.example.org/book"], ["Bad", "javascript:alert(1)"]],
                 groups=[["Nursing program", ["29-1141.00"]], ["Media program", ["27-4011.00"]]], area="31080", area_name="Los Angeles area")))
    h = text(c, "/school/north")
    for s in ("What is next for you?", "From Guidance:", "&lt;b&gt;soon", "Nursing program", "Media program", "#7a1020", PNG, "https://north.example.org/book"):
        assert s in h, s
    assert "javascript:alert" not in h and "Electricians" not in h
    assert "Median pay, Los Angeles area" in text(c, "/school/north/29-1141.00")
    t = text(c, "/school/north/counselors")
    assert "Nursing program" in t and "Electricians" not in t and "Los Angeles area" in t


def test_logo_and_area_are_checked(make):
    get = lambda **kw: make(one(**kw)).extensions["jb_schools"]["north"]
    big = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * schools.LOGO_MAX).decode()
    for bad in ("https://north.example.org/logo.png", "data:image/svg+xml;base64,PHN2Zz4=", "data:image/png;base64,AAAA", PNG + '" onload="x', big):
        assert get(logo=bad)["logo"] is None
    assert get(logo=PNG)["logo"] == PNG
    assert get(area="00000", area_name="Nowhere")["area_name"] is None and get(area="US")["area"] is None
    assert "Median pay, US" in text(enter(make(one())), "/school/north/29-1141.00")


def test_figures_match_the_college_pages_and_the_government_tables(make):
    c = enter(make(one(area="35620")))
    h = text(c, "/school/north/29-1141.00")
    for s in ("Bachelor&#39;s degree", "$119,720", "$97,550", "Print for my counselor", "The usual starting point is a bachelor&#39;s degree"):
        assert s in h, s
    from riskcore import load_default_engine
    e = load_default_engine()
    assert "1 to 5" in text(c, "/school/north/15-1252.00")
    none = {o["soc"][:7] for o in e.snapshot.all_occupations() if schools.schooling(o["soc"])[0] == "Not published"}
    assert none and all(s == "11-1031" or s.startswith("55-") for s in none), none
    for code in schools.TOGETHER.values():
        assert code in schools.EDUCATION
    assert set(schools.EDUCATION.values()) == set(schools.SCHOOLING)


def test_every_career_page_opens(make):
    c = enter(make(one(area="35620")))
    from riskcore import load_default_engine
    for o in load_default_engine().snapshot.all_occupations():
        h = text(c, "/school/north/" + o["soc"])
        assert "None" not in re.sub(r"<style.*?</style>", "", h, flags=re.S), o["soc"]


def test_every_default_career_exists(make):
    h = text(enter(make(one())), "/school/north/counselors")
    assert h.count('<th scope="row">') == sum(len(s) for _, s in schools.GROUPS) == 20


def test_search(make):
    c = enter(make(one()))
    assert "Careers that match" in text(c, "/school/north?q=nurse")
    assert "<b>x" not in text(c, "/school/north?q=<b>x")
    assert c.get("/school/north?q=Registered+Nurses").headers["Location"].endswith("/school/north/29-1141.00")
    assert c.get("/school/north/99-9999.99").headers["Location"].endswith("/school/north")
    got = c.get("/school/north/find?q=nurse").get_json()["suggestions"]
    assert got and all(set(s) == {"soc", "title"} for s in got)


def test_closes_the_day_after_the_last_day(make):
    t = colleges.today()
    app = make({"last": {"name": "Last Day", "ends": t.isoformat(), "code": CODE}, "gone": {"name": "Gone", "ends": (t - timedelta(days=1)).isoformat(), "code": CODE}})
    c = enter(app, "last")
    assert "Type a career" in text(c, "/school/last")
    for u in ("", "/29-1141.00", "/counselors"):
        assert "This page has closed" in text(c, "/school/gone" + u)


def test_public_privacy_page_says_so(make):
    assert "partner high schools" in text(make().test_client(), "/privacy")


def test_sample_opens_five_careers_and_a_real_page_opens_all(make, monkeypatch):
    monkeypatch.setenv("JOBCAST_COLLEGE_SAMPLE", "1")
    c = enter(make(one(open=["29-1141.00"]), sample=True))
    for base, opens in (("/school/sample/", schools.SAMPLE["open"]), ("/college/sample/", colleges.SAMPLE["open"])):
        home = text(c, base[:-1])
        now, later = home.split("Only in the full portal</h2>")
        assert len(opens) == 5 and now.count('class="card full"') == 5 and "card later" not in now
        assert later.count('class="card later"') == 15 and "card full" not in later and later.count("Full portal only</span>") == 15
        assert "This is a demo" in home and "sample" not in home.replace(base[1:-1], "").lower()
        found = text(c, base[:-1] + "?q=engineer")
        assert "Full portal only" in found.split("Open in this demo: try these")[0]
        for soc in opens:
            assert "How much of each task AI could do" in text(c, base + soc) or "What you can do now" in text(c, base + soc)
        h = text(c, base + "47-2111.00")
        assert "Not open in this demo" in h and "What you can do now" not in h and "How much of each task" not in h
    assert text(c, "/school/sample/counselors").count('<th scope="row">') == 5
    assert "What you can do now" in text(c, "/school/north/47-2111.00") and "card full" not in text(c, "/school/north")
    real = text(c, "/school/north") + text(c, "/school/north/13-2011.00") + text(c, "/school/north/counselors")
    assert "demo" not in real.lower() and "full portal" not in real.lower() and "Or start with one of these" in real


def test_demo_pages_show_no_level(make, monkeypatch):
    # BB, 27 Dec 2026: the demo is public, so no career level shows on it; a school's own portal keeps them.
    import re
    monkeypatch.setenv("JOBCAST_COLLEGE_SAMPLE", "1")
    c = enter(make(one(open=["29-1141.00"]), sample=True))
    lv = re.compile(r'class="(?:lv|num) t?-?c?-?(?:low|mid|high)"|Level \d|level \d|\d+<small> of 10')
    for path in ("/school/sample", "/school/sample/counselors", "/school/sample/13-2011.00", "/school/sample/23-1011.00",
                 "/college/sample", "/college/sample/13-2011.00", "/college/sample/23-1011.00"):
        h = text(c, path)
        assert not lv.search(h), (path, lv.findall(h)[:3])
        assert "?" in h, path
    real = text(c, "/school/north") + text(c, "/school/north/13-2011.00")
    assert re.search(r"Level \d|\d+<small> of 10", real)


def test_trials_open_only_with_their_link_and_show_their_own_country(make, monkeypatch):
    import hashlib
    for t in schools.TRIALS.values():
        monkeypatch.setitem(t, "code_sha", hashlib.sha256(b"testcode2222").hexdigest())
    app = make(trials=True)
    for slug, sign, other in (("trial-canada", "C$", "\u00a3"), ("trial-uk", "\u00a3", "C$"), ("trial-us", "$", "C$")):
        c = app.test_client()
        base = "/school/" + slug
        for u in (base, base + "?code=wrong", base + "/13-2011.00", base + "/counselors"):
            assert "private link we sent" in text(c, u), u
        assert c.get(base + "/find?q=nurse", headers=UA).status_code == 403
        assert c.get(base + "?code=testcode2222", headers=UA).status_code == 303
        for u in ("", "/13-2011.00", "/29-1141.00", "/47-2111.00", "/11-1031.00", "/counselors", "/about", "?q=nurse"):
            h = text(c, base + u)
            assert other not in h, (slug, u)
            if slug != "trial-us":
                assert "Bureau of Labor" not in h and "Median pay, US" not in h and "US jobs, 2025" not in h, (slug, u)
        assert "Private trial" in text(c, base) and sign in text(c, base + "/13-2011.00")
    assert "Toronto region" in text(enter_trial(app, "trial-canada"), "/school/trial-canada/13-2011.00")


def enter_trial(app, slug):
    c = app.test_client()
    assert c.get(f"/school/{slug}?code=testcode2222", headers=UA).status_code == 303
    return c


def test_canadian_and_uk_figures_match_the_official_files():
    from server import nations
    root = Path(__file__).resolve().parents[1] / "data"
    ca = json.loads((root / "overlays" / "ca_wages.json").read_text(encoding="utf-8"))
    cops = json.loads((root / "sources" / "ca" / "cops_2026_2035.json").read_text(encoding="utf-8"))
    assert ca["soc_jobs"]["13-2011.00"]["jobs"] == cops["11100"]["jobs"] == 246500 and cops["11100"]["growth_pct"] == 5.7
    uk = json.loads((root / "overlays" / "uk_wages.json").read_text(encoding="utf-8"))
    aps = json.loads((root / "sources" / "uk" / "aps_soc2020_2026.json").read_text(encoding="utf-8"))
    assert uk["soc_jobs"]["13-2011"]["jobs"] == aps["2421"]["jobs"] and "13-2011" not in uk["soc_older"] and "27-1012" in uk["soc_older"]
    assert nations.schooling({"teer": "2"})[0].startswith("College diploma") and nations.schooling(None) == ("Not published", None)
