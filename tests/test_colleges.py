import json
import re
from datetime import timedelta
from pathlib import Path

import pytest

from server import colleges, create_app

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/130"}
KEY = "test-key"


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

    def _make(listed=None, sample=False):
        monkeypatch.setenv("JOBCAST_COLLEGES", listed if isinstance(listed, str) else json.dumps(listed or {}))
        monkeypatch.setenv("JOBCAST_COLLEGE_SAMPLE", "1" if sample else "")
        app = create_app()
        app.config.update(TESTING=True)
        return app
    return _make


def one(**kw):
    return {"north": {"name": "North College", "ends": "2099-06-30", **kw}}


def test_off_unless_listed(make):
    c = make().test_client()
    assert c.get("/college/sample").status_code == 404
    assert c.get("/college/north").status_code == 404


def test_sample_says_it_is_made_up(make):
    h = make(sample=True).test_client().get("/college/sample", headers=UA).get_data(as_text=True)
    assert "made-up college" in h
    assert "made-up college" not in make(one()).test_client().get("/college/north", headers=UA).get_data(as_text=True)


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
    h = make(one(name="<script>x</script>")).test_client().get("/college/north", headers=UA).get_data(as_text=True)
    assert "<script>x</script>" not in h


def test_no_sale_tracking_or_outside_files(make):
    c = make(one()).test_client()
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
    c = make({"last": {"name": "Last Day", "ends": t.isoformat()}, "gone": {"name": "Gone", "ends": (t - timedelta(days=1)).isoformat()}}).test_client()
    assert "Type a career" in c.get("/college/last", headers=UA).get_data(as_text=True)
    for u in ("/college/gone", "/college/gone/49-2011.00"):
        r = c.get(u, headers=UA)
        assert "This page has closed" in r.get_data(as_text=True) and "Set-Cookie" not in r.headers


def test_search(make):
    c = make(one()).test_client()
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
    app = make({**one(), "south": {"name": "South", "ends": "2099-01-01"}})
    for i in range(6):
        c = app.test_client()
        c.get("/college/north", headers=UA)
        c.get("/college/north/29-1141.00", headers=UA)
        c.get("/college/north/29-1141.00", headers=UA)
        if i < 2:
            c.get("/college/north/49-2011.00", headers=UA)
    app.test_client().get("/college/north", headers={"User-Agent": "Googlebot/2.1"})
    c = app.test_client()
    assert c.get("/admin/colleges.json").status_code == 404
    assert c.get("/admin/colleges.json", headers={"X-JobBreak-Key": "wrong"}).status_code == 404
    north, south = c.get("/admin/colleges.json", headers={"X-JobBreak-Key": KEY}).get_json()["colleges"]
    assert north["visitors"] == north["looked_at_a_career"] == 6
    assert north["careers"] == [{"title": "Registered Nurses", "visitors": 6}]
    assert north["careers_seen_by_fewer_than_5"] == 1 and south["visitors"] == 0


def test_cookie_is_random_and_kept_to_the_college_pages(make):
    r = make(one()).test_client().get("/college/north", headers=UA)
    ck = r.headers["Set-Cookie"]
    assert re.match(r"jb_cv=[0-9a-f]{32};", ck) and "Path=/college" in ck and "HttpOnly" in ck and "SameSite=Lax" in ck


def test_page_survives_a_broken_count(make, monkeypatch):
    import sqlite3
    app = make(one())
    monkeypatch.setattr(colleges, "_conn", lambda: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    assert app.test_client().get("/college/north", headers=UA).status_code == 200
