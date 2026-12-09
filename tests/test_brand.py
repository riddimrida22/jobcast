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


def test_emails_from_the_new_address_lead_back_to_it(monkeypatch, tmp_path):
    """Both sites running: an email asked for on wereinai.com links to wereinai.com, not the other site."""
    from server import store
    monkeypatch.delenv("JOBCAST_BRAND", raising=False)
    monkeypatch.setenv("JOBCAST_PRIMARY_HOST", "getjobbreak.com")
    monkeypatch.setenv("JOBCAST_BASE_URL", "https://getjobbreak.com")
    monkeypatch.setenv("JOBCAST_MOVE_FROM_HOSTS", "jobbreak.ai,www.jobbreak.ai")
    monkeypatch.setattr(store, "_db_path", lambda: tmp_path / "w.db")
    sent = []

    def keep(to, subj, text, html="", reply_to=""):
        sent.append(brand.apply(subj + "\n" + text + "\n" + html))     # as send() writes it, in this visit
        return True, "test"
    monkeypatch.setattr(emailer, "send", keep)
    for host, name, other in (("wereinai.com", "WeReinAI", "getjobbreak.com"), ("getjobbreak.com", "JobBreak", "wereinai.com")):
        c = _client()
        soc = c.get("/v1/suggest?q=software developer").get_json()["suggestions"][0]["soc"]
        r = c.post("/v1/email-link", json={"email": name.lower() + "@example.com", "soc": soc}, base_url="https://" + host)
        assert r.status_code == 200, (host, r.get_data(as_text=True))
        mail = sent.pop()
        assert "https://" + host + "/jobs/" + soc in mail and "https://" + host + "/unsubscribe?t=" in mail, host
        assert name + ", " + host in mail and other not in mail, host
        with c.application.test_request_context("/", base_url="https://" + host):
            assert brand.site() == host and referrals.share_url("") in ("https://" + host, referrals.SHARE_BASE)
    # A visit to a retired address, and a job with no visit at all, use the main address.
    with _client().application.test_request_context("/", base_url="https://jobbreak.ai"):
        assert brand.site() == "getjobbreak.com"
    assert brand.site() == "getjobbreak.com"


def test_share_tag_is_https_and_support_address_can_differ_by_name(monkeypatch):
    monkeypatch.delenv("JOBCAST_BRAND", raising=False)
    monkeypatch.setenv("JOBCAST_PRIMARY_HOST", "getjobbreak.com")
    monkeypatch.delenv("JOBCAST_SUPPORT_EMAIL", raising=False)
    monkeypatch.delenv("JOBCAST_SUPPORT_EMAIL_WEREINAI", raising=False)
    c = _client()
    about = c.get("/about", base_url="http://wereinai.com").get_data(as_text=True)
    assert '<meta property="og:url" content="https://wereinai.com/about">' in about
    assert "support@wereinai.com" in about and "support@jobbreak.ai" not in about
    monkeypatch.setenv("JOBCAST_SUPPORT_EMAIL_WEREINAI", "help@wereinai.com")
    assert "help@wereinai.com" in c.get("/about", base_url="https://wereinai.com").get_data(as_text=True)
    old = c.get("/about", base_url="https://getjobbreak.com").get_data(as_text=True)
    assert "support@jobbreak.ai" in old and "wereinai" not in old.lower()


def test_buyer_gets_one_email_under_the_name_they_bought_on(monkeypatch, tmp_path):
    """After payment the site emails the plan link and the receipt, once. The webhook arrives at the
    main address, so the name comes from the sale itself, not from where the webhook landed."""
    from server import payments as pay
    monkeypatch.delenv("JOBCAST_BRAND", raising=False)
    monkeypatch.setenv("JOBCAST_PRIMARY_HOST", "getjobbreak.com")
    monkeypatch.setenv("JOBCAST_MOVE_FROM_HOSTS", "jobbreak.ai,www.jobbreak.ai")
    monkeypatch.setattr(referrals, "_db_path", lambda: tmp_path / "r.db")
    for name in ("GRANTS_FILE", "SUBS_FILE", "BUYER_MAIL_FILE"):
        monkeypatch.setattr(pay, name, tmp_path / (name + ".jsonl"))
    monkeypatch.setattr(pay, "configured", lambda: True)
    monkeypatch.setattr(pay, "receipt_for_session", lambda sid: ("https://pay.stripe.com/receipts/" + sid, None))
    sent = []

    def keep(to, subj, text, html="", reply_to=""):
        sent.append((to, brand.apply(subj), brand.apply(text), brand.apply(html), reply_to, emailer.sender()))
        return True, "test"
    monkeypatch.setattr(emailer, "send", keep)

    def paid(sid, site, email="buyer@example.com"):
        md = {"tier": "tier2", "period": "once", "soc": "15-1252.00", **({"site": site} if site else {})}
        return {"type": "checkout.session.completed", "data": {"object": {
            "id": sid, "status": "complete", "payment_status": "paid", "metadata": md,
            "customer_details": {"email": email}}}}
    c = _client()
    hook = lambda ev: (monkeypatch.setattr(pay, "verify_webhook", lambda body, sig: ev),
                       c.post("/webhooks/stripe", data="{}", base_url="https://getjobbreak.com"))[1]

    assert hook(paid("cs_test_new", "wereinai")).status_code == 200
    to, subj, text, html, reply, sender = sent.pop()
    assert to == "buyer@example.com" and subj == "Your WeReinAI plan: your link and receipt"
    assert "https://wereinai.com/billing/success?session_id=cs_test_new" in text
    assert "https://pay.stripe.com/receipts/cs_test_new" in text and "one-time payment" in text
    assert "WeReinAI, wereinai.com" in text and "JobBreak" not in text + html and "getjobbreak" not in text + html
    assert reply == "support@wereinai.com" and sender.startswith("WeReinAI <")
    assert 'href="https://wereinai.com/billing/success?session_id=cs_test_new"' in html

    assert hook(paid("cs_test_new", "wereinai")).status_code == 200 and not sent      # a webhook retry sends nothing more

    assert hook(paid("cs_test_old", "jobbreak")).status_code == 200
    to, subj, text, html, reply, sender = sent.pop()
    assert subj == "Your JobBreak plan: your link and receipt" and reply == "support@jobbreak.ai"
    assert "https://getjobbreak.com/billing/success?session_id=cs_test_old" in text and "WeReinAI" not in text + html

    assert hook(paid("cs_test_plain", None)).status_code == 200          # a sale from before the marker: main name
    assert "https://getjobbreak.com/billing/success?session_id=cs_test_plain" in sent.pop()[2]

    unpaid = paid("cs_test_unpaid", "wereinai")
    unpaid["data"]["object"].update(status="open", payment_status="unpaid", metadata={"site": "wereinai"})
    assert hook(unpaid).status_code == 200 and not sent                  # no payment, no email

    # The sale carries the name of the site it was made on.
    made = {}

    class Sessions:
        @staticmethod
        def create(**kw):
            made.update(kw)
            return {"id": "cs_test_made", "url": "https://checkout.stripe.com/x"}
    monkeypatch.setattr(pay, "_client", lambda: type("S", (), {"checkout": type("C", (), {"Session": Sessions})})())
    monkeypatch.setattr(pay, "promo_code_id", lambda code: None)
    with c.application.test_request_context("/", base_url="https://wereinai.com"):
        pay.create_checkout_session("tier2", "once", "https://wereinai.com/ok", "https://wereinai.com/no", soc="15-1252.00")
    assert made["metadata"]["site"] == "wereinai" and made["line_items"][0]["price_data"]["product_data"]["name"] == "WeReinAI full plan"
    assert "payment_intent_data" not in made          # the account is named WeReinAI already: nothing to add


def test_card_statement_names_jobbreak_for_a_sale_made_on_jobbreak(monkeypatch):
    """The payment account is named WeReinAI. A JobBreak buyer's statement adds JOBBREAK."""
    from server import payments as pay
    monkeypatch.setenv("JOBCAST_PRIMARY_HOST", "getjobbreak.com")
    calls = []

    class Sessions:
        fail = ""

        @classmethod
        def create(cls, **kw):
            calls.append(dict(kw))
            if cls.fail and "payment_intent_data" in kw:
                raise ValueError(cls.fail)
            return {"id": "cs_test_s", "url": "https://checkout.stripe.com/x"}
    monkeypatch.setattr(pay, "_client", lambda: type("S", (), {"checkout": type("C", (), {"Session": Sessions})})())
    monkeypatch.setattr(pay, "promo_code_id", lambda code: None)
    c = _client()

    def buy(host, period="once"):
        del calls[:]
        with c.application.test_request_context("/", base_url="https://" + host):
            return pay.create_checkout_session("tier2", period, "https://" + host + "/ok", "https://" + host + "/no")

    assert buy("getjobbreak.com")[1] is None
    assert calls[-1]["payment_intent_data"] == {"statement_descriptor_suffix": "JOBBREAK"}
    assert len("WEREINAI* " + calls[-1]["payment_intent_data"]["statement_descriptor_suffix"]) <= 22
    assert buy("wereinai.com")[1] is None and "payment_intent_data" not in calls[-1]
    assert buy("getjobbreak.com", "monthly")[1] is None and "payment_intent_data" not in calls[-1]   # not on a subscription

    # If Stripe ever refuses the extra word, the sale still goes through without it.
    for why in ("Invalid statement_descriptor_suffix", "something else entirely"):
        Sessions.fail = why
        sess, err = buy("getjobbreak.com")
        assert err is None and sess["id"] == "cs_test_s" and "payment_intent_data" not in calls[-1], why
    Sessions.fail = ""

    # It can be changed or switched off without a code change, and odd characters never reach Stripe.
    monkeypatch.setenv("JOBCAST_STATEMENT_SUFFIX_JOBBREAK", "")
    assert buy("getjobbreak.com")[1] is None and "payment_intent_data" not in calls[-1]
    monkeypatch.setenv("JOBCAST_STATEMENT_SUFFIX_JOBBREAK", "job*break's <plan> and more")
    buy("getjobbreak.com")
    assert calls[-1]["payment_intent_data"]["statement_descriptor_suffix"] == "JOBBREAKS PL"


def test_help_page_says_how_the_receipt_arrives():
    page = _client().get("/help").get_data(as_text=True)
    assert "We email you a link to your receipt right after you pay" in page
    assert "Stripe emails a receipt automatically" not in page


def test_return_from_the_pay_page_is_https(monkeypatch):
    """The host hands the app plain http. The link back from the pay page carries the buyer's
    plan, so it must be https on our own addresses; a site run on this computer keeps http."""
    from server import payments as pay
    monkeypatch.setenv("JOBCAST_STRIPE_SECRET_KEY", "sk_test_placeholder")
    made = []

    class Sessions:
        @staticmethod
        def create(**kw):
            made.append(dict(kw))
            return {"id": "cs_test_r", "url": "https://checkout.stripe.com/x"}
    monkeypatch.setattr(pay, "_client", lambda: type("S", (), {"checkout": type("C", (), {"Session": Sessions})})())
    monkeypatch.setattr(pay, "promo_code_id", lambda code: None)
    c = _client()
    for seen, want in (("http://getjobbreak.com", "https://getjobbreak.com"), ("http://wereinai.com", "https://wereinai.com"),
                       ("https://wereinai.com", "https://wereinai.com"), ("http://localhost:5000", "http://localhost:5000")):
        r = c.post("/checkout", json={"tier": "tier2", "period": "once"}, base_url=seen)
        assert r.status_code == 200, (seen, r.get_data(as_text=True))
        assert made[-1]["success_url"] == want + "/billing/success?session_id={CHECKOUT_SESSION_ID}", seen
        assert made[-1]["cancel_url"] == want + "/billing/cancel", seen
