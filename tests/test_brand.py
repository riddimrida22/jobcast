"""The site name is one switch (server/brand.py): JobBreak unless the host says WeReinAI."""
import re

from server import brand, create_app, emailer, referrals

PAGES = ["/", "/about", "/how", "/help", "/privacy", "/terms", "/jobs", "/play", "/students",
         "/jobs/13-2011.00", "/battle", "/school/sample", "/school/sample/about", "/college/sample"]


def _client():
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


def _visible(html):
    """The page as a visitor reads it: the 'formerly JobBreak' notes are allowed, nothing else."""
    return re.sub(r"\(?[Ff]ormerly JobBreak\)?", "", html)


def test_default_is_jobbreak(monkeypatch):
    for k in ("JOBCAST_BRAND", "JOBCAST_PRIMARY_HOST", "JOBCAST_MOVE_FROM_HOSTS"):
        monkeypatch.delenv(k, raising=False)
    html = _client().get("/").get_data(as_text=True)
    assert 'Job<span class="brk">Break</span>' in html and "WeReinAI" not in html
    assert '<span class="s2-brand">Job<b>Break</b></span>' in html
    assert "Formerly" not in html and "steady" not in html.split("</style>")[-1]
    assert "brand-mark\" src" not in html and "icon-wereinai" not in html
    assert brand.site() == "getjobbreak.com" and brand.apply("JobBreak plan") == "JobBreak plan"


def test_switch_renames_every_page(monkeypatch):
    monkeypatch.setenv("JOBCAST_BRAND", "wereinai")
    monkeypatch.setenv("JOBCAST_SCHOOL_SAMPLE", "1")
    monkeypatch.setenv("JOBCAST_COLLEGE_SAMPLE", "1")
    c = _client()
    for path in PAGES:
        r = c.get(path, follow_redirects=True)
        assert r.status_code == 200, path
        html = r.get_data(as_text=True)
        assert "WeReinAI" in html, path
        assert "JobBreak" not in _visible(html), (path, re.findall(r".{40}JobBreak.{20}", _visible(html))[:2])
        assert brand.KEEP_OLD not in html, path
    for path in ("/school/sample", "/college/sample"):   # the pages schools were sent, under the old name
        page = c.get(path).get_data(as_text=True)
        assert "formerly JobBreak" in page, path
        assert "/static/icon-wereinai-grad-anim.svg" in page, path  # students see the riders in cap and gown
    assert c.get("/static/icon-wereinai-grad.svg").status_code == 200
    home = c.get("/").get_data(as_text=True)
    assert 'WeRein<span class="brk">AI</span>' in home and 'class="brand-mark" src="/static/icon-wereinai-anim.svg"' in home
    assert '<span class="s2-brand">WeRein<b>AI</b></span>' in home and ">Break<" not in home
    assert "Formerly JobBreak." in home          # old visitors and schools can see it is the same service
    assert c.get("/static/icon-wereinai.svg").status_code == 200
    for name, riders in (("icon-wereinai-anim.svg", 1), ("icon-wereinai-grad-anim.svg", 2)):
        svg = c.get("/static/" + name).get_data(as_text=True)     # the moving emblem beside the name
        assert "@keyframes rear" in svg and "animation-iteration-count:1" in svg, name   # rears once, then still
        assert "prefers-reduced-motion" in svg, name              # stays still for people who ask for no motion
        assert svg.count('class="rider"') == riders, name         # graduates: a man and a woman take turns
    still = c.get("/static/icon-wereinai.svg").get_data(as_text=True)
    assert "@keyframes" not in still                              # browser tabs and phone tiles get the still one
    m = c.get("/manifest.webmanifest").get_json()
    assert m["name"] == "WeReinAI" and m["icons"][0]["src"] == "/static/icon-wereinai.svg"


def test_new_address_shows_new_name_while_old_site_runs(monkeypatch):
    """Before the move: wereinai.com shows WeReinAI, getjobbreak.com still shows JobBreak."""
    monkeypatch.delenv("JOBCAST_BRAND", raising=False)
    monkeypatch.setenv("JOBCAST_PRIMARY_HOST", "getjobbreak.com")
    monkeypatch.setenv("JOBCAST_MOVE_FROM_HOSTS", "jobbreak.ai,www.jobbreak.ai")
    c = _client()
    new = c.get("/", base_url="https://wereinai.com")
    assert new.status_code == 200 and "WeReinAI" in new.get_data(as_text=True)
    assert new.headers.get("X-Robots-Tag") == "noindex"      # search engines stay on the main address for now
    assert "X-Robots-Tag" not in c.get("/", base_url="https://getjobbreak.com").headers
    old = c.get("/", base_url="https://getjobbreak.com").get_data(as_text=True)
    assert "JobBreak" in old and "WeReinAI" not in old


def test_after_the_move_old_addresses_lead_to_the_new_one(monkeypatch):
    monkeypatch.delenv("JOBCAST_BRAND", raising=False)
    monkeypatch.setenv("JOBCAST_PRIMARY_HOST", "wereinai.com")
    monkeypatch.setenv("JOBCAST_MOVE_FROM_HOSTS",
                       "jobbreak.ai,www.jobbreak.ai,getjobbreak.com,www.getjobbreak.com")
    c = _client()
    for old in ("getjobbreak.com", "www.getjobbreak.com", "jobbreak.ai", "www.wereinai.com"):
        r = c.get("/school/sample?x=1", base_url="https://" + old)
        assert r.status_code == 301 and r.headers["Location"] == "https://wereinai.com/school/sample?x=1", old
    moved = c.get("/", base_url="https://wereinai.com")
    assert "WeReinAI" in moved.get_data(as_text=True) and "X-Robots-Tag" not in moved.headers
    # A payment webhook still arrives at the old address; what it sends must carry the new name.
    with c.application.test_request_context("/webhooks/stripe", base_url="https://getjobbreak.com", method="POST"):
        assert brand.name() == "WeReinAI" and brand.site() == "wereinai.com"
        assert referrals.share_url("") == "https://wereinai.com"


def test_emails_and_share_text_follow_the_name(monkeypatch, capsys):
    monkeypatch.setenv("JOBCAST_BRAND", "wereinai")
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("JOBCAST_EMAIL_FROM", raising=False)
    ok, _ = emailer.send("a@example.com", "Your JobBreak receipt", "Here is your JobBreak receipt")
    assert ok and "Your WeReinAI receipt" in capsys.readouterr().err
    assert emailer.sender() == "WeReinAI <alerts@send.jobbreak.ai>"      # same verified sending address
    assert referrals.share_text("").startswith("WeReinAI - ")
