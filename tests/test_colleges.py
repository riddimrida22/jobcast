import json
import re
import time
from datetime import timedelta
from pathlib import Path

import pytest

from server import colleges, create_app

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/130"}
KEY = "test-key"
MAIL = "jo.lee@north.example.edu"


@pytest.fixture(autouse=True)
def live_data(monkeypatch):
    """The data the live site uses, not the small fixture."""
    monkeypatch.setenv("JOBCAST_SNAPSHOT", str(Path(__file__).resolve().parents[1] / "data" / "demo" / "snapshot.json"))


@pytest.fixture
def engine(live_data):
    from riskcore import load_default_engine
    return load_default_engine()


@pytest.fixture
def make(monkeypatch, tmp_path):
    """make(listed=..., sample=...) gives a test client with its own empty data folder."""
    import server.datadir as dd
    monkeypatch.setattr(dd, "data_dir", lambda: tmp_path)
    monkeypatch.setenv("JOBCAST_ADMIN_KEY", KEY)
    monkeypatch.setenv("JOBCAST_SECRET", "a-secret-for-tests")

    real = colleges.TRIAL

    def _make(listed=None, sample=False, trials=False):
        monkeypatch.setattr(colleges, "TRIAL", real if trials else {})
        monkeypatch.setenv("JOBCAST_COLLEGES", listed if isinstance(listed, str) else json.dumps(listed or {}))
        monkeypatch.setenv("JOBCAST_COLLEGE_SAMPLE", "1" if sample else "")
        app = create_app()
        app.config.update(TESTING=True)
        return app
    return _make


def one(**kw):
    return {"north": {"name": "North College", "ends": "2099-06-30", "domains": ["north.example.edu"], **kw}}


def enter(app, *slugs):
    """A visitor who has signed in with a code."""
    c = app.test_client()
    for slug in slugs or ("north",):
        code = colleges.make_code(app.secret_key, slug, MAIL, time.time())
        assert c.post("/college/" + slug, data={"email": MAIL, "code": code}, headers=UA).status_code == 303
    return c


@pytest.fixture
def outbox(monkeypatch):
    """Emails are caught here. Nothing is sent."""
    from server import emailer
    box = []
    monkeypatch.setattr(emailer, "configured", lambda: True)
    monkeypatch.setattr(emailer, "send", lambda to, subject, text, **kw: (box.append((to, subject, text)), (True, ""))[1])
    return box


def test_sign_in(make, outbox):
    app = make(one())
    c = app.test_client()
    for u in ("/college/north", "/college/north/29-1141.00", "/college/north?q=nurse"):
        r = c.get(u, headers=UA)
        h = r.get_data(as_text=True)
        assert r.status_code == 200 and "Your college email" in h and "@north.example.edu" in h and "Registered Nurses" not in h and "Set-Cookie" not in r.headers
    h = c.post("/college/north", data={"email": " Jo.Lee@North.example.edu "}).get_data(as_text=True)
    assert "We sent a code to" in h and len(outbox) == 1 and outbox[0][0] == MAIL
    code = re.search(r"Your code is ([A-Z2-9]{4}-[A-Z2-9]{4})\n", outbox[0][2]).group(1)
    assert code not in h and code.replace("-", "") not in h
    r = c.post("/college/north", data={"email": MAIL, "code": "AAAA-AAAA"})
    assert r.status_code == 403 and "Set-Cookie" not in r.headers
    r = c.post("/college/north", data={"email": MAIL, "code": code.lower().replace("-", " ")})
    ck = r.headers["Set-Cookie"]
    assert r.status_code == 303 and re.match(r"jb_college=[0-9a-f]{32};", ck) and "Path=/college/north" in ck and "HttpOnly" in ck
    assert "Type a career" in c.get("/college/north", headers=UA).get_data(as_text=True)
    other = "sam@north.example.edu"
    ck2 = app.test_client().post("/college/north", data={"email": other, "code": colleges.make_code(app.secret_key, "north", other, time.time())}).headers["Set-Cookie"]
    assert ck2.split(";")[0] == ck.split(";")[0]                                 # the same for everyone, so not linked to an address


def test_only_the_colleges_own_addresses_get_a_code(make, outbox):
    c = make(one()).test_client()
    for bad in ("", "jo", "jo@gmail.com", "jo@evil-north.example.edu", "jo@x.north.example.edu", "jo@north.example.edu.evil.org", "jo@evil.org,a@north.example.edu",
                "jo@evil.org\nBcc: a@north.example.edu", "a@evil.org@north.example.edu", "<b>@north.example.edu"):
        r = c.post("/college/north", data={"email": bad})
        assert r.status_code == 400 and "Please use your North College email" in r.get_data(as_text=True), bad
    assert not outbox


def test_code_belongs_to_one_address_one_college_and_half_an_hour():
    ok, t = colleges.right_code, 1_800_000.0
    code = colleges.make_code("s", "north", MAIL, t)
    assert ok("s", "north", MAIL, code, t) and ok("s", "north", MAIL, code, t + 1800)
    assert not ok("s", "north", MAIL, code, t + 3600) and not ok("s", "south", MAIL, code, t)
    assert not ok("s", "north", "sam@north.example.edu", code, t) and not ok("other", "north", MAIL, code, t)
    assert not ok("s", "north", MAIL, "", t) and not ok("s", "north", MAIL, "\u00e9" * 8, t)


def test_the_form_cannot_fill_an_inbox(make, outbox):
    c = make(one()).test_client()
    got = [c.post("/college/north", data={"email": MAIL}).status_code for _ in range(7)]
    assert got == [200] * 4 + [429] * 3 and len(outbox) == 4
    assert c.post("/college/north", data={"email": "sam@north.example.edu"}).status_code == 200
    lim = colleges.Limit(each=4, whole=10)
    assert sum(lim.ok("north", str(i), 0) for i in range(30)) == 10 and lim.ok("south", "a", 0) and lim.ok("north", "a", 3601)


def test_says_so_when_the_email_cannot_go(make, monkeypatch):
    from server import emailer
    c = make(one()).test_client()
    monkeypatch.setattr(emailer, "configured", lambda: False)
    r = c.post("/college/north", data={"email": MAIL})
    assert r.status_code == 502 and "We could not send the email" in r.get_data(as_text=True)


def test_no_address_is_stored(make, outbox, tmp_path, capfd):
    app = make(one())
    c = app.test_client()
    c.post("/college/north", data={"email": MAIL}, headers=UA)
    enter(app).get("/college/north/29-1141.00", headers=UA)
    assert (tmp_path / "colleges.db").exists()
    for f in tmp_path.iterdir():
        assert b"jo.lee" not in f.read_bytes().lower(), f.name
    out = capfd.readouterr()
    assert "jo.lee" not in (out.out + out.err).lower()


def test_no_real_college_without_its_addresses_or_the_sites_secret(make, monkeypatch):
    for bad in ([], None, "north.example.edu", ["gmail.com"], ["north.example.edu", "outlook.com"], ["*"], ["edu"]):
        assert make(one(domains=bad)).extensions["jb_colleges"] == {}, bad
    assert make(one(domains=[], sample=True, open=["29-1141.00"])).extensions["jb_colleges"] == {}
    listed = one()
    assert set(make(listed).extensions["jb_colleges"]) == {"north"}
    monkeypatch.delenv("JOBCAST_SECRET")
    assert create_app().extensions["jb_colleges"] == {}


def test_off_unless_listed(make):
    c = make().test_client()
    assert c.get("/college/sample").status_code == 404
    assert c.get("/college/north").status_code == 404


def test_sample_says_it_is_made_up(make):
    h = make(sample=True).test_client().get("/college/sample", headers=UA).get_data(as_text=True)
    assert "made-up college" in h
    assert "made-up college" not in enter(make(one())).get("/college/north", headers=UA).get_data(as_text=True)


def test_bad_settings_leave_the_page_out(make):
    assert make("not json").test_client().get("/").status_code == 200
    bad = {"a1": {"name": "No date"}, "b1": {"name": "", "ends": "2099-01-01"}, "Bad Slug": {"name": "x", "ends": "2099-01-01"}, "c1": None,
           "d1": {"name": "Bad date", "ends": "soon"}, **one()}
    assert set(make(bad).extensions["jb_colleges"]) == {"north"}


def test_color_must_keep_white_text_readable(make):
    get = lambda color: make(one(color=color)).extensions["jb_colleges"]["north"]["color"]
    assert get("#7a1020") == "#7a1020"
    assert get("#ffee00") == colleges.COLOR
    assert get("red;}") == colleges.COLOR


def test_college_name_is_escaped(make):
    h = enter(make(one(name="<script>x</script>"))).get("/college/north", headers=UA).get_data(as_text=True)
    assert "<script>x</script>" not in h


def test_no_sale_tracking_or_outside_files(make):
    c = enter(make(one()))
    for u in ("/college/north", "/college/north/49-2011.00", "/college/north/15-1252.00"):
        r = c.get(u, headers=UA)
        h = r.get_data(as_text=True)
        assert r.status_code == 200 and "noindex" in r.headers["X-Robots-Tag"]
        for word in ("tiktok", "fbq(", "gtag", "stripe", "checkout", "$0.99", "$4.99", "coupon", "googleapis", 'type="email"'):
            assert word not in h.lower(), (u, word)
        assert not re.search(r'(src|rel="stylesheet" href)="https?://', h)


def test_footer_pages_load_no_ad_tag_but_the_public_site_is_unchanged(make):
    c = make(one()).test_client()
    for u in ("/privacy", "/terms", "/methodology"):
        assert "analytics.tiktok.com" in c.get(u).get_data(as_text=True)
        assert "analytics.tiktok.com" not in c.get(u + "?from=college").get_data(as_text=True)
        assert f'href="{u}?from=college"' in c.get("/college/north", headers=UA).get_data(as_text=True)


def test_closes_the_day_after_the_last_day(make):
    t = colleges.today()
    d = {"domains": ["north.example.edu"]}
    c = enter(make({"last": {"name": "Last Day", "ends": t.isoformat(), **d}, "gone": {"name": "Gone", "ends": (t - timedelta(days=1)).isoformat(), **d}}), "last")
    assert "Type a career" in c.get("/college/last", headers=UA).get_data(as_text=True)
    for u in ("/college/gone", "/college/gone/49-2011.00"):
        r = c.get(u, headers=UA)
        assert "This page has closed" in r.get_data(as_text=True) and "Set-Cookie" not in r.headers


def test_search(make):
    c = enter(make(one()))
    assert "Careers that match" in c.get("/college/north?q=nurse", headers=UA).get_data(as_text=True)
    assert "No career matches" in c.get("/college/north?q=zzzqqq", headers=UA).get_data(as_text=True)
    assert c.get("/college/north?q=Registered+Nurses").headers["Location"].endswith("/college/north/29-1141.00")
    assert c.get("/college/north/99-9999.99").headers["Location"].endswith("/college/north")
    assert "<b>x" not in c.get("/college/north?q=<b>x", headers=UA).get_data(as_text=True)


def test_levels_match_the_site_and_unfirm_ones_are_ranges(engine):
    k = colleges.Careers(engine)
    for o in engine.snapshot.all_occupations():
        low, high = k.level(o)
        own = engine.resilience_level(engine.display_exposure(o))
        assert 1 <= low <= own <= high <= 10
        assert colleges.incomplete(o) or low == high
    assert k.level(engine.snapshot.occupation("15-1252.00")) == (1, 5)


def test_every_career_page_and_every_safer_career(engine):
    k, pages, missing = colleges.Careers(engine), 0, []
    for o in engine.snapshot.all_occupations():
        r = k.career(o["soc"])
        if not r:
            missing.append(o["soc"])
            continue
        pages += 1
        for m in r["moves"]:
            t = engine.snapshot.occupation(m["soc"])
            assert r["firm"] and not colleges.incomplete(t)
            assert m["level"] == k.level(t)[0] > r["low"] and m["growth"] >= 0 and m["k"] >= 3
            if o["soc"] not in colleges.PICKED:
                assert m["level"] >= r["low"] + 2 and (not r["pay"] or m["pay"] >= 0.9 * r["pay"])
    assert pages > 900 and not missing, missing[:20]


def test_hand_picked_careers_still_pass(engine):
    k = colleges.Careers(engine)
    for soc, want in colleges.PICKED.items():
        r = k.career(soc)
        assert r, soc
        if r["look"]:
            assert [m["soc"] for m in r["moves"]] == want, soc


def test_counts_are_totals_and_small_groups_are_hidden(make):
    app = make({**one(), "south": {"name": "South", "ends": "2099-01-01", "domains": ["south.example.edu"]}})
    for i in range(6):
        c = enter(app)
        c.get("/college/north", headers=UA)
        c.get("/college/north/29-1141.00", headers=UA)
        c.get("/college/north/29-1141.00", headers=UA)
        if i < 2:
            c.get("/college/north/49-2011.00", headers=UA)
    enter(app).get("/college/north", headers={"User-Agent": "Googlebot/2.1"})
    app.test_client().get("/college/north", headers=UA)                          # looked at the sign-in page only: not counted
    c = app.test_client()
    assert c.get("/admin/colleges.json").status_code == 404
    assert c.get("/admin/colleges.json", headers={"X-JobBreak-Key": "wrong"}).status_code == 404
    north, south = c.get("/admin/colleges.json", headers={"X-JobBreak-Key": KEY}).get_json()["colleges"]
    assert north["visitors"] == north["looked_at_a_career"] == 6
    assert north["careers"] == [{"title": "Registered Nurses", "visitors": 6}]
    assert north["careers_seen_by_fewer_than_5"] == 1 and south["visitors"] == 0


def test_cookie_is_random_and_kept_to_the_college_pages(make):
    r = enter(make(one())).get("/college/north", headers=UA)
    ck = r.headers["Set-Cookie"]
    assert re.match(r"jb_cv=[0-9a-f]{32};", ck) and "Path=/college" in ck and "HttpOnly" in ck and "SameSite=Lax" in ck


def test_page_survives_a_broken_count(make, monkeypatch):
    import sqlite3
    app = make(one())
    monkeypatch.setattr(colleges, "_conn", lambda: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    r = enter(app).get("/college/north", headers=UA)
    assert r.status_code == 200 and "Type a career" in r.get_data(as_text=True)


def test_trial_opens_only_with_its_link(make, monkeypatch):
    import hashlib
    monkeypatch.setitem(colleges.TRIAL["trial"], "code_sha", hashlib.sha256(b"testcode2222").hexdigest())
    c = make(trials=True).test_client()
    for u in ("/college/trial", "/college/trial?code=wrong", "/college/trial?code=", "/college/trial/13-2011.00"):
        h = c.get(u, headers=UA).get_data(as_text=True)
        assert "private link we sent" in h and "Type a career" not in h, u
    r = c.get("/college/trial?code=testcode2222", headers=UA)
    assert r.status_code == 303 and r.headers["Location"].endswith("/college/trial") and "testcode" not in r.headers["Set-Cookie"]
    h = c.get("/college/trial/11-1021.00", headers=UA).get_data(as_text=True)
    assert "Private trial" in h and "of 10</small>" in h and "?<small> of 10" not in h
    assert "Private trial" not in c.get("/college/sample", headers=UA).get_data(as_text=True)
