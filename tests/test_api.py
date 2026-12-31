import pytest


def test_health(client):
    r = client.get("/v1/health")
    assert r.status_code == 200
    data = r.get_json()
    assert data["app"] == "jobcast"
    assert data["licensed"] is False


def test_suggest(client):
    r = client.get("/v1/suggest?q=nurse")
    assert r.status_code == 200
    titles = [s["title"] for s in r.get_json()["suggestions"]]
    assert any("Nurse" in t for t in titles)


def test_api_assess_ok(client):
    r = client.post("/v1/assess", json={"title": "software developer", "zip": "10001"})
    assert r.status_code == 200
    assert r.get_json()["ok"] is True


def test_api_assess_unknown(client):
    r = client.post("/v1/assess", json={"title": "wizard"})
    assert r.status_code == 404
    assert r.get_json()["error"] == "occupation_not_found"


def test_api_whatif_deltas(client):
    r = client.post("/v1/whatif", json={"profile": {"title": "nurse", "age": 55},
                                        "overrides": {"age": 35}})
    data = r.get_json()
    assert data["ok"] is True
    assert "deltas" in data


def test_plan_free_by_default(client):
    r = client.post("/v1/plan", json={"title": "data entry"})
    assert r.get_json()["options_count"] == 0


def test_home_page(client):
    r = client.get("/")
    assert r.status_code == 200
    # Assert on a stable structural hook (the landing "type your job" input) rather than
    # headline copy, which gets tuned often and left this test stale before.
    assert b'id="lp-q"' in r.data


def test_ticker_signals_shape():
    # The landing "RIGHT NOW" HUD strip is driven by curated, dated signals. Each item must
    # carry the three fields the template renders, and the strip must declare an updated date.
    from server import ticker
    sig = ticker.signals()
    assert sig["as_of"]
    assert sig["items"], "ticker must have at least one signal"
    for it in sig["items"]:
        assert it["kind"] and it["text"] and it["source"]


def test_home_has_no_ticker(client):
    # Locked funnel (docs/FUNNEL-SPEC.md, 29 Nov): the streaming ticker was removed from screen 2.
    r = client.get("/")
    assert b'class="hud-strip"' not in r.data


def test_home_scores_consistent_with_engine(client):
    # Regression: the "careers more at risk" ticker used max(ai, robo) while the Jane worked
    # example used the v2 calibrated blend, so one job showed two different numbers on one page.
    # Every headline score must now come from engine.combined_exposure, and the page must show it.
    import re
    from riskcore import load_default_engine
    from server import _build_jane, JANE_TITLE
    e = load_default_engine()
    html = client.get("/").get_data(as_text=True)
    jane = _build_jane(e)
    if jane is None:
        return  # role not in this snapshot; nothing to assert
    occ = e.snapshot.match_title(JANE_TITLE)
    # Headline is the DISPLAY rescale (percentile), consistent with every other surface.
    assert jane["from_score"] == round(e.display_exposure(occ))      # one consistent number
    assert jane["to_score"] < jane["from_score"]                    # the move is genuinely safer
    # The Jane button left the landing (BB funnel, 29 Nov); any Level the page still shows for her
    # (the demo card) must match the engine.
    for m in re.finditer(r"Jane[^<]{0,40}Level (\d+)/10", html):
        assert int(m.group(1)) == jane["from_level"]


def test_jane_payoff_is_safer_and_not_poorer():
    # The flagship worked example must tell a clean 'doom -> safer AND not-poorer' story on the
    # real (demo) snapshot: a high-risk role with a reachable move to a safer, no-pay-cut career
    # and a sensible hero skill. (The dev fixture is too sparse to carry pay on adjacency, so this
    # guards the business properties on the shipped data.)
    import os
    from pathlib import Path
    demo = Path(__file__).resolve().parents[1] / "data" / "demo" / "snapshot.json"
    if not demo.exists():
        import pytest
        pytest.skip("demo snapshot not present")
    prev = os.environ.get("JOBCAST_SNAPSHOT")
    os.environ["JOBCAST_SNAPSHOT"] = str(demo)
    try:
        from riskcore import load_default_engine
        from server import _build_jane
        j = _build_jane(load_default_engine())
    finally:
        if prev is None:
            os.environ.pop("JOBCAST_SNAPSHOT", None)
        else:
            os.environ["JOBCAST_SNAPSHOT"] = prev
    assert j is not None
    assert j["from_score"] >= 50                 # dramatic enough for the flagship
    assert j["to_score"] < j["from_score"]       # genuinely safer
    assert j["to_pay"] >= j["from_pay"]          # not a pay cut
    assert j["hero_skill"]                        # a real, sensible transferable skill


def test_assess_page_renders_result(client):
    r = client.post("/assess", data={"title": "Registered Nurses", "zip": "10001"})
    assert r.status_code == 200
    assert b"Registered Nurses" in r.data
    assert b"What Is Driving My Result" in r.data


def test_browse_and_occupation_pages(client):
    assert client.get("/jobs").status_code == 200
    assert client.get("/jobs/43-9021").status_code == 200
    assert client.get("/methodology").status_code == 200


def test_green_endpoint_returns_targets(client):
    # Billing is unconfigured in tests, so the paid gate is open (preview behaviour).
    r = client.post("/v1/green", json={"title": "data entry",
                                       "skills": ["verify records", "customer service"]})
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert "your_exposure" in d and "currency" in d
    for t in d.get("targets", []):
        assert t["max_exposure"] < t["your_exposure"]


def test_progressive_profiling_fields_sharpen_result(client):
    """The post-pay 'Sharpen your result' UI re-posts to /v1/assess with the skipped fields and
    redraws from the response, so each field must measurably change the assessment."""
    base = client.post("/v1/assess", json={"title": "Data Entry Keyers"}).get_json()
    assert base["ok"] is True

    # ZIP -> a metro, with local pay and demand (replaces the national averages).
    loc = client.post("/v1/assess", json={"title": "Data Entry Keyers", "zip_code": "10001"}).get_json()
    assert loc["location"]["metro"] != base["location"]["metro"]
    assert loc["wages"]["occupation_median_wage"]

    # Experience -> the seniority shift eases exposure (headline score drops, never rises).
    exp = client.post("/v1/assess",
                      json={"title": "Data Entry Keyers", "experience_years": 25}).get_json()
    assert exp["base_exposure"] < base["base_exposure"]

    # Age -> a concrete count of remaining working years for the timeline.
    age = client.post("/v1/assess", json={"title": "Data Entry Keyers", "age": 40}).get_json()
    assert age["timeline"]["remaining_working_years"] is not None


def test_green_endpoint_requires_title(client):
    r = client.post("/v1/green", json={"skills": ["x"]})
    assert r.status_code == 400
    assert r.get_json()["error"] == "missing_title"


def test_green_endpoint_accepts_comma_skills(client):
    r = client.post("/v1/green", json={"title": "data entry", "skills": "verify records, reports"})
    assert r.status_code == 200
    assert r.get_json()["ok"] is True


# --- Referral codes are name-forward micro-ads: the app name + the url ride along ---

def test_brand_code_is_name_forward_and_valid():
    from server import referrals
    seen = set()
    for _ in range(50):
        code = referrals._new_brand_code()
        assert code.startswith("JOBBREAK")       # the app name leads -> every share advertises it
        assert referrals.valid_code(code)         # <=16 alphanumeric -> Stripe can mirror it
        assert len(code) <= 16
        seen.add(code)
    assert len(seen) > 45                          # effectively unique


def test_share_url_and_text_carry_name_and_url():
    from server import referrals
    code = "JOBBREAK1A2B3C"
    assert referrals.share_url(code) == "https://getjobbreak.com/?c=JOBBREAK1A2B3C"
    text = referrals.share_text(code)
    assert "getjobbreak.com" in text and code in text and "JobBreak" in text  # never a bare code
    # an invalid code falls back to the base url, never a broken link
    assert referrals.share_url("bad code!") == referrals.SHARE_BASE


def test_c_param_sets_referral_cookie(client):
    r = client.get("/?c=JOBBREAK1A2B3C")
    cookies = r.headers.getlist("Set-Cookie")
    assert any("jb_ref=JOBBREAK1A2B3C" in c for c in cookies)


# --- Launch coupon: the universal JOBBREAK awareness code (the name IS the code) ---

def test_create_promo_code_public_code(monkeypatch):
    from server import payments
    calls = {}

    class FakeStripe:
        class Coupon:
            @staticmethod
            def create(**kw):
                calls["coupon"] = kw
                return type("C", (), {"id": "co_1"})

        class PromotionCode:
            @staticmethod
            def create(**kw):
                calls["promo"] = kw
                return {"code": kw["code"]}

    monkeypatch.setattr(payments, "_client", lambda: FakeStripe)
    code, err = payments.create_promo_code(40, code="JOBBREAK", max_redemptions=None)
    assert err is None and code == "JOBBREAK"
    assert calls["coupon"]["percent_off"] == 40
    assert "max_redemptions" not in calls["promo"]   # unlimited for the public awareness code


def test_ensure_launch_code_idempotent(monkeypatch):
    from server import payments

    class FakeStripe:
        class PromotionCode:
            @staticmethod
            def list(**kw):
                return {"data": [{"code": "JOBBREAK"}]}

    monkeypatch.setattr(payments, "_client", lambda: FakeStripe)
    code, err = payments.ensure_launch_code()
    assert code == "JOBBREAK" and err is None


def test_ensure_launch_code_route_requires_key(client):
    assert client.get("/admin/ensure-launch-code").status_code == 404


# --- Refer-5 reward upgrade: money back + a free year ---

def test_referral_own_session_roundtrip(tmp_path, monkeypatch):
    from server import referrals
    monkeypatch.setattr(referrals, "_db_path", lambda: tmp_path / "ref.db")
    referrals.record_purchase("maya@example.com", "cs_test_123")
    code = referrals.code_for_email("maya@example.com")
    assert code and referrals.own_session_for(code) == "cs_test_123"
    # set-once: a later purchase must NOT overwrite the unlock we'd refund
    referrals.record_purchase("maya@example.com", "cs_test_999")
    assert referrals.own_session_for(code) == "cs_test_123"


def test_create_free_year_code(monkeypatch):
    from server import payments
    calls = {}

    class FakeStripe:
        class Coupon:
            @staticmethod
            def create(**kw):
                calls["coupon"] = kw
                return type("C", (), {"id": "co_1"})

        class PromotionCode:
            @staticmethod
            def create(**kw):
                calls["promo"] = kw
                return {"code": kw["code"]}

    monkeypatch.setattr(payments, "_client", lambda: FakeStripe)
    code, err = payments.create_free_year_code()
    assert err is None and code
    assert calls["coupon"]["percent_off"] == 100
    assert calls["coupon"]["duration"] == "repeating"
    assert calls["coupon"]["duration_in_months"] == 12
    assert calls["promo"]["max_redemptions"] == 1


# --- Free for students: a .edu gate closed to non-students ---

def test_student_eligibility():
    from server import student
    assert student.eligible("maya@mit.edu")[0] is True
    assert student.eligible("maya@gmail.com") == (False, "need_edu")
    assert student.eligible("")[0] is False


def test_student_verify_flow(tmp_path, monkeypatch):
    from server import student
    monkeypatch.setattr(student, "_db_path", lambda: tmp_path / "s.db")
    code = student.request_code("maya@school.edu")
    assert code and len(code) == 6
    assert student.verify("maya@school.edu", "nope") is False    # wrong code
    assert student.verify("maya@school.edu", code) is True       # correct -> granted
    assert student.verify("maya@school.edu", code) is False      # one-shot, can't reuse
    assert student.request_code("maya@school.edu") is None       # one free unlock per email


def test_students_free_page(client):
    assert client.get("/students/free").status_code == 200


def test_students_free_rejects_non_edu(client):
    r = client.post("/students/free/request", data={"email": "a@gmail.com"})
    assert r.status_code == 200           # re-renders with an error, grants nothing


def _soc_for(client, title):
    j = client.post("/v1/assess", json={"title": title}).get_json()
    return (j.get("occupation") or {}).get("soc") if j and j.get("ok") else None


def test_paywall_is_per_job(client, monkeypatch):
    """A one-time purchase unlocks only the job it bought; a new job needs a new payment.
    A subscription opens every job. (Protects cash flow.)"""
    monkeypatch.setattr("server.payments.configured", lambda: True)
    monkeypatch.setattr("server.payments.publishable_key", lambda: "pk_test_x")
    soc = _soc_for(client, "software developer")
    other = _soc_for(client, "lawyer")
    assert soc and other and soc != other

    def plan_with(updates):
        with client.session_transaction() as s:
            s.clear()
            s["jb_soc"] = soc
            s.update(updates)
        html = client.get("/plan").get_data(as_text=True)
        return ('data-paid="1"' in html), ('class="free-offer' in html)

    paid, offer = plan_with({})                              # free
    assert (not paid) and offer
    paid, offer = plan_with({"jb_jobs": {soc: "tier2"}})     # bought THIS job
    assert paid and (not offer)
    paid, offer = plan_with({"jb_jobs": {other: "tier2"}})   # bought a DIFFERENT job
    assert (not paid) and offer
    paid, offer = plan_with({"jb_sub": "tier2"})             # subscription
    assert paid and (not offer)


def test_paywall_greets_returning_buyer(client, monkeypatch):
    """A returning one-time buyer landing on a NEW job sees an honest acknowledgment of what
    they already unlocked, not an identical first-time wall (so the second charge never reads
    like a bait-and-switch, which would cost us referrals)."""
    monkeypatch.setattr("server.payments.configured", lambda: True)
    monkeypatch.setattr("server.payments.publishable_key", lambda: "pk_test_x")
    soc = _soc_for(client, "software developer")
    other = _soc_for(client, "lawyer")
    assert soc and other and soc != other

    def plan_html(updates):
        with client.session_transaction() as s:
            s.clear()
            s["jb_soc"] = soc
            s.update(updates)
        return client.get("/plan").get_data(as_text=True)

    assert "up-returning" not in plan_html({})                      # first-time visitor: no note
    html = plan_html({"jb_jobs": {other: "tier2"}})                 # already bought a DIFFERENT job
    assert "up-returning" in html and "already unlocked" in html.lower()


def test_battle_page(client):
    # Two real occupations render a head-to-head with both engine Levels; bad codes fall back to the picker.
    socs = []
    for q in ("nurse", "software developer"):
        s = client.get("/v1/suggest?q=" + q).get_json()["suggestions"]
        socs.append(s[0]["soc"])
    r = client.get("/battle?a=%s&b=%s" % tuple(socs))
    assert r.status_code == 200
    assert r.data.count(b'class="bt-card') == 2
    # BB 25 Dec 2026, "No free scores anywhere anymore": the battle names a winner but prints no level.
    import re
    body = r.data.decode("utf-8")
    assert "data-level=" not in body and "bt-num" not in body and "score is always free" not in body
    assert not re.search(r"Level \d", body.split('class="bt"')[1].split("<script")[0]) and "Safer from AI than" in body
    r2 = client.get("/battle?a=nope&b=nope")
    assert r2.status_code == 200
    assert b'class="bt-arena"' not in r2.data and b'id="bt-form"' in r2.data


def test_intro_offer_window():
    # The $0.99 intro runs through its end date (inclusive) and then switches itself off.
    import datetime as dt
    from server import payments as pay
    end = dt.date.fromisoformat(pay.INTRO_OFFER["ends"])
    assert pay.intro_active(end) is True
    assert pay.intro_active(end + dt.timedelta(days=1)) is False
    info = pay.offer_info()
    assert info["regular"] == "$4.99"
    assert info["price"] == ("$0.99" if info["active"] else "$4.99")


def test_paywall_preview_free_only(client, monkeypatch, engine):
    # Free visitors see a blurred preview of their own plan above the offer; paid (or no-Stripe)
    # views never render it, and the safer job's NAME never appears in it (only counts and Levels).
    from riskcore import Profile
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    paid_view = client.get("/jobs/" + soc)
    assert b'id="pk"' not in paid_view.data          # no Stripe configured -> treated as entitled
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    r = client.get("/jobs/" + soc)
    assert r.status_code == 200
    html = r.data.decode("utf-8")
    assert 'id="pk"' in html and "Hidden task in your plan" in html
    assert 'id="up-peek"' in html                      # the preview is cloned onto the price screen
    from server import payments as pay
    if pay.intro_active():                             # never "$4.99" alone above a $0.99 card
        assert "One-time $4.99, no subscription" not in html and "(normally $4.99)" in html
        assert "Unlock everything for $4.99" not in html
    seg = html[html.index('id="pk"'):html.index("</div>\n  <script>", html.index('id="pk"'))]
    occ = engine.snapshot.occupation(soc)
    g = engine.green_option(Profile(title=occ["title"]), n=1)
    for t in g.get("targets") or []:
        assert t["title"] not in seg


def test_field_drilldown(client):
    # Landing drill-down: the home page lists career fields; a field returns its job types.
    home = client.get("/").data.decode("utf-8")
    assert 'id="lpg-fields"' in home
    import re
    codes = re.findall(r'class="lpg-f" data-code="(\d+)"', home)
    assert codes
    d = client.get("/v1/field/" + codes[0]).get_json()
    assert d["ok"] and d["jobs"] and all("soc" in j and "title" in j for j in d["jobs"])
    assert client.get("/v1/field/zz").status_code == 404


def test_admin_stats_funnel(client, monkeypatch):
    # The stats page lists every funnel event (no top-20 cut-off) and a funnel summary.
    monkeypatch.setenv("JOBCAST_ADMIN_KEY", "test-admin-key")
    client.post("/v1/ev", json={"e": "shock_view"})
    r = client.get("/admin/stats?key=test-admin-key&days=7")
    assert r.status_code == 200
    assert b"Funnel (unique visitors)" in r.data and b"All funnel events" in r.data


def test_public_pages_show_no_visitor_counts(client):
    # 31 Dec 2026: "N people checked this job" and "Most checked today" were counting automated programs.
    from server import analytics_store as an
    soc = client.get("/v1/suggest?q=nurse").get_json()["suggestions"][0]["soc"]
    for _ in range(5):
        assert client.post("/v1/seen", json={"soc": soc}).status_code == 204
    assert client.post("/v1/seen", json={"soc": "nope"}).status_code == 204
    assert any(j["soc"] == soc and j["n"] >= 5 for j in an.top_jobs(days=1, limit=500))   # still kept for the owner
    html = client.get("/jobs/" + soc).get_data(as_text=True)
    assert "checked this job" not in html and "Most checked" not in html
    assert client.get("/v1/recent").status_code == 404


def test_people_are_visitors_who_touched_the_page(client):
    # A program that opens pages sends the funnel events but never the 'human' one.
    import time
    from server import analytics_store as an
    count = lambda name: sum(r["visitors"] for r in an.daily(1)["people"] if r["name"] == name)    # noqa: E731
    before, people, steps = an.summary(7)["today"], count("human"), count("s3_view")
    now = int(time.time())
    import uuid
    me = uuid.uuid4().hex[:12]                     # the local store keeps earlier runs
    for v in (me + "1", me + "2", me + "3", me):
        an.record("/jobs/x", "www.google.com", v, ts=now)
        an.record("/_ev/s3_view", "", v, ts=now)
    an.record("/_ev/human", "", me, ts=now)
    an.record("/_ev/human", "", me, ts=now)
    after = an.summary(7)
    assert after["today"]["visitors"] == before["visitors"] + 4
    assert after["today"]["people"] == before["people"] + 1
    assert count("human") == people + 1 and count("s3_view") == steps + 1
    html = client.get("/").get_data(as_text=True)
    assert "window.jbEv('human')" in html and "e.isTrusted" in html


def test_in_app_browser_prompt(client, monkeypatch):
    # The price screen carries the hidden "open in Safari/Chrome to pay in one tap" prompt and the
    # ?pay=1 hand-off; checkout start is tagged by browser type so in-app stalls show in the funnel.
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    html = client.get("/jobs/" + soc).data.decode("utf-8")
    assert 'id="up-iab" hidden' in html and "x-safari-" in html and "package=com.android.chrome" in html
    assert "checkout_iab" in html and "iab_landed" in html
    r = client.get("/jobs/" + soc + "?pay=1")
    assert r.status_code == 200


def test_one_time_only_price_screen(client, monkeypatch):
    # BB, 29 Nov: no subscription offers anywhere a visitor buys; the pay box says it never renews.
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    html = client.get("/jobs/" + soc).data.decode("utf-8")
    plans = html.split('<div class="up-plans">')[1].split("</div>")[0]
    assert 'value="once"' in plans and 'value="yearly"' not in plans and 'value="monthly"' not in plans
    assert 'id="up-more-toggle"' not in html and "subOpts.hidden = false" not in html
    assert "/month" not in client.get("/help").data.decode("utf-8")


def test_simple_funnel(client, monkeypatch):
    # BB funnel (29 Nov): scare -> FOMO -> pay -> plan -> geek detail. Landing keeps the scare and the
    # job picker; game/news/Jane/free-student bar are off the path; the free preview teases only.
    home = client.get("/").data.decode("utf-8")
    assert 'id="jd-open"' not in home and 'class="freebar"' not in home
    assert 'href="/play"' not in client.get("/how").data.decode("utf-8")   # the game is off the site (27 Dec)
    assert "CEO of Anthropic" not in home and 'id="sk-go"' in home and "shock_auto" in home
    assert client.get("/play").status_code == 302 and client.get("/methodology").status_code == 200
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    paid = client.get("/jobs/" + soc).data.decode("utf-8")           # no Stripe -> paid view
    assert 'class="ubi-row"' not in paid
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    free = client.get("/jobs/" + soc).data.decode("utf-8")
    assert "Your safest task" not in free and 'class="ubi-row"' in free


def test_how_page(client):
    # The flashy "how we do it" page renders, cites only sources the engine really uses, and links
    # to the full technical note. Census and quarterly-report claims must not appear until used.
    html = client.get("/how").data.decode("utf-8")
    assert "Machine learning" in html and "cross-validation" in html and 'href="/methodology"' in html
    assert "O*NET" in html and "Bureau of Labor Statistics" in html
    # Census and SEC are named only because analysis/exploratory.json holds real results for them.
    import json, pathlib
    ex = json.loads((pathlib.Path(__file__).resolve().parents[1] / "analysis" / "exploratory.json").read_text(encoding="utf-8"))
    low = html.lower()
    if "census bureau" in low:
        assert ex.get("census", {}).get("n_matched_occupations", 0) > 100
    if "10-q" in low:
        assert ex.get("sec", {}).get("by_year")
    assert "gradient-boosted trees" in low and ex["machine_learning_cv"]["gradient_boosting"]["auc_decline"] > 0.5


def test_how_headcounts(client):
    # Headcount chart only from the 10-K text extract; every company shown has a real peak and latest.
    import json, pathlib
    ex = json.loads((pathlib.Path(__file__).resolve().parents[1] / "analysis" / "exploratory.json").read_text(encoding="utf-8"))
    html = client.get("/how").data.decode("utf-8")
    hc = ex.get("headcounts") or {}
    if hc.get("companies"):
        assert "Big-employer headcount" in html
        for x in hc["companies"]:
            assert x["peak"] >= x["latest"] > 0


def test_findings_flash_and_sources_footer(client, monkeypatch):
    # BB, 29 Nov: findings flash on screen (landing + free job page) and sources show at the bottom
    # of every page. Every finding carries a source and a link.
    import server
    home = client.get("/").data.decode("utf-8")
    assert 'id="ff-lp"' in home and "Challenger, Gray and Christmas" in home and 'class="src-foot"' in home
    for path in ("/how", "/methodology", "/help"):
        assert 'class="src-foot"' in client.get(path).data.decode("utf-8"), path
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    assert 'id="ff-job"' in client.get("/jobs/" + soc).data.decode("utf-8")
    fs = client.application.jinja_env.globals["findings"]()
    assert len(fs) >= 5 and all(f["src"] and f["url"] and f["big"] for f in fs)


def test_intro_always_on(client, monkeypatch):
    # Split test 1 ended 29 Nov: the red intro plays on every home visit for every visitor,
    # no group is assigned and no ab1_* events are sent; admin stats keeps the test table.
    home = client.get("/").data.decode("utf-8")
    assert "window.jbAB1 = null;" in home
    assert "window.jbAB1 === 'off'" not in home and "jb_shock" not in home
    assert 'id="shock"' in home
    monkeypatch.setenv("JOBCAST_ADMIN_KEY", "test-admin-key")
    r = client.get("/admin/stats?key=test-admin-key&days=7")
    assert r.status_code == 200 and b"Split test 1" in r.data and b"ended 29 Nov" in r.data


def test_intro_preview_link(client):
    """?intro=preview always plays the intro for the owner and sends no events (29 Nov)."""
    html = client.get("/?intro=preview").get_data(as_text=True)
    assert "intro=preview" in html and "window.jbPreview" in html
    assert "if (window.jbPreview) return;" in html


# ---- The locked funnel (docs/FUNNEL-SPEC.md, BB 29 Nov 2026). These tests ARE the spec: a change
# that breaks one is a change to the funnel and needs Bertrand's yes first. ----

def test_spec_screen2_job_picker(client):
    home = client.get("/").data.decode("utf-8")
    gate = home.split('id="gate-aud"')[1].split('/* Screen 2:')[0]
    assert 'class="s2-more" href="/how"' in gate                       # More info, top right
    assert 'id="ff-lp"' in gate                                         # the slideshow
    assert 'id="lp-q"' in gate                                          # type your job
    fields = gate.split('id="lpg-fields"')[1].split('id="lpg-others"')[0]
    n = fields.count('class="lpg-f" data-code=')
    assert 1 <= n <= 6 and 'id="lpg-other"' in fields                  # a few sections (6 on live data) + Other
    assert "{% set s2_main = ['43', '35', '41', '53', '29', '15'] %}" in open("server/templates/index.html", encoding="utf-8").read()
    for gone in ('class="hud', 'class="lp-quick"', 'id="first-in-line"', 'class="lp-small"', 'id="lc"'):
        assert gone not in home, gone
    assert 'class="gate-sub' not in gate
    assert "overflow:hidden" in home.split('/* Screen 2:')[1].split('</style>')[0]   # never scrolls


def test_spec_slideshow_ends_on_method(client):
    from server import create_app
    with client.application.test_request_context():
        fs = client.application.jinja_env.globals["findings"]()
    assert fs[-1]["kind"] == "method" and fs[-1]["url"] == "/how"
    assert all(f.get("src") and f.get("url") for f in fs)              # every slide carries its source
    assert len([f for f in fs if f.get("kind") != "method"]) >= 4       # the layoff news comes first


def test_spec_screen3_score_and_paywall(client, monkeypatch):
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    html = client.get("/jobs/" + soc).data.decode("utf-8")
    s3 = html.split('id="s3"')[1].split('<style>')[0]
    assert 'id="s3-num"' in s3                                          # the score
    assert 'class="s3-peek"' in s3                                      # a small glimpse
    assert 'id="s3-code"' in s3 and 'id="s3-code-apply"' in s3          # coupon, always shown
    assert 'id="s3-go"' in s3 and "no subscription" in s3               # price + Pay
    assert 'class="s3-more" href="/how"' in s3 and 'class="s3-src"' in html
    css = html.split('.s3 { position:fixed;')[1].split('}')[0]
    assert "overflow:hidden" in css                                      # never scrolls
    assert "window.jbPayNow" in html                                     # Pay opens the payment options
    assert "Cancel anytime" not in html


def test_spec_screen5_reward_then_tabs(client):
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    paid = client.get("/jobs/" + soc).data.decode("utf-8")              # no Stripe -> paid view
    assert 'id="s3"' not in paid
    assert '<div class="tabs" role="tablist" id="rx-tabs">' in paid     # tabs always visible
    if 'data-panel="p-strategy"' in paid:
        assert '<button class="tab active" data-panel="p-strategy">Your plan</button>' in paid
        assert paid.index('id="p-strategy"') < paid.index('<aside class="rrail">')   # reward before the rest
    assert 'id="md-btn"' not in paid
    assert "location.href = '/plan'" in open("server/templates/billing.html", encoding="utf-8").read()


def test_pay_form_tracking(client, monkeypatch):
    # 29 Nov: record whether Stripe's payment form loaded, failed or was closed, so "could not pay"
    # can be told apart from "chose not to pay"; the admin funnel shows the rows.
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    html = client.get("/jobs/" + soc).data.decode("utf-8")
    for ev in ("pay_form_ready", "pay_form_fail", "pay_form_slow", "pay_form_close"):
        assert ev in html, ev
    monkeypatch.setenv("JOBCAST_ADMIN_KEY", "test-admin-key")
    stats = client.get("/admin/stats?key=test-admin-key&days=7").data.decode("utf-8")
    assert "Payment form FAILED to load" in stats and "pay_form_ready_iab" in stats


def test_pay_form_backup_and_error_log(client, monkeypatch, capsys):
    # BB 25 Dec 2026 ("Yes"): a backup Stripe page when the form fails or is slow, and the reason is logged.
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    html = client.get("/jobs/" + soc).data.decode("utf-8")
    assert 'id="up-pay-alt" hidden' in html and "payHosted('auto')" in html and "payHosted('tap')" in html
    ua = {"User-Agent": "Mozilla/5.0", "CF-IPCountry": "US"}
    r = client.post("/v1/ev", headers=ua, json={"name": "pay_err_detail", "detail":
                    "start IntegrationError: bad\nsecret cs_live_abc123 for a@example.com " + "x" * 900})
    assert r.status_code == 204
    line = [l for l in capsys.readouterr().err.splitlines() if l.startswith("[payform]")]
    assert len(line) == 1 and "US start IntegrationError: bad" in line[0] and len(line[0]) < 260
    assert "cs_live" not in line[0] and "example.com" not in line[0]
    monkeypatch.setenv("JOBCAST_ADMIN_KEY", "test-admin-key")
    assert "Sent to the backup Stripe page" in client.get("/admin/stats?key=test-admin-key&days=7").data.decode("utf-8")


def test_source_tracking_and_tiktok_events(client, monkeypatch):
    # 29 Nov: each visit is tagged tt/ig/fb/web and key steps are mirrored as src_<source>_<step>;
    # TikTok's pixel gets every score seen, Pay taps and the purchase; admin shows a by-source table.
    home = client.get("/").data.decode("utf-8")
    assert "jb_src" in home and "SRC_STEPS" in home and "'src_' + window.jbSrc" in home
    # Google ads visitors get their own source (1 Dec 2026, search ad test)
    assert "v = 'gg'" in home and "gclid" in home
    assert "score_direct: 'SubmitForm'" in home and "s3_pay: 'ClickButton'" in home
    assert "ttq.track('CompletePayment'" in open("server/templates/billing.html", encoding="utf-8").read()
    monkeypatch.setenv("JOBCAST_ADMIN_KEY", "test-admin-key")
    stats = client.get("/admin/stats?key=test-admin-key&days=7").data.decode("utf-8")
    assert "By traffic source" in stats and "Instagram" in stats


def test_refund_promise_consistent(client, monkeypatch):
    # 29 Nov (BB): the pay screen shows the 14-day full refund that Help already promises; Terms must match.
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    s3 = client.get("/jobs/" + soc).data.decode("utf-8").split('id="s3"')[1].split("<style>")[0]
    assert "Full refund within 14 days" in s3 and 'href="/help#refund"' in s3
    terms = client.get("/terms").data.decode("utf-8")
    assert "non-refundable" not in terms and "14 days" in terms
    assert "14-day, no-questions-asked refund" in client.get("/help").data.decode("utf-8")


def test_spec_screen3_score_locked_with_jane(client, monkeypatch):
    # BB 30 Nov 2026: the free score was the leak. Screen 3 says the level is ready but hides it until
    # payment; Jane's worked example is the free taste. The level must not leak on the screen, in the
    # tab title, the description or the search snippet.
    # Plan B (4 Dec 2026) turned this off; the locked behaviour stays available behind score_free.
    import re
    monkeypatch.setitem(client.application.jinja_env.globals, "score_free", False)
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    html = client.get("/jobs/" + soc).data.decode("utf-8")
    s3 = html.split('id="s3"')[1].split('<style>')[0]
    score = s3.split('class="s3-score"')[1].split('s3-peek')[0]
    assert 'class="s3-lock"' in score
    assert not re.search(r'id="s3-num">\s*\d', score)                    # no number in the dial
    assert "s3-storm" not in s3 and "s3-safe" not in s3 and "s3-mixed" not in s3   # no tier colour
    title = re.search(r"<title>(.*?)</title>", html, re.S).group(1)
    assert "/10" not in title and "See its AI Resilience Level" in title
    desc = re.search(r'name="description" content="(.*?)"', html).group(1)
    assert not re.search(r"Level \d", desc)
    assert "application/ld+json" not in html
    assert "/^\d+$/.test(sn.textContent" in html                       # reveal counts up only a shown number
    if 'id="s3-jane"' in s3:                                              # Jane, when the example builds
        assert html.count('id="jd-demo"') == 1 and "Get my own result" in html
    # Paid (no Stripe) view still shows the level.
    monkeypatch.delenv("JOBCAST_STRIPE_SECRET_KEY")
    paid = client.get("/jobs/" + soc).data.decode("utf-8")
    assert "Resilience Level" in re.search(r"<title>(.*?)</title>", paid, re.S).group(1) and "/10" in paid


def test_free_sample_scores_and_promo_line(client, monkeypatch):
    # BB 30 Nov 2026: exotic dancer, lawyer and doctor keep a free score; everyone else's is paid, and
    # the pay screen says free scores are not offered during the 99 cent promotion.
    # Applies when the score is locked (score_free off); Plan B (4 Dec 2026) shows every score.
    import re
    monkeypatch.setitem(client.application.jinja_env.globals, "score_free", False)
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    from server import create_app
    app = client.application
    assert app.jinja_env.globals["free_sample_socs"] == ["11-1031.00", "45-3031.00", "33-3051.00"]
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    html = client.get("/jobs/" + soc).data.decode("utf-8")
    s3 = html.split('id="s3"')[1].split('<style>')[0]
    with app.test_request_context():
        fs = app.jinja_env.globals["free_samples"]()
    for f in fs:
        assert 'href="/jobs/%s"' % f["soc"] in s3
    payments = __import__("server.payments", fromlist=["offer_info"])
    if payments.offer_info().get("active"):
        assert "Free scores are not offered during the 99&cent; promotion." in s3
    for f in fs:                                                          # a sample job shows its number
        page = client.get("/jobs/" + f["soc"]).data.decode("utf-8")
        blk = page.split('class="s3-score"')[1].split('s3-peek')[0]
        assert re.search(r'id="s3-num">\d', blk) and "Free sample score" in blk
        assert "/10" in re.search(r"<title>(.*?)</title>", page, re.S).group(1)


def test_checkout_is_usd_only(monkeypatch):
    """USD only for now (BB, 30 Nov 2026): never the visitor's local currency, and Stripe's
    Adaptive Pricing off. If Stripe rejects that setting, the sale still goes through."""
    from server import payments as pay
    calls = []

    class _Session:
        reject = False

        @classmethod
        def create(cls, **kw):
            calls.append(dict(kw))
            if cls.reject and "adaptive_pricing" in kw:
                raise ValueError("Received unknown parameter: adaptive_pricing")
            return {"client_secret": "cs"}

    class _Stripe:
        class checkout:
            Session = _Session

    monkeypatch.setattr(pay, "_client", lambda: _Stripe)
    sess, err = pay.create_checkout_session("tier2", "once", "s", "c")
    assert err is None and sess
    assert calls[-1]["line_items"][0]["price_data"]["currency"] == "usd"
    assert calls[-1]["adaptive_pricing"] == {"enabled": False}

    _Session.reject = True
    sess, err = pay.create_checkout_session("tier2", "once", "s", "c")
    assert err is None and sess
    assert "adaptive_pricing" not in calls[-1] and "custom_text" in calls[-1]


def test_price_screen_preview_hides_locked_level(client, monkeypatch):
    # BB 30 Nov 2026: the preview cloned onto the price screen must not print the visitor's own
    # level, which is paid. Free sample jobs show their score anyway.
    import re
    monkeypatch.setitem(client.application.jinja_env.globals, "score_free", False)
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    jobs = re.findall(r"/jobs/([0-9]{2}-[0-9.]+)", client.get("/sitemap.xml").data.decode("utf-8"))
    free = set(client.application.jinja_env.globals["free_sample_socs"])
    checked = 0
    for soc in jobs[:60]:
        html = client.get("/jobs/" + soc).data.decode("utf-8")
        if soc in free or 'id="pk"' not in html:
            continue
        seg = html[html.index('id="pk"'):html.index("pk-foot", html.index('id="pk"'))]
        assert "From your Level" not in seg and "still Level" not in seg, soc
        checked += 1
    assert checked


def test_price_screen_preview_has_no_exposure_numbers(client, monkeypatch):
    # FUNNEL-SPEC (BB, 30 Nov): the glimpse behind the paywall carries no exposure numbers or levels.
    import re
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    html = client.get("/jobs/" + soc).data.decode("utf-8")
    seg = html[html.index('id="pk"'):html.index("pk-foot", html.index('id="pk"'))]
    values = re.findall(r'class="pk-v [xs]">([^<]*)</span>', seg)
    assert values and not any(v.strip() for v in values)
    assert "pk-glv" not in seg


def test_one_time_buyer_gets_paid_payoff_not_paywall(client, monkeypatch):
    # BB 1 Dec 2026: "after i paid a screen still came back with another paywall". A one-time buy is
    # stored per job (jb_jobs); /v1/green and /v1/advice used to check only the old global jb_tier, so
    # they answered 402 and the plan page reopened the paywall. The bought job must get through; any
    # other job must still be paid for.
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    sugg = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]
    other = client.get("/v1/suggest?q=lawyer").get_json()["suggestions"][0]
    assert sugg["soc"] != other["soc"]
    # Unpaid: both paid APIs ask for payment.
    assert client.post("/v1/green", json={"title": sugg["title"]}).status_code == 402
    with client.session_transaction() as s:
        s["jb_jobs"] = {sugg["soc"]: "tier2"}
        s["jb_soc"] = sugg["soc"]
    r = client.post("/v1/green", json={"title": sugg["title"]})
    assert r.status_code != 402, r.get_json()
    assert client.post("/v1/advice", json={"title": sugg["title"], "tier": "tier2"}).status_code != 402
    # A different job is still locked, even while the bought job is the one in session.
    assert client.post("/v1/green", json={"title": other["title"]}).status_code == 402
    assert client.post("/v1/advice", json={"title": other["title"], "tier": "tier2"}).status_code == 402


def test_student_pages_show_no_scores(client, monkeypatch):
    # BB 1 Dec 2026: "no more scores there just generic advice for the students". The student portal
    # names careers (pay, schooling, growth) but prints no rating, and a verified student's job page
    # lists safer careers without levels.
    import re
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    html = client.get("/students").data.decode("utf-8")
    assert 'class="ring"' not in html and 'ms-ring" style' not in html and 'class="jc-score' not in html
    assert 'id="scoring"' not in html and "safety rating" not in html
    assert not re.search(r'class="cs-card"[^>]*>\s*<span>[^<]*</span>\s*<b', html)   # no number after a name
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    with client.session_transaction() as s:
        s["jb_tier"] = "student"
    page = client.get("/jobs/" + soc).data.decode("utf-8")
    sg = page.split('class="student-generic')[1].split("</div>\n{% else %}")[0][:4000]
    assert not re.search(r"Level \d+/10", sg)


def test_admin_export_is_key_protected(client, monkeypatch):
    # Raw analytics export for the 1 Dec 2026 funnel analysis: 404 without the admin key, CSV with it.
    monkeypatch.setenv("JOBCAST_ADMIN_KEY", "k_test_export")
    assert client.get("/admin/export").status_code == 404
    assert client.get("/admin/export?key=wrong").status_code == 404
    r = client.get("/admin/export?key=k_test_export&days=7")
    assert r.status_code == 200 and r.data.decode().splitlines()[0] == "ts,path,ref,vid,country"
    r = client.get("/admin/export?key=k_test_export&table=assessments")
    assert r.status_code == 200 and r.data.decode().startswith("ts,soc,title,score,green")
    assert client.get("/admin/export?key=k_test_export&table=users").status_code == 400


def test_private_summary_needs_the_key_in_the_header_and_holds_figures_only(client, monkeypatch):
    # Read by the owner's private back office (6 Dec 2026).
    import time
    from server import analytics_store as an, payments as pay
    url = "/admin/summary.json?days=7"
    monkeypatch.delenv("JOBCAST_ADMIN_KEY", raising=False)
    assert client.get(url, headers={"X-JobBreak-Key": ""}).status_code == 404       # no key set: switched off
    monkeypatch.setenv("JOBCAST_ADMIN_KEY", "k_test_summary")
    head = {"X-JobBreak-Key": "k_test_summary"}
    assert client.get(url).status_code == 404
    assert client.get(url, headers={"X-JobBreak-Key": "wrong"}).status_code == 404
    assert client.get(url, headers={"X-JobBreak-Key": "caf\u00e9"}).status_code == 404
    assert client.get(url + "&key=k_test_summary").status_code == 404               # never from the address
    monkeypatch.delenv("JOBCAST_STRIPE_SECRET_KEY", raising=False)
    before = client.get(url, headers=head).get_json()
    an.record("/", "google.com", "visitor-hash-a", country="US")
    an.record("/_ev/s3_view", "", "visitor-hash-a", country="US")
    r = client.get(url, headers=head)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    d, text = r.get_json(), r.data.decode()
    assert "visitor-hash-a" not in text and "k_test_summary" not in text
    today = time.strftime("%Y-%m-%d", time.gmtime())
    views = lambda x: sum(i["views"] for i in x["traffic"]["days"] if i["day"] == today)    # noqa: E731
    assert views(d) == views(before) + 2
    assert any(e["name"] == "s3_view" and e["day"] == today for e in d["traffic"]["events"])
    assert d["sales"] is None and "sales" in d["errors"]                             # not configured is not "no sales"

    def broken(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(an, "daily", broken)
    d = client.get(url, headers=head).get_json()
    assert d["traffic"] is None and "traffic" in d["errors"]


def test_sales_figures_carry_no_personal_data(monkeypatch):
    import json
    from types import SimpleNamespace as NS
    from server import payments as pay

    class Listing(list):
        def auto_paging_iter(self):
            return iter(self)
    charge = dict(id="ch_secret", created=1765000000, amount=99, amount_refunded=99, currency="usd", paid=True,
                  status="succeeded", disputed=False, livemode=True,
                  billing_details={"email": "buyer@example.com", "name": "A Buyer"})
    charges = Listing([charge, dict(charge, id="ch_failed", status="failed", paid=False)])
    sessions = Listing([dict(id="cs_1", created=1765000000, status="complete"),
                        dict(id="cs_2", created=1765000000, status="expired")])
    fake = NS(Charge=NS(list=lambda **k: charges), checkout=NS(Session=NS(list=lambda **k: sessions)))
    monkeypatch.setattr(pay, "_client", lambda: fake)
    out = pay.sales_figures(0)
    assert len(out["payments"]) == 1 and out["payments"][0]["refunded_cents"] == 99 and out["complete"]
    assert out["checkouts"][0]["started"] == 2 and out["checkouts"][0]["finished"] == 1
    assert not any(x in json.dumps(out) for x in ("ch_secret", "buyer@", "A Buyer", "cs_1"))
    assert pay.sales_figures(0, cap=1)["complete"] is False


def test_jobs_list_shows_no_scores(client):
    # BB 1 Dec 2026: the score stays locked, so the Browse all jobs page names jobs without a number.
    import json, re
    html = client.get("/jobs").data.decode("utf-8")
    data = json.loads(re.search(r'id="jobs-data" type="application/json">(.*?)</script>', html, re.S).group(1))
    assert data and all("base" not in j and set(j) == {"soc", "title", "r", "wage"} for j in data)
    assert "jb-risk" not in html.split("</style>")[1]


def test_email_me_the_link(client, monkeypatch, tmp_path):
    # BB 1 Dec 2026 "Email capture first": the pay screen offers to email the link, which sends a
    # link back to this job's pay screen and stores the address as a watch with an unsubscribe link.
    # This is the locked-score version (score_free off); Plan B's result email is tested below.
    import server
    from server import store, emailer
    monkeypatch.setattr(server, "SCORE_FREE", False)
    monkeypatch.setitem(client.application.jinja_env.globals, "score_free", False)
    monkeypatch.setattr(store, "_db_path", lambda: tmp_path / "w.db")
    sent = []
    monkeypatch.setattr(emailer, "send", lambda to, subj, text, html="", reply_to="": (sent.append((to, subj, text, html)) or (True, "test")))
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    page = client.get("/jobs/" + soc).data.decode("utf-8")
    assert 'id="s3-mail-open"' in page and "Email me the link" in page
    assert client.post("/v1/email-link", json={"email": "not-an-email", "soc": soc}).status_code == 400
    assert client.post("/v1/email-link", json={"email": "a@example.com", "soc": "99-9999.99"}).status_code == 400
    r = client.post("/v1/email-link", json={"email": "A@Example.com", "soc": soc})
    assert r.status_code == 200 and r.get_json()["ok"]
    to, subj, text, html = sent[-1]
    assert to == "a@example.com" and ("/jobs/%s?pay=1" % soc) in text and "/unsubscribe?t=" in text
    assert "Full refund within 14 days" in text
    w = [x for x in store.active_watches() if x["email"] == "a@example.com"]
    assert w and w[0]["soc"] == soc
    # The same address is not mailed again straight away.
    assert client.post("/v1/email-link", json={"email": "a@example.com", "soc": soc}).status_code == 429


def test_plan_b_free_score_screen3(client, monkeypatch):
    # Plan B (BB 4 Dec 2026, docs/PLAN-B-2026-12-04.md): every visitor's own level shows on screen 3,
    # with its tier colour, in the title and the search snippet. The plan stays paid: Pay, coupon,
    # refund promise and Jane remain; the sample-jobs line and the "no free scores" promo line go.
    import re
    # Locked again 13 Dec 2026 (BB: "no more free scores"); this tests the free behaviour behind the switch.
    assert client.application.jinja_env.globals["score_free"] is False
    monkeypatch.setitem(client.application.jinja_env.globals, "score_free", True)
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    html = client.get("/jobs/" + soc).data.decode("utf-8")
    s3 = html.split('id="s3"')[1].split('<style>')[0]
    score = s3.split('class="s3-score"')[1].split('s3-peek')[0]
    assert re.search(r'id="s3-num">\d', score) and 'class="s3-lock"' not in score
    assert "Your AI resilience level" in score
    assert re.search(r'class="s3 s3-(storm|mixed|safe)"', html)
    assert "/10" in re.search(r"<title>(.*?)</title>", html, re.S).group(1)
    assert re.search(r"Level \d", re.search(r'name="description" content="(.*?)"', html).group(1))
    assert "Free scores are not offered" not in s3 and "s3-samples" not in s3
    assert 'id="s3-go"' in s3 and "Get the full plan" in s3 and 'id="s3-code"' in s3 and "Full refund within 14 days" in s3
    assert 'id="s3-share"' in s3 and "Email me my result" in s3
    assert "ev('s3_share')" in html
    # The glimpse of the paid plan still carries no exposure numbers.
    seg = html[html.index('id="pk"'):html.index("pk-foot", html.index('id="pk"'))] if 'id="pk"' in html else ""
    assert not any(v.strip() for v in re.findall(r'class="pk-v [xs]">([^<]*)</span>', seg))


def test_plan_b_email_my_result(client, monkeypatch, tmp_path):
    # Plan B: "Email me my result" mails the level and a link back to the job, with the plan offer,
    # the refund promise and an unsubscribe link.
    # Locked again 13 Dec 2026; this tests the free-score email behind the switch.
    import server
    from server import store, emailer
    monkeypatch.setattr(server, "SCORE_FREE", True)
    monkeypatch.setattr(store, "_db_path", lambda: tmp_path / "w.db")
    sent = []
    monkeypatch.setattr(emailer, "send", lambda to, subj, text, html="", reply_to="": (sent.append((to, subj, text, html)) or (True, "test")))
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    r = client.post("/v1/email-link", json={"email": "b@example.com", "soc": soc})
    assert r.status_code == 200 and r.get_json()["ok"]
    to, subj, text, html = sent[-1]
    assert "Your JobBreak result" in subj and " of 10" in subj
    assert ("/jobs/%s?utm_source=email&utm_medium=result" % soc) in text and "?pay=1" not in text
    assert "Full refund within 14 days" in text and "/unsubscribe?t=" in text


def test_domain_move_redirects_old_host(monkeypatch):
    # BB 5 Dec 2026: getjobbreak.com is the main address; jobbreak.ai pages forward to the same page there.
    monkeypatch.setenv("JOBCAST_PRIMARY_HOST", "getjobbreak.com")
    monkeypatch.setenv("JOBCAST_MOVE_FROM_HOSTS", "jobbreak.ai,www.jobbreak.ai")
    from server import create_app
    c = create_app().test_client()
    r = c.get("/jobs/13-2011.00?utm_source=x", base_url="https://jobbreak.ai")
    assert r.status_code == 301 and r.headers["Location"] == "https://getjobbreak.com/jobs/13-2011.00?utm_source=x"
    r = c.get("/", base_url="https://www.getjobbreak.com")
    assert r.status_code == 301 and r.headers["Location"] == "https://getjobbreak.com/"
    # Never redirected: the new host itself, POSTs, webhooks, .well-known.
    assert c.get("/", base_url="https://getjobbreak.com").status_code == 200
    assert c.post("/webhooks/stripe", base_url="https://jobbreak.ai", data="{}").status_code != 301
    assert c.get("/.well-known/assetlinks.json", base_url="https://jobbreak.ai").status_code == 200
    assert c.post("/v1/ev", base_url="https://jobbreak.ai", json={"n": "x"}).status_code != 301


def test_about_page_names_the_builder(client):
    # BB 5 Dec 2026: "Yes, use my name". The About page says who is behind JobBreak and is linked from /how.
    r = client.get("/about")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Bertrand Byrne" in html and "No AI picks your number" in html and "mailto:" in html
    assert 'href="/about"' in client.get("/how").get_data(as_text=True)
    assert "/about</loc>" in client.get("/sitemap.xml").get_data(as_text=True)


def test_legal_pages_name_the_real_operator(client):
    # BB 5 Dec 2026: JobBreak is run by him personally. No made-up company or unowned email domain.
    for path in ("/privacy", "/terms"):
        html = client.get(path).get_data(as_text=True)
        assert "Bertrand Byrne" in html and "JobBreak Inc" not in html and "jobbreak.app" not in html
    assert "TikTok pixel" in client.get("/privacy").get_data(as_text=True)



# ---- Canada and the UK, stage 1 (BB 6 Dec 2026: "Yes, start stage 1"; docs/CANADA-UK-PLAN-2026-12-06.md) ----
def _local_soc(client, code):
    """A job in the test data that has pay in this country, with the engine's own overlay."""
    import json, re
    from pathlib import Path
    table = json.loads((Path(__file__).resolve().parents[1] / "data" / "overlays" / (code + "_wages.json"))
                       .read_text(encoding="utf-8"))["soc_median"]
    for soc in re.findall(r"<loc>https?://[^/]+/jobs/([\d.-]+)</loc>", client.get("/sitemap.xml").get_data(as_text=True)):
        if soc in table or soc[:7] in table:
            return soc, table.get(soc) or table[soc[:7]]
    raise AssertionError("no job with local pay in the test data")


def test_country_is_detected_and_the_visitor_can_override_it(client):
    soc, gbp = _local_soc(client, "uk")
    def title(**kw):
        return client.get("/jobs/" + soc, **kw).get_data(as_text=True).split("<title>")[1].split("</title>")[0]
    assert "in the UK" not in title() and "in Canada" not in title()
    assert "in the UK" in title(headers={"CF-IPCountry": "GB"})
    assert "in Canada" in title(headers={"CF-IPCountry": "CA"})
    assert "in the UK" in title(headers={"Accept-Language": "en-GB,en;q=0.9"})       # no header: the browser's region
    assert "in the UK" not in title(headers={"CF-IPCountry": "US", "Accept-Language": "en-GB,en;q=0.9"})
    client.get("/how?country=us", headers={"CF-IPCountry": "GB"})                     # picks the US by hand
    assert "in the UK" not in title(headers={"CF-IPCountry": "GB"})


def test_local_job_pages(client):
    soc, gbp = _local_soc(client, "uk")
    html = client.get("/uk/jobs/" + soc).get_data(as_text=True)
    assert "in the UK?" in html.split("<title>")[1].split("</title>")[0]
    import re
    desc = re.search(r'name="description" content="(.*?)"', html).group(1)
    assert "\u00a3{:,} a year".format(round(gbp)) in desc
    # Switching country moves to that edition's address and keeps the rest of the query.
    r = client.get("/uk/jobs/%s?country=us&utm_source=x" % soc)
    assert r.status_code == 302 and r.headers["Location"].endswith("/jobs/%s?utm_source=x" % soc) and "/uk/" not in r.headers["Location"]
    assert client.get("/jobs/%s?country=uk" % soc).headers["Location"].endswith("/uk/jobs/" + soc)
    assert client.get("/fr/jobs/" + soc).status_code == 404


def test_local_page_needs_local_pay(client, monkeypatch):
    from server import geo
    soc, _ = _local_soc(client, "uk")
    monkeypatch.setattr(geo, "local_median", lambda *a: None)
    r = client.get("/uk/jobs/" + soc)
    assert r.status_code == 302 and r.headers["Location"] == "/jobs/" + soc
    # And the fallback itself does not bounce back.
    assert client.get("/jobs/" + soc, headers={"CF-IPCountry": "GB"}).status_code == 200


def test_search_engines_get_matching_local_addresses(client, monkeypatch):
    import re
    from server import geo
    soc, _ = _local_soc(client, "uk")
    monkeypatch.setattr(geo, "indexed", lambda e, o, c: c == "uk" and o["soc"] == soc)
    alt = lambda p: re.findall(r'hreflang="(.*?)" href="(.*?)"', client.get(p).get_data(as_text=True))
    canon = lambda p: re.search(r'rel="canonical" href="(.*?)"', client.get(p).get_data(as_text=True)).group(1)
    assert alt("/jobs/" + soc) == alt("/uk/jobs/" + soc)
    assert dict(alt("/jobs/" + soc))["en-gb"] == canon("/uk/jobs/" + soc) and "/uk/jobs/" in canon("/uk/jobs/" + soc)
    assert dict(alt("/jobs/" + soc))["x-default"] == canon("/jobs/" + soc)
    assert ("/uk/jobs/%s</loc>" % soc) in client.get("/sitemap.xml").get_data(as_text=True)
    # A local page that is not offered to search engines points back to the main page.
    monkeypatch.setattr(geo, "indexed", lambda *a: False)
    assert canon("/uk/jobs/" + soc).endswith("/jobs/" + soc) and "/uk/" not in canon("/uk/jobs/" + soc)
    assert alt("/uk/jobs/" + soc) == []


def test_no_ad_pixel_where_consent_is_required(client):
    px = lambda h, p="/": "analytics.tiktok.com" in client.get(p, headers=h).get_data(as_text=True)
    assert px({"CF-IPCountry": "US"}) and px({"CF-IPCountry": "CA"})
    for c in ("GB", "IE", "DE", "CH"):
        assert not px({"CF-IPCountry": c}), c
    # Choosing the US site from the UK does not switch the pixel on.
    assert not px({"CF-IPCountry": "GB"}, "/how?country=us")
    assert not px({"Accept-Language": "en-GB"})


def test_visits_record_the_country_and_old_files_upgrade(client, monkeypatch, tmp_path):
    import sqlite3
    from server import analytics_store as an
    db = tmp_path / "a.db"
    old = sqlite3.connect(str(db))     # the table as it was before 6 Dec 2026, with a visit in it
    old.execute("CREATE TABLE pageviews (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, day TEXT NOT NULL, "
                "path TEXT NOT NULL, ref TEXT NOT NULL DEFAULT '', vid TEXT NOT NULL DEFAULT '')")
    old.execute("INSERT INTO pageviews (ts, day, path) VALUES (1, '1970-01-01', '/old')")
    old.commit(); old.close()
    monkeypatch.setattr(an, "_db_path", lambda: db)
    client.get("/how", headers={"CF-IPCountry": "CA", "User-Agent": "Mozilla/5.0"})
    with an._conn() as c:
        rows = [(r["path"], r["country"]) for r in c.execute("SELECT path, country FROM pageviews ORDER BY id")]
    assert rows == [("/old", ""), ("/how", "CA")]
    assert an.summary(30)["by_country"][0]["country"] == "CA"


def test_browse_page_shows_local_pay(client):
    html = client.get("/jobs", headers={"CF-IPCountry": "GB"}).get_data(as_text=True)
    assert '"p": "/uk"' in html and ('return w ? "' + chr(92) + 'u00a3"') in html
    us = client.get("/jobs", headers={"CF-IPCountry": "US"}).get_data(as_text=True)
    assert '"p":' not in us and 'return w ? "$"' in us


BARE_PRICE = r"(?<![A-Za-z])\$(?:0\.99|2\.99|4\.99)"


def _intro(monkeypatch, on):
    from server import payments
    monkeypatch.setattr(payments, "intro_active", lambda *a: on)


@pytest.mark.parametrize("intro", [True, False])
def test_uk_visitor_sees_a_locked_level_and_nothing_to_buy(client, monkeypatch, intro):
    # BB 6 Dec 2026: no sale in the UK until VAT is settled. Locked there too since 25 Dec ("No free scores anywhere anymore").
    import re
    _intro(monkeypatch, intro)
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    monkeypatch.setitem(client.application.jinja_env.globals, "score_free", False)
    gb = {"CF-IPCountry": "GB"}
    soc, _ = _local_soc(client, "uk")
    html = client.get("/jobs/" + soc, headers=gb).get_data(as_text=True)
    s3 = html.split('id="s3"')[1].split("<style>")[0]
    assert "Your level and plan are not on sale in the UK yet." in s3 and "Email me when they are &#8250;</button>" in s3
    assert not re.search(r'id="s3-num">\d', s3) and 'class="s3-lock"' in s3
    head = html.split("</head>")[0]
    assert not re.search(r"Level \d", head) and "Your level is free" not in html
    for gone in ('id="s3-code"', "no subscription", "Apple Pay", "refund"):
        assert gone not in s3, gone
    assert 'id="upsell"' not in html and 'id="rlock"' not in html and "jane-danielle-promo" not in html
    for path in ("/", "/jobs/" + soc, "/how", "/battle"):
        page = re.sub(r"(?m)^\s*//.*$|/\*.*?\*/", "", client.get(path, headers=gb).get_data(as_text=True))
        # the paywall script is still in the page but cannot run (NOSALE); look at what is shown
        shown = re.sub(r"(?s)<script.*?</script>", "", page)
        assert not re.search(BARE_PRICE, shown) and "US$" not in shown, path


def test_uk_sale_is_refused_at_checkout(client, monkeypatch):
    from server import payments
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    calls = []
    monkeypatch.setattr(payments, "create_checkout_session",
                        lambda *a, **k: (calls.append(k) or ({"url": "https://checkout.test/x"}, None)))
    buy = lambda h: client.post("/checkout", json={"tier": "tier2", "period": "once"}, headers=h)
    for h in ({"CF-IPCountry": "GB"}, {"CF-IPCountry": "IM"}, {"Accept-Language": "en-GB"}):
        r = buy(h)
        assert r.status_code == 403 and r.get_json()["error"] == "not_on_sale_here" and not calls
    client.get("/how?country=us", headers={"CF-IPCountry": "GB"})        # picking the US pages changes nothing
    assert buy({"CF-IPCountry": "GB"}).status_code == 403 and not calls
    client.get("/how?country=uk", headers={"CF-IPCountry": "US"})        # a US visitor reading UK pages can buy
    assert buy({"CF-IPCountry": "US"}).get_json()["ok"] and buy({"CF-IPCountry": "CA"}).get_json()["ok"]
    assert [c["currency"] for c in calls] == ["usd", "usd"]


@pytest.mark.parametrize("intro", [True, False])
def test_canadian_prices_are_marked_us_dollars(client, monkeypatch, intro):
    import re
    _intro(monkeypatch, intro)
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    strip = lambda h: re.sub(r"(?m)^\s*//.*$|//[^\n'\"]*$", "", re.sub(r"(?s)/\*.*?\*/", "", h))
    ca = {"CF-IPCountry": "CA"}
    price = "US$0.99" if intro else "US$4.99"
    html = client.get("/jobs/" + soc, headers=ca).get_data(as_text=True)
    s3 = html.split('id="s3"')[1].split("<style>")[0]
    assert "<b>%s</b>" % price in s3 and '<span id="s3-go-price">%s</span>' % price in s3 and "Pay data: Canada" in s3
    for path in ("/", "/jobs/" + soc, "/how", "/battle", "/help"):
        page = strip(client.get(path, headers=ca).get_data(as_text=True))
        assert not re.search(BARE_PRICE, page), (path, re.search(".{60}" + BARE_PRICE + ".{20}", page))
    # The US page is as it was: a bare dollar price and the plain sources line.
    us = client.get("/jobs/" + soc, headers={"CF-IPCountry": "US"}).get_data(as_text=True)
    assert "US$" not in us and "Pay data:" not in us and "Sources: BLS, O*NET" in us
    # And a Canadian after a US visitor still gets US$ (the template must not remember the first visitor).
    assert "40% off, US$2.99" in client.get("/jobs/" + soc, headers=ca).get_data(as_text=True)


def test_result_email_by_country(client, monkeypatch, tmp_path):
    from server import store, emailer
    monkeypatch.setattr(store, "_db_path", lambda: tmp_path / "w.db")
    _intro(monkeypatch, True)
    sent = []
    monkeypatch.setattr(emailer, "send", lambda to, subj, text, html="", reply_to="": (sent.append(text + html) or (True, "test")))
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    for i, c in enumerate(("GB", "CA", "US")):
        assert client.post("/v1/email-link", json={"email": "c%d@example.com" % i, "soc": soc}, headers={"CF-IPCountry": c}).status_code == 200
    uk, ca, us = sent
    assert " of 10" not in uk and "not on sale in the UK yet" in uk and "/unsubscribe?t=" in uk and "$" not in uk and "full plan" not in uk and "refund" not in uk.lower()
    assert "US$0.99 one time" in ca and "normally US$4.99" in ca
    assert "$0.99 one time" in us and "US$" not in us and "Full refund within 14 days" in us


def test_share_card_hides_a_paid_level(client, monkeypatch):
    # BB 25 Dec 2026, "No free scores anywhere anymore": the card on every job link prints "?" unless a demo job.
    from server import card
    seen = {}
    real = card.render_card
    monkeypatch.setattr(card, "render_card", lambda *a, **k: (seen.update(k), real(*a, **k))[1])
    soc = client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
    assert client.get("/jobs/%s/card.png" % soc).status_code == 200 and seen["locked"] is True
    monkeypatch.setitem(client.application.jinja_env.globals, "free_sample_socs", [soc])     # as a demo job
    assert client.get("/jobs/%s/card.png" % soc).status_code == 200 and seen["locked"] is False
    # The picture itself does not change with the level when locked.
    assert real("Nurse", 2, "Soon", locked=True) == real("Nurse", 9, "Later", locked=True) != real("Nurse", 9, "Later")


def test_locked_job_carries_no_level_anywhere(client, monkeypatch):
    """BB 26 Dec 2026: "no more free scores" beyond the demo jobs, students included."""
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_x")
    html = client.get("/jobs/23-1011").get_data(as_text=True)
    assert 'id="hs-num">?<' in html
    assert '"level": null' in html and "Your job is a Level" not in html and "slice, with" not in html
    api = client.post("/v1/assess", json={"title": "lawyer"}).get_json()
    assert api.get("locked") is True and "base_level" not in api and "exposure" not in api
    assert all(set(a) <= {"soc", "title"} for a in api.get("adjacent_lower_risk", []))


def test_the_site_makes_and_keeps_its_own_secret(monkeypatch, tmp_path):
    from server import datadir
    monkeypatch.delenv("JOBCAST_DATA_DIR", raising=False)
    monkeypatch.setattr(datadir, "_MOUNTED_DISK", tmp_path / "none")
    assert datadir.stored_secret() == ""                    # no lasting disk: nothing is made
    monkeypatch.setenv("JOBCAST_DATA_DIR", str(tmp_path))
    first = datadir.stored_secret()
    assert len(first) == 64 and datadir.stored_secret() == first
    (tmp_path / "site-secret").write_text("short")
    monkeypatch.setattr(datadir.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError):
        datadir.stored_secret()


def test_a_wrong_coupon_is_called_wrong(client, monkeypatch):
    from types import SimpleNamespace as NS
    from server import payments as pay
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    live = {"HALF": {"id": "p1", "coupon": {"percent_off": 50}}, "OFF1": {"id": "p2", "coupon": {"amount_off": 100}}, "ODD": {"id": "p3"}}
    monkeypatch.setattr(pay, "_client", lambda: NS(PromotionCode=NS(list=lambda code, **k: {"data": [live[code]] if code in live else []})))
    ask = lambda code: client.post("/v1/coupon", json={"code": code}).get_json()      # noqa: E731
    assert ask("NOPE") == {"ok": True, "valid": False, "price": None} == ask("") == ask(None)
    assert ask("HALF")["price"] == "$2.50" and ask("OFF1")["price"] == "$3.99"
    assert ask("ODD") == {"ok": True, "valid": True, "price": None}

    def down():
        raise RuntimeError("no answer")
    monkeypatch.setattr(pay, "_client", down)
    r = client.post("/v1/coupon", json={"code": "HALF"})
    assert r.status_code == 502 and r.get_json() == {"ok": False}                     # never read as a bad code
    html = client.get("/jobs/" + client.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]).get_data(as_text=True)
    assert "Code added" not in html and "jbBack.open" in html


def test_pictures_and_videos_are_kept_for_a_day_and_pages_are_not(client):
    assert "max-age=86400" in client.get("/static/video/tornado.jpg").headers["Cache-Control"]
    assert "max-age" not in (client.get("/").headers.get("Cache-Control") or "")
    assert "max-age=86400" not in (client.get("/sw.js").headers.get("Cache-Control") or "")
