"""Flask app for Jobcast: a JSON API (contract in contracts/api.md) and server-rendered
HTML pages (for SEO and shareable URLs). The scoring is entirely in riskcore; this layer
only reads inputs, calls the engine, and renders."""

import os
import sys
import re
import time
import json
from dataclasses import asdict
from pathlib import Path

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SIGNUP_FILE = Path(__file__).resolve().parents[1] / "data" / "signups.jsonl"

# Reuse a generated plan for similar profiles so we do not re-run the (paid, slow) research
# every time. The research is mostly occupation- and location-specific, so the signature keys
# on what materially shapes the plan: occupation, metro, tier, and a coarse age band - not the
# person's exact skills/experience. Shared across gunicorn workers via an atomic JSON file
# (best-effort; resets on redeploy since the instance disk is ephemeral).
import tempfile  # noqa: E402

_PLAN_CACHE = {}                       # in-process layer; signature -> {"result": {...}, "ts": float}
_PLAN_CACHE_TTL = 60 * 60 * 24 * 30    # 30 days
_PLAN_CACHE_MAX = 500
_PLAN_CACHE_FILE = Path(tempfile.gettempdir()) / "jobcast_plan_cache.json"


def _plan_signature(assessment, profile, tier):
    soc = assessment.get("occupation", {}).get("soc", "?")
    metro = assessment.get("location", {}).get("metro_id", "US")
    age = getattr(profile, "age", None)
    age_band = (age // 10) if isinstance(age, int) else "na"
    return f"{soc}|{metro}|{tier}|{age_band}"


def _cache_file_load():
    try:
        return json.loads(_PLAN_CACHE_FILE.read_text("utf-8"))
    except Exception:
        return {}


def _cache_get(sig):
    hit = _PLAN_CACHE.get(sig)
    if hit is None:
        hit = _cache_file_load().get(sig)
        if hit:
            _PLAN_CACHE[sig] = hit
    if hit and (time.time() - hit.get("ts", 0)) < _PLAN_CACHE_TTL:
        return hit
    return None


def _cache_put(sig, result):
    entry = {"result": result, "ts": time.time()}
    _PLAN_CACHE[sig] = entry
    try:
        data = _cache_file_load()
        data[sig] = entry
        if len(data) > _PLAN_CACHE_MAX:
            for k in sorted(data, key=lambda k: data[k].get("ts", 0))[:len(data) - _PLAN_CACHE_MAX]:
                data.pop(k, None)
        tmp = _PLAN_CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(_PLAN_CACHE_FILE)
    except Exception:
        pass

from flask import Flask, request, jsonify, render_template, redirect, url_for, session, g, Response

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from riskcore import Profile, load_default_engine  # noqa: E402

# Plan B, 4 Dec 2026, made the visitor's own score free again. Locked again 13 Dec 2026 (BB: "no more free
# scores", "just a few demo scores", "for fun careers like strippers"): only the demo jobs below show a level.
# 25 Dec 2026 (BB: "No free scores anywhere anymore"): the UK, where nothing is on sale yet, is locked too, and
# the share card and job battle no longer print the level of a job that is not one of the demo jobs.
SCORE_FREE = False
from . import resume as resume_parser  # noqa: E402
from . import brand  # noqa: E402

VERSION = "0.1.0-dev"


def _num(value):
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None


def profile_from(source) -> Profile:
    from flask import g
    return Profile(
        title=(source.get("title") or "").strip(),
        country=(source.get("country") or "").strip() or getattr(g, "country", None),
        zip_code=(source.get("zip_code") or source.get("zip") or "").strip() or None,
        age=_num(source.get("age")),
        experience_years=_num(source.get("experience_years")),
        education=(source.get("education") or "").strip() or None,
        education_field=(source.get("education_field") or "").strip() or None,
        skills=(source.get("skills") or "").strip() or None,
        union_status=(source.get("union_status") or "").strip() or None,
        pay_current=_num(source.get("pay_current")),
        pay_5yr_ago=_num(source.get("pay_5yr_ago")),
        graduation_year=_num(source.get("graduation_year")),
        sector=(source.get("sector") or "").strip() or None,
    )


# The worked-example occupation. Picked because, under the calibrated v2 model, it tells the whole
# arc cleanly: a high-risk, instantly-relatable role ("the job AI eats") with a strong ONE-skill move
# to a SAFER and BETTER-PAID career. Data entry scores ~54 (near-term-high) and its best green move,
# Interviewers, is both safer and higher-paid - so fear -> transferable skill -> safer-and-not-poorer
# holds. If the calibration ever changes this, re-check with analysis and repoint here (see the
# jane-pick analysis in the PR that fixed the v2 regression).
JANE_TITLE = "Data Entry Keyers"


def _build_jane(engine):
    """The homepage worked example ('Jane'), computed from live engine data so the trailer for the
    paid payoff is real and defensible, never hardcoded numbers - the SAME calibrated score the rest
    of the site shows, so a visitor never sees one job with two numbers. Returns None if the role is
    not in the snapshot or has no clearly-safer move."""
    try:
        prof = Profile(title=JANE_TITLE)
        a = engine.assess(prof)
        occ = engine.snapshot.match_title(JANE_TITLE)
        if not a.get("ok") or occ is None:
            return None
        g = engine.green_option(prof, user_skills=[t["name"] for t in occ.get("tasks", [])], n=1)
        if not g.get("targets"):
            return None
        t = g["targets"][0]
        ta = engine.assess(Profile(title=t["title"]))

        def shorten(s):
            s = (s or "").replace(" by performing tasks such as ", " - ")
            s = s.split(",")[0].strip().rstrip(".")
            return s
        add = t.get("add_skills") or []
        from_score, to_score = round(a["base_exposure"]), round(t["max_exposure"])
        # Flipped 1-10 resilience LEVEL (10 = safe, 1 = extinct); the safer move RAISES the level.
        from_level = a.get("base_level")
        to_level = ta.get("base_level") if ta.get("ok") else from_level
        return {
            "name": "Jane", "age": 41,
            "from_level": from_level, "to_level": to_level,
            "level_up": (to_level - from_level) if (to_level is not None and from_level is not None) else 0,
            "soc": occ.get("soc"),  # so the demo CTA can route into Jane's real score page
            "from_title": a["occupation"]["title"], "from_score": from_score,
            "from_ai": round(a["exposure"]["ai_software"]),
            "from_robo": round(a["exposure"]["physical_robotics"]),
            "from_band": a["timeline"]["band"]["label"],
            "from_pay": a["wages"].get("occupation_median_wage"),
            "to_title": t["title"], "to_score": to_score,
            "to_band": ((ta.get("timeline") or {}).get("band") or {}).get("label") if ta.get("ok") else None,
            "to_pay": t.get("median_wage"),
            "qualified_pct": t["qualified_pct"], "qualified_k": t["qualified_k"],
            "qualified_m": t["qualified_m"], "drop": from_score - to_score,  # matches the shown numbers
            "hero_skill": shorten(add[0]) if add else None,
            "have_skills": [shorten(s) for s in (t.get("have_skills") or [])[:3]],
        }
    except Exception as e:
        print(f"[jane] build failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return None


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024  # 6 MB resume cap
    engine = load_default_engine()
    jane_demo = _build_jane(engine)

    # Restricted-demo gate (env-controlled, off by default):
    #  JOBCAST_DEMO_USER / JOBCAST_DEMO_PASS -> branded login page over the whole site,
    #    with a cookie-backed session (replaces the old HTTP basic-auth popup, so we can
    #    style sign-in and offer a show/hide password toggle).
    #  JOBCAST_SECRET -> signing key for the session cookie (falls back to a stable value
    #    derived from the demo password so sessions survive restarts without extra config).
    #  JOBCAST_NOINDEX=1 -> emit <meta robots noindex> and a preview banner.
    demo_user = os.environ.get("JOBCAST_DEMO_USER")
    demo_pass = os.environ.get("JOBCAST_DEMO_PASS")
    noindex = os.environ.get("JOBCAST_NOINDEX") == "1"
    app.secret_key = os.environ.get("JOBCAST_SECRET") or ("jobcast-preview-" + (demo_pass or "dev"))

    # Domain move (BB, 5 Dec 2026: "can we switch to a .com url?"): getjobbreak.com is the main address
    # and the old hosts forward every page to the same page there with a permanent (301) redirect.
    # Env-driven, so nothing moves until JOBCAST_PRIMARY_HOST is set in Render after the new domain's
    # certificate is live. Webhooks, POSTs and /.well-known/ are never redirected (Stripe and Apple
    # Pay call the old host directly, and a redirect would break them).
    primary_host = (os.environ.get("JOBCAST_PRIMARY_HOST") or "").strip().lower()
    move_from = {h.strip().lower() for h in (os.environ.get("JOBCAST_MOVE_FROM_HOSTS") or "").split(",") if h.strip()}

    @app.before_request
    def _move_domain():
        if not primary_host or request.method not in ("GET", "HEAD"):
            return None
        host = (request.host or "").split(":")[0].lower()
        if host == primary_host or not (host in move_from or host == "www." + primary_host):
            return None
        p = request.path
        if p.startswith(("/webhooks/", "/.well-known/", "/tasks/")):
            return None
        qs = request.query_string.decode("utf-8", "ignore")
        return redirect("https://" + primary_host + p + (("?" + qs) if qs else ""), code=301)

    @app.before_request
    def _gate():
        if not demo_user:
            return None
        if request.endpoint in ("login", "static", "manifest", "service_worker", "stripe_webhook",
                                "privacy", "terms", "admin_stats",
                                "help_page", "support_alias", "support_contact", "support_restore",
                                "support_manage", "admin_support", "admin_support_action"):
            return None
        if session.get("jb_authed"):
            return None
        return redirect(url_for("login", next=request.full_path if request.query_string else request.path))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not demo_user:
            return redirect(url_for("index"))
        if session.get("jb_authed"):
            return redirect(url_for("index"))
        nxt = request.values.get("next") or "/"
        if not nxt.startswith("/"):   # only ever redirect to a local path
            nxt = "/"
        error = None
        if request.method == "POST":
            u = (request.form.get("username") or "").strip()
            p = request.form.get("password") or ""
            if u == demo_user and p == demo_pass:
                session["jb_authed"] = True
                session.permanent = True
                return redirect(nxt)
            error = "Incorrect username or password. Please try again."
        return render_template("login.html", error=error, next=nxt)

    def _demo_socs():
        """The demo jobs (FREE_SAMPLES, set below): anyone sees their level and the whole paid result,
        so a visitor sees exactly what a purchase gives (BB 26 Dec 2026: "let those be free, with the
        full reveal of what is given once a user pays", "but users wont be able to see any more free scores")."""
        return {s for s, _ in FREE_SAMPLES}

    def _effective_entitlement():
        """Entitlement for the job the visitor is CURRENTLY on (session['jb_soc']).
        - an active SUBSCRIPTION (jb_sub) = open access to every job;
        - a verified STUDENT (jb_tier == 'student') = the free student tier, any job;
        - a ONE-TIME purchase unlocks only the job it bought (jb_jobs[soc]), so a new job is a
          new payment;
        - everyone else is 'free' -> the paywall.
        Returning this as `entitlement` makes every existing template gate per-job with no rewrite."""
        sub = session.get("jb_sub")
        if sub:
            return sub
        cur = session.get("jb_soc")
        if cur in _demo_socs():
            return "tier2"     # demo job: the full paid result, free to anyone (BB 26 Dec 2026)
        if session.get("jb_tier") == "student":
            return "student"
        jobs = session.get("jb_jobs") or {}
        if cur and isinstance(jobs, dict) and cur in jobs:
            return jobs[cur]
        return "free"

    def _entitlement_for(soc):
        """Paid tier for one job, for the paid APIs (/v1/green, /v1/advice). A one-time purchase
        lives in jb_jobs[soc], a subscription in jb_sub. These APIs used to read only the old
        global jb_tier, which a one-time buyer never gets, so a customer who had just paid got
        'payment_required' and the plan page reopened the paywall (BB, 1 Dec 2026)."""
        sub = session.get("jb_sub")
        if sub:
            return sub
        jobs = session.get("jb_jobs") or {}
        key = soc or session.get("jb_soc")     # only the job asked about; a buy unlocks just that job
        if key in _demo_socs():
            return "tier2"     # demo job: the full paid result, free to anyone (BB 26 Dec 2026)
        if key and isinstance(jobs, dict) and key in jobs:
            return jobs[key]
        return session.get("jb_tier", "free")   # older sessions that still carry a global tier

    def _apply_entitlement(tier, period, soc):
        """Grant access from a completed checkout. A SUBSCRIPTION (monthly/yearly) opens every
        job; a ONE-TIME purchase unlocks only the job it bought. Unknown period is treated as
        one-time (cash-flow-safe); such a buyer can still restore or re-check that job."""
        session.permanent = True
        if period in ("monthly", "yearly"):
            session["jb_sub"] = tier
        else:
            jobs = dict(session.get("jb_jobs") or {})
            if soc:
                jobs[soc] = tier
            session["jb_jobs"] = jobs

    @app.context_processor
    def _inject():
        from . import payments as pay
        from . import geo
        ads = geo.pixels_allowed(request)     # no advertising pixel in the UK or EEA (consent rules)
        ads = ads and request.args.get("from") != "college"     # nor on Privacy, Terms or Methodology opened from a college page
        no_sale = not geo.sale_allowed(request)
        return {"noindex": noindex, "no_sale": no_sale,
                "stripe_enabled": pay.configured(),
                "stripe_pk": pay.publishable_key(),
                "entitlement": _effective_entitlement(),
                # How many OTHER jobs this visitor has already unlocked one-time. Lets the paywall
                # greet a returning buyer honestly ("you've unlocked N, this is a different one")
                # instead of looking identical to a first-time wall, which can feel like a con.
                "prior_unlocks": len(session.get("jb_jobs") or {}),
                # Ad-platform tags (Meta Pixel, Google Ads). Dormant until the IDs are set as
                # env vars, so nothing loads or changes on the site until an ad account exists.
                "meta_pixel_id": os.environ.get("JOBCAST_META_PIXEL_ID", "") if ads else "",
                "google_ads_id": os.environ.get("JOBCAST_GOOGLE_ADS_ID", "") if ads else "",
                "google_conversion_label": os.environ.get("JOBCAST_GOOGLE_CONVERSION_LABEL", ""),
                # TikTok ad account is live, so default to the real pixel id (it is public,
                # exposed client-side anyway); an env var still overrides it if ever needed.
                "tiktok_pixel_id": os.environ.get("JOBCAST_TIKTOK_PIXEL_ID", "DC0Q5RRC77U1GN73IRC0") if ads else "",
                # Consumer-facing name for the 0-100 rating. One place to change it.
                "rating_label": "Job Extinction Risk",
                # Support inbox shown on the help page and used by the contact form.
                "support_email": brand.support_email(),
                # The public name (server/brand.py). Pages still say JobBreak in their text; the
                # _brand_pages hook below writes the current name over it on the way out.
                "brand": brand.name(), "brand_head": brand.current()["head"],
                "brand_tail": brand.current()["tail"], "brand_icon": brand.current()["icon"],
                "brand_mark": brand.current()["mark"], "brand_student_mark": brand.current()["student_mark"],
                "brand_was": brand.KEEP_OLD if brand.current()["was"] else ""}

    @app.after_request
    def _brand_pages(resp):
        """Show the current name on every page (no change while the name is JobBreak)."""
        if resp.mimetype == "text/html" and not resp.direct_passthrough and (
                brand.current()["was"]):
            body = resp.get_data(as_text=True)
            new = brand.apply(body)
            if new is not body:
                resp.set_data(new)
        # A second name running at its own address beside the main one (wereinai.com before the
        # move): keep search engines on the main address until the old addresses forward to it.
        host = (request.host or "").split(":")[0].lower()
        here = brand.by_host(host)
        if primary_host and here and here["host"] != primary_host:
            resp.headers["X-Robots-Tag"] = "noindex"
        return resp

    @app.after_request
    def _track(resp):
        """First-party page-view analytics. Best-effort; never breaks a response."""
        try:
            if request.method != "GET" or resp.status_code != 200:
                return resp
            if not (resp.content_type or "").startswith("text/html"):
                return resp
            p = request.path or "/"
            if (p.startswith(("/static", "/webhooks", "/tasks", "/v1", "/admin", "/college/", "/school/"))   # colleges count their own use; school pages are never counted
                    or p in ("/robots.txt", "/sitemap.xml", "/sw.js", "/manifest.webmanifest", "/login")
                    or p.endswith("card.png")):
                return resp
            ua = request.headers.get("User-Agent", "")
            ual = ua.lower()
            if any(b in ual for b in ("bot", "spider", "crawl", "slurp", "bingpreview",
                                      "facebookexternalhit", "headless", "python-", "curl", "wget")):
                return resp
            import hashlib
            from urllib.parse import urlparse
            xff = request.headers.get("X-Forwarded-For", "")
            ip = (xff.split(",")[0].strip() if xff else (request.remote_addr or ""))
            day = time.strftime("%Y-%m-%d", time.gmtime())
            vid = hashlib.sha256(f"{ip}|{ua}|{day}|{app.secret_key}".encode("utf-8", "ignore")).hexdigest()[:16]
            ref_host = ""
            r = request.referrer or ""
            if r:
                try:
                    h = urlparse(r).netloc.lower()
                    if h and h != (request.host or "").lower():
                        ref_host = h
                except Exception:
                    ref_host = ""
            from . import analytics_store as an
            from . import geo
            an.record(p, ref_host, vid, country=geo.visitor_country(request))
        except Exception:
            pass
        return resp

    def tier_from_request() -> str:
        header = engine.tiers.get("dev_plan_header", "X-Plan")
        if os.environ.get("JOBCAST_DEV_PLAN_HEADER") == "1":
            requested = request.headers.get(header)
            if requested and any(t["id"] == requested for t in engine.tiers["tiers"]):
                return requested
        return engine.tiers.get("default_tier", "free")

    # ---- JSON API (see contracts/api.md) --------------------------------
    @app.get("/v1/health")
    def health():
        return jsonify({
            "app": "jobcast",
            "version": VERSION,
            "licensed": engine.snapshot.licensed,
            "data_source": engine.snapshot.snapshot_id,
            "snapshot_date": engine.snapshot.snapshot_date,
        })

    @app.get("/dev/jobo")
    def dev_jobo():
        """Unlinked preview of the jointed Jobo rig in every mode (for checking the animation)."""
        from flask import render_template_string
        return render_template_string(
            '{% from "_jobo.html" import jobo, jobo_css %}<!doctype html><meta charset=utf-8>'
            '<meta name="robots" content="noindex"><title>Jobo</title>{{ jobo_css() }}'
            '<body style="font:15px system-ui;background:#f2f5f9;margin:0;padding:24px">'
            '<div style="display:flex;flex-wrap:wrap;gap:36px">'
            '{% for m in ["breakdance", "rofl", "still"] %}<div style="text-align:center">'
            '{{ jobo(m, size=260) }}<div>{{ m }}</div></div>{% endfor %}</div>')

    @app.get("/dev/reset")
    def dev_reset():
        """Testing helper: drop this browser's paid/student entitlement so the free
        flow (score -> paywall) is visible again. Clears server session + client
        storage, then bounces home. Unlinked on purpose; only affects the caller's
        own session, never anyone else's."""
        for _k in ("jb_tier", "jb_soc", "jb_jobs", "jb_sub"):
            session.pop(_k, None)
        return Response(
            "<!doctype html><meta charset=utf-8><title>Reset to free</title>"
            "<body style=\"font:16px system-ui;background:#0e1620;color:#eaf1f9;"
            "display:flex;align-items:center;justify-content:center;height:100vh;margin:0\">"
            "Reset to a free session. Taking you to the start..."
            "<script>try{sessionStorage.clear();localStorage.clear();}catch(e){}"
            "setTimeout(function(){location.replace('/');},500);</script>",
            mimetype="text/html")

    @app.get("/v1/suggest")
    def suggest():
        q = request.args.get("q", "")
        return jsonify({"query": q, "suggestions": engine.snapshot.suggest_titles(q)})

    def _level_open(soc):
        """True when this visitor may see this job's level: payments off (preview), the score is free,
        a demo job, or a paid tier for this job. Students without a paid tier do not (26 Dec 2026)."""
        from . import payments as pay
        if not pay.configured() or SCORE_FREE or soc in [s for s, _ in FREE_SAMPLES]:
            return True
        ent = _entitlement_for(soc)
        return bool(ent) and ent not in ("free", "student")

    def _strip_levels(result):
        """Remove every level and exposure figure from an API answer (BB 26 Dec 2026: "no more free
        scores"). Task names, sources and safer-move job titles stay: that is the basic information."""
        for k in ("base_level", "base_exposure", "exposure", "exposure_range", "snapshot", "timeline",
                  "key_drivers", "wages", "strategies", "geo"):
            result.pop(k, None)
        result["tasks"] = [{"name": t.get("name")} for t in (result.get("tasks") or []) if isinstance(t, dict)]
        result["adjacent_lower_risk"] = [{"soc": a.get("soc"), "title": a.get("title")}
                                         for a in (result.get("adjacent_lower_risk") or []) if isinstance(a, dict)]
        result["locked"] = True
        return result

    @app.post("/v1/assess")
    def api_assess():
        source = request.get_json(silent=True) or request.form
        result = engine.assess(profile_from(source))
        if result.get("ok") and not _level_open((result.get("occupation") or {}).get("soc")):
            result = _strip_levels(result)
        return jsonify(result), (200 if result.get("ok") else 404)

    @app.post("/v1/whatif")
    def api_whatif():
        body = request.get_json(silent=True) or {}
        profile = profile_from(body.get("profile", {}))
        result = engine.what_if(profile, body.get("overrides", {}))
        base = result.get("baseline") if isinstance(result, dict) else None
        soc = ((base or {}).get("occupation") or {}).get("soc") if isinstance(base, dict) else None
        if soc is None or not _level_open(soc):
            return jsonify({"ok": False, "error": "payment_required", "locked": True}), 402
        return jsonify(result)

    @app.post("/v1/plan")
    def api_plan():
        source = request.get_json(silent=True) or request.form
        result = engine.mitigation_plan(profile_from(source), tier_from_request())
        return jsonify(result)

    @app.post("/v1/advice")
    def api_advice():
        body = request.get_json(silent=True) or request.form
        profile = profile_from(body)
        assessment = engine.assess(profile)
        if not assessment.get("ok"):
            return jsonify({"ok": False, "error": "occupation_not_found"}), 404
        tier = (body.get("tier") or "tier2") if hasattr(body, "get") else "tier2"
        # When payments are live, a paid tier requires an entitlement from a completed
        # checkout. With Stripe unconfigured (preview), this gate is skipped so the demo
        # still generates plans at any tier.
        from . import payments as pay
        if pay.configured() and tier != "free":
            ent = _entitlement_for((assessment.get("occupation") or {}).get("soc"))
            if pay.TIER_RANK.get(ent, 0) < pay.TIER_RANK.get(tier, 0):
                return jsonify({"ok": False, "error": "payment_required", "tier": tier}), 402
        from . import advice as advice_mod

        # Reuse a cached plan for a similar profile when we have a fresh one.
        sig = _plan_signature(assessment, profile, tier)
        hit = _cache_get(sig)
        if hit:
            return jsonify({**hit["result"], "cached": True})

        ai = advice_mod.generate_plan(assessment, asdict(profile), tier=tier)
        if ai and ai.get("steps"):
            result = {"ok": True, "source": "ai", "strategies": ai["steps"],
                      "sources": ai.get("sources", [])}
            _cache_put(sig, result)
            return jsonify({**result, "cached": False})
        n = advice_mod.TIER_N.get(tier, 3)
        return jsonify({"ok": True, "source": "rules",
                        "strategies": assessment.get("strategies", [])[:n], "sources": []})

    @app.post("/v1/green")
    def api_green():
        """The paid payoff: a safer, reachable 'green' career the person already qualifies for,
        matched from their skills. Data-driven (O*NET adjacency + core-task overlap x the engine's
        automation scores); no language model is involved in the match or the numbers. Gated to a
        paid entitlement when billing is live, like /v1/advice."""
        body = request.get_json(silent=True) or request.form
        # skills may arrive as a list (JSON) or a comma string (form); normalise before building
        # the profile, whose skills field is a plain string.
        raw_skills = body.get("skills") if hasattr(body, "get") else None
        if isinstance(raw_skills, list):
            skills = [str(s).strip() for s in raw_skills if str(s).strip()]
        elif isinstance(raw_skills, str):
            skills = [s.strip() for s in raw_skills.split(",") if s.strip()]
        else:
            skills = None
        src = {k: v for k, v in (body.items() if hasattr(body, "items") else [])}
        src["skills"] = ", ".join(skills) if skills else ""
        profile = profile_from(src)
        if not (profile.title or "").strip():
            return jsonify({"ok": False, "error": "missing_title"}), 400
        from . import payments as pay
        if pay.configured():
            a = engine.assess(profile)          # the job this match is for, from the title sent
            occ_soc = (a.get("occupation") or {}).get("soc") if a.get("ok") else None
            ent = _entitlement_for(occ_soc)
            if pay.TIER_RANK.get(ent, 0) < pay.TIER_RANK.get("tier2", 2):
                return jsonify({"ok": False, "error": "payment_required", "tier": "tier2"}), 402
        result = engine.green_option(profile, user_skills=skills, n=3)
        if not result.get("ok"):
            return jsonify(result), 404
        # Attach the display currency so the client formats pay correctly (matches assess()).
        from riskcore import countries
        cur = countries.currency(countries.resolve(profile.country or getattr(g, "country", None)))
        result["currency"] = {"symbol": cur["symbol"], "period": cur["period"]}
        return jsonify(result)

    # ---- HTML pages -----------------------------------------------------
    def _occupations():
        return [{"soc": o["soc"], "title": o["title"]}
                for o in engine.snapshot.all_occupations()]

    def _rankings(n=20):
        scored = []
        for o in engine.snapshot.all_occupations():
            base = round(engine.display_exposure(o))   # display rescale, same as the result-page headline
            scored.append({"soc": o["soc"], "title": o["title"], "base": base,
                           "level": engine.resilience_level(base)})   # flipped 1-10 (10=safe)
        most = sorted(scored, key=lambda x: -x["base"])[:n]
        least = sorted(scored, key=lambda x: x["base"])[:n]
        return most, least

    # Result-page side panels: cheeky "famous jobs" with their real Levels, plus what people are
    # checking today. Every Level comes from the engine (no invented numbers); cached for a minute.
    _SIDE_SAFE = [("39-4031.00", "Morticians"), ("29-1218.00", "Gynecologists"),
                  ("31-9011.00", "Massage therapists"), ("21-2011.00", "Clergy"),
                  ("35-3011.00", "Bartenders"), ("27-2031.00", "Exotic dancers")]
    _SIDE_MENU = [("13-2099.01", "Wall Street quants"), ("43-9081.00", "Proofreaders"),
                  ("11-1031.00", "Politicians"), ("27-3043.00", "Writers"),
                  ("41-9041.00", "Telemarketers")]
    _side_cache = {"ts": 0.0, "data": None}

    def _level_of(soc):
        occ = engine.snapshot.occupation(soc)
        if occ is None:
            return None
        return engine.resilience_level(round(engine.display_exposure(occ)))

    def side_panels():
        import time as _t
        if _side_cache["data"] is not None and _t.time() - _side_cache["ts"] < 60:
            return _side_cache["data"]
        def rows(pairs):
            out = []
            for soc, label in pairs:
                lv = _level_of(soc)
                if lv is not None:
                    out.append({"soc": soc, "label": label, "level": lv})
            return out
        trending = []
        try:
            from . import analytics_store as an
            for days in (1, 7):
                for j in an.top_jobs(days=days, limit=12):
                    lv = _level_of(j["soc"])
                    if lv is None or any(t["soc"] == j["soc"] for t in trending):
                        continue
                    trending.append({"soc": j["soc"], "label": j["title"], "level": lv})
                    if len(trending) >= 6:
                        break
                if len(trending) >= 6:
                    break
        except Exception:
            trending = []
        data = {"safe": rows(_SIDE_SAFE), "menu": rows(_SIDE_MENU), "trending": trending}
        _side_cache.update(ts=_t.time(), data=data)
        return data

    app.jinja_env.globals["side_panels"] = side_panels

    def usd(text):
        """Prices are charged in US dollars. A Canadian reads a bare $ as their own, so mark it US$."""
        from flask import g
        from markupsafe import Markup
        from . import geo
        if not geo.mark_us_dollars(request, getattr(g, "country", "us")):
            return text
        out = re.sub(r"(?<![A-Za-z])\$(?=\d)", "US$", str(text))
        return Markup(out) if isinstance(text, Markup) else out

    # pass_context matters: without it Jinja works out {{ "$2.99" | usd }} once, when the template is
    # compiled, and every later visitor gets the first visitor's currency mark.
    from jinja2 import pass_context
    app.jinja_env.filters["usd"] = pass_context(lambda ctx, text: usd(text))

    def offer():
        from . import payments as _pay
        o = _pay.offer_info()
        return dict(o, price=usd(o["price"]), regular=usd(o["regular"]))

    app.jinja_env.globals["offer"] = offer
    # Jane, the worked example (BB 30 Nov: keep her): shown on the locked score screen as the free
    # example of what the paid result looks like, since the visitor's own level is now paid.
    app.jinja_env.globals["jane"] = jane_demo

    # Three sample jobs whose score stays free while everyone else's is paid (BB 30 Nov 2026). The
    # site's own search maps "exotic dancer" to Dancers and "doctor" to Family Medicine Physicians.
    # 26 Dec 2026 (BB): "the exotic dancer should be taken out", "lets keep politicians, fisherman, polic officer",
    # "anyone should see the demo scores". Every other level is paid, for students too ("generic students not anymore").
    FREE_SAMPLES = [("11-1031.00", "Politician"), ("45-3031.00", "Fisherman"), ("33-3051.00", "Police officer")]
    _free_cache = {}

    def free_samples():
        if "rows" not in _free_cache:
            rows = []
            for soc, label in FREE_SAMPLES:
                # Same path as the job page itself (engine.assess on the title), so the number on
                # the link always matches the number on the page it opens.
                occ = engine.snapshot.occupation(soc)
                lv = engine.assess(Profile(title=occ["title"])).get("base_level") if occ is not None else None
                if lv is not None:
                    rows.append({"soc": soc, "label": label, "level": lv})
            _free_cache["rows"] = rows
        return _free_cache["rows"]

    app.jinja_env.globals["free_samples"] = free_samples
    app.jinja_env.globals["free_sample_socs"] = [soc for soc, _ in FREE_SAMPLES]
    # Plan B (BB, 4 Dec 2026: "Yes, start Plan B", docs/PLAN-B-2026-12-04.md): every visitor's own
    # level is shown free again on screen 3, and the personal plan stays paid. The locked score had
    # about 500 views and no sales. Set False to lock the score again (the 30 Nov behaviour).
    app.jinja_env.globals["score_free"] = SCORE_FREE

    # Paywall preview: the real shape of what the paid plan holds for this job, so the free page
    # can show it blurred (their own tasks, their year, their safer direction) without revealing
    # the paid detail. Only counts and Levels leave here; the safer job's NAME never does.
    _peek_cache = {}

    def plan_peek(soc):
        if not soc:
            return None
        if soc in _peek_cache:
            return _peek_cache[soc]
        out = None
        try:
            occ = engine.snapshot.occupation(soc)
            if occ is not None:
                gopt = engine.green_option(Profile(title=occ["title"]), n=1)
                tgt = (gopt.get("targets") or [None])[0]
                out = {"safer_than_pct": gopt.get("safer_than_pct")}
                if gopt.get("has_green") and tgt and not tgt.get("soft"):
                    out.update(green=True, level=tgt.get("max_level"),
                               k=tgt.get("qualified_k"), m=tgt.get("qualified_m"))
        except Exception:
            out = None
        if len(_peek_cache) > 3000:
            _peek_cache.clear()
        _peek_cache[soc] = out
        return out

    app.jinja_env.globals["plan_peek"] = plan_peek

    # ---- People behind the scores: BLS OEWS employment + BLS Employment Projections, per job and
    # across the US. One row per 6-digit SOC (O*NET detail codes share their parent's BLS count, so
    # counting each would double-count). Level = the same engine Level shown everywhere else.
    _wf_cache = {}

    def workforce():
        if _wf_cache:
            return _wf_cache
        fam = {f["code"]: f["name"] for f in engine.snapshot.families()}
        groups = {}
        for o in engine.snapshot.all_occupations():
            groups.setdefault(o.get("soc6") or o["soc"][:7], []).append(o)
        rows, by6 = [], {}
        for s6, occs in groups.items():
            o = next((x for x in occs if x["soc"].endswith(".00")), occs[0])
            emp = o.get("employment_national")
            lvl = engine.resilience_level(round(engine.display_exposure(o)))
            by6[s6] = {"emp": emp, "proj": o.get("projection_pct"), "shared": len(occs) > 1,
                       "group_title": o["title"], "level": lvl}
            if emp:
                rows.append({"soc": o["soc"], "title": o["title"], "level": lvl, "emp": emp,
                             "proj": o.get("projection_pct"), "sector": fam.get(o["soc"][:2], "Other")})
        total = sum(r["emp"] for r in rows)
        bands = {"low": 0, "mid": 0, "high": 0}
        sectors = {}
        for r in rows:
            b = "low" if r["level"] <= 3 else ("mid" if r["level"] <= 6 else "high")
            bands[b] += r["emp"]
            if b == "low":
                sectors[r["sector"]] = sectors.get(r["sector"], 0) + r["emp"]
        sec = sorted(sectors.items(), key=lambda kv: -kv[1])
        sec = sec[:5] + ([("Everything else", sum(v for _, v in sec[5:]))] if len(sec) > 5 else [])
        fil = sorted([r for r in rows if r["level"] <= 3 and r["proj"] is not None and r["proj"] < 0],
                     key=lambda r: -r["emp"])
        for r in fil:
            r["change"] = round(r["emp"] * r["proj"] / 100)
        # "Goners": Level 1-2 AND the steepest BLS-projected declines (min 25,000 people), with short
        # readable names for the long official titles.
        short = {"43-9021": "Data entry clerks", "51-5113": "Print binders", "43-3051": "Payroll clerks",
                 "51-6021": "Garment pressers", "51-5111": "Prepress technicians", "53-7063": "Machine feeders",
                 "51-4033": "Metal grinders and polishers", "51-4031": "Press machine operators",
                 "51-6064": "Textile machine operators", "51-4193": "Plating machine operators",
                 "51-9161": "CNC machine operators", "51-4111": "Tool and die makers",
                 "51-4122": "Welding machine operators", "51-4023": "Rolling machine operators",
                 "27-3043": "Writers", "43-9061": "Office clerks", "43-4051": "Customer service reps"}
        gon = sorted([r for r in rows if r["level"] <= 2 and r["proj"] is not None and r["proj"] < 0 and r["emp"] >= 25000],
                     key=lambda r: r["proj"])[:6]
        goners = [dict(r, short=short.get(r["soc"][:7], r["title"].split(",")[0]),
                       char=(Path(app.static_folder) / "chars" / f"{r['soc']}.webp").exists()) for r in gon]
        _wf_cache.update(total=total, bands=bands, sectors=sec, by6=by6, goners=goners,
                         first=fil[:10], first_n=len(fil), first_people=sum(r["emp"] for r in fil),
                         first_change=sum(r["change"] for r in fil))
        return _wf_cache

    def job_people(soc):
        """{emp, share, proj, change, shared, group_title} for one job, or None when BLS has no count."""
        occ = engine.snapshot.occupation(soc or "")
        if occ is None:
            return None
        wf = workforce()
        g = wf["by6"].get(occ.get("soc6") or occ["soc"][:7])
        if not g or not g["emp"]:
            return None
        emp, proj = g["emp"], g["proj"]
        return {"emp": emp, "share": 100.0 * emp / wf["total"], "proj": proj,
                "change": round(emp * proj / 100) if proj is not None else None,
                "shared": g["shared"] and not occ["soc"].endswith(".00"), "group_title": g["group_title"]}

    def people_fmt(n, short=False):
        """3089410 -> '3.1 million' ('3.1M' short); 138012 -> '138,000'; 8130 -> '8,100'."""
        if n is None:
            return ""
        n = abs(n)
        if n >= 1_000_000:
            return ("%.1fM" if short else "%.1f million") % (n / 1_000_000)
        if short and n >= 1000:
            return "%dK" % round(n / 1000)
        if n >= 10_000:
            return "{:,}".format(int(round(n, -3)))
        if n >= 1000:
            return "{:,}".format(int(round(n, -2)))
        return "{:,}".format(int(n))

    # Landing drill-down: career fields (SOC major groups) -> the job types inside each one.
    _FIELD_NAMES = {
        "11": "Management", "13": "Business and finance", "15": "Computers and tech", "17": "Engineering",
        "19": "Science", "21": "Social services", "23": "Legal", "25": "Teaching and education",
        "27": "Arts, media and sports", "29": "Healthcare", "31": "Healthcare support",
        "33": "Police, fire and security", "35": "Food and restaurants", "37": "Cleaning and grounds",
        "39": "Personal care and service", "41": "Sales and retail", "43": "Office and admin",
        "45": "Farming and fishing", "47": "Construction", "49": "Repair and maintenance",
        "51": "Factory and production", "53": "Transport and warehouse", "55": "Military"}
    _fields_cache = {}

    def job_fields():
        if "list" in _fields_cache:
            return _fields_cache["list"]
        wf = workforce()
        out = []
        for f in engine.snapshot.families():
            seen6, people = set(), 0
            for j in f["jobs"]:
                occ = engine.snapshot.occupation(j["soc"])
                s6 = (occ or {}).get("soc6") or j["soc"][:7]
                if s6 in seen6:
                    continue
                seen6.add(s6)
                people += (wf["by6"].get(s6) or {}).get("emp") or 0
            out.append({"code": f["code"], "name": _FIELD_NAMES.get(f["code"], f["name"]),
                        "official": f["name"], "n": len(f["jobs"]), "people": people})
        out.sort(key=lambda x: -x["people"])
        _fields_cache["list"] = out
        return out

    @app.get("/v1/field/<code>")
    def api_field(code):
        """Job types inside one career field, biggest first (BLS employment), for the landing drill-down."""
        fam = next((f for f in engine.snapshot.families() if f["code"] == code), None)
        if fam is None:
            return jsonify({"ok": False, "error": "unknown_field"}), 404
        jobs = []
        for j in fam["jobs"]:
            jp = job_people(j["soc"])
            parts = j["title"].split(",")
            # Trim only trailing qualifiers ("..., Except X", "..., All Other", "..., General");
            # a comma list like "Shipping, Receiving, and Inventory Clerks" keeps its full title.
            qual = len(parts) > 1 and parts[1].strip().split(" ")[0] in ("Except", "All", "General", "Including")
            jobs.append({"soc": j["soc"], "title": (parts[0] if qual else j["title"]).strip(),
                         "ppl": people_fmt(jp["emp"], short=True) if jp else "", "emp": (jp or {}).get("emp") or 0})
        jobs.sort(key=lambda x: -x["emp"])
        for x in jobs:
            x.pop("emp", None)
        return jsonify({"ok": True, "code": code, "name": _FIELD_NAMES.get(code, fam["name"]), "jobs": jobs})

    @app.post("/v1/seen")
    def api_seen():
        """A real browser viewed a job's score (sent by the result page's script, which bots do
        not run). Records the job only (no personal data) so the 'just checked' feed is real."""
        body = request.get_json(silent=True) or {}
        soc = str(body.get("soc") or "")[:12]
        occ = engine.snapshot.occupation(soc)
        if occ is None:
            return ("", 204)
        try:
            from . import analytics_store as an
            an.record_assessment(occ["soc"], occ["title"], round(engine.display_exposure(occ)), "seen")
            _recent_cache.clear()
        except Exception:
            pass
        return ("", 204)

    _recent_cache = {}

    @app.get("/v1/recent")
    def api_recent():
        """Jobs people really checked in the last 24 hours, newest first: short name, Level and
        minutes ago. Powers the landing 'someone just checked' feed (FOMO + rubbernecking)."""
        import time as _t
        now = _t.time()
        if _recent_cache.get("ts") and now - _recent_cache["ts"] < 30:
            return jsonify(_recent_cache["data"])
        from . import analytics_store as an
        items = []
        for r in an.recent_checks(hours=24, limit=12):
            occ = engine.snapshot.occupation(r["soc"])
            if occ is None:
                continue
            parts = occ["title"].split(",")
            qual = len(parts) > 1 and parts[1].strip().split(" ")[0] in ("Except", "All", "General", "Including")
            items.append({"soc": occ["soc"], "title": (parts[0] if qual else occ["title"]).strip(),
                          # Only the three demo jobs carry a level (BB, 27 Dec 2026: no free levels).
                          "level": engine.resilience_level(round(engine.display_exposure(occ)))
                                   if occ["soc"] in _demo_socs() else None,
                          "mins": max(1, int((now - r["ts"]) // 60))})
        data = {"ok": True, "items": items}
        _recent_cache.update(ts=now, data=data)
        return jsonify(data)

    def checks_this_week(soc):
        try:
            from . import analytics_store as an
            return an.checks_for(soc, days=7)
        except Exception:
            return 0

    app.jinja_env.globals["checks_this_week"] = checks_this_week
    app.jinja_env.globals["job_fields"] = job_fields
    app.jinja_env.globals["workforce"] = workforce
    app.jinja_env.globals["job_people"] = job_people
    app.jinja_env.filters["ppl"] = people_fmt

    # "Guess the Level" home-page game: attention-grabbing jobs (never boring ones), each scored
    # live by the engine. The label is the fun name; the official O*NET category is shown on reveal.
    _GAME_POOL = [
        ("39-3011.00", "Casino dealers"), ("33-3021.00", "Detectives"), ("27-2091.00", "DJs"),
        ("23-1023.00", "Judges"), ("21-2011.00", "Priests and pastors"), ("33-3051.00", "Police officers"),
        ("33-2011.00", "Firefighters"), ("35-1011.00", "Chefs"), ("53-2031.00", "Flight attendants"),
        ("29-1218.00", "Gynecologists"), ("29-1229.03", "Urologists"), ("29-1021.00", "Dentists"),
        ("11-1011.00", "CEOs"), ("23-1011.00", "Lawyers"), ("27-3043.00", "Writers"),
        ("27-2011.00", "Actors"), ("11-1031.00", "Politicians"), ("27-3023.00", "Journalists"),
        ("35-3031.00", "Waiters"), ("53-5021.00", "Ship captains"), ("43-5052.00", "Mail carriers"),
        ("11-9013.00", "Farmers"), ("29-1141.00", "Nurses"), ("25-2021.00", "Teachers"),
        ("47-2061.00", "Construction workers"), ("39-6012.00", "Concierges"),
    ]
    _game_cache = {"ts": 0.0, "data": None}

    def game_pool():
        import time as _t
        if _game_cache["data"] is not None and _t.time() - _game_cache["ts"] < 300:
            return _game_cache["data"]
        out = []
        char_dir = Path(app.static_folder) / "chars"
        for soc, label in _GAME_POOL:
            occ = engine.snapshot.occupation(soc)
            if occ is None or not (char_dir / f"{soc}.webp").exists():
                continue   # only jobs with a 3D character play in the game
            jp = job_people(soc)
            out.append({"soc": soc, "label": label, "cat": occ["title"],
                        "level": engine.resilience_level(round(engine.display_exposure(occ))),
                        "ppl": people_fmt(jp["emp"], short=True) if jp else ""})
        _game_cache.update(ts=_t.time(), data=out)
        return out

    app.jinja_env.globals["game_pool"] = game_pool

    def _fighter(soc):
        """One side of a Job battle: real engine numbers for an occupation (None if unknown)."""
        occ = engine.snapshot.occupation((soc or "").strip())
        if occ is None:
            return None
        base = round(engine.display_exposure(occ))
        label = next((l for s, l in _GAME_POOL if s == occ["soc"]), occ["title"])
        if occ["soc"] == "27-2031.00":
            label = "Dancers"   # someone battling as a ballet or stage dancer should not be relabelled
        return {"soc": occ["soc"], "title": occ["title"], "label": label, "base": base,
                "level": engine.resilience_level(base), "safer_pct": max(0, min(100, 100 - base)),
                "char": (Path(app.static_folder) / "chars" / f"{occ['soc']}.webp").exists(),
                "people": job_people(occ["soc"])}

    @app.get("/battle")
    def battle():
        """Job battle: two jobs head to head on their real AI Resilience Levels, shareable by URL."""
        a, b = _fighter(request.args.get("a")), _fighter(request.args.get("b"))
        if a and b and a["soc"] == b["soc"]:
            b = None
        return render_template("battle.html", a=a, b=b, version=VERSION,
                               matchups=[("11-1031.00", "39-3011.00"), ("11-1011.00", "27-2091.00"),
                                         ("23-1011.00", "33-3021.00"), ("27-3043.00", "35-1011.00"),
                                         ("23-1023.00", "21-2011.00"), ("27-3023.00", "33-2011.00")],
                               names={s: l for s, l in _GAME_POOL})

    @app.get("/")
    def index():
        most, least = _rankings()
        from . import ticker as _ticker
        return render_template("index.html", version=VERSION, licensed=engine.snapshot.licensed,
                               occupations=_occupations(), families=engine.snapshot.families(),
                               most_exposed=most, least_exposed=least, jane=jane_demo,
                               signals=_ticker.signals(),
                               notice=engine.snapshot.data.get("development_notice"))

    @app.post("/assess")
    def assess_page():
        profile = profile_from(request.form)
        result = engine.assess(profile)
        if not result.get("ok"):
            most, least = _rankings()
            return render_template("index.html", version=VERSION, error=result,
                                   occupations=_occupations(), families=engine.snapshot.families(),
                                   most_exposed=most, least_exposed=least,
                                   licensed=engine.snapshot.licensed,
                                   notice=engine.snapshot.data.get("development_notice")), 404
        soc = (result.get("occupation") or {}).get("soc")
        if soc:
            session["jb_soc"] = soc          # so a later "notify me" / checkout watches this job
        # Log the search (data-only: job + score + how the safer-move match resolved) so we can
        # see demand and where the green payoff lands. Best-effort; never blocks the render.
        try:
            g = engine.green_option(profile, n=1)
            gstate = ("green" if g.get("has_green") else "soft" if g.get("soft_only")
                      else "low" if g.get("already_low") else "none")
            from . import analytics_store as an
            an.record_assessment(soc, (result.get("occupation") or {}).get("title", ""),
                                 result.get("base_exposure"), gstate)
        except Exception:
            pass
        # Off-list careers: when the typed title clearly isn't the matched occupation name,
        # tell the user we scored the closest career we track (keeps the number defensible).
        typed = (profile.title or "").strip()
        occ_title = (result.get("occupation") or {}).get("title", "")
        tl, ol = typed.lower(), occ_title.lower()
        closest_match = occ_title if (typed and tl not in ol and ol not in tl) else None
        return render_template("result.html", r=result, profile=profile,
                               profile_json=json.dumps(asdict(profile)), version=VERSION,
                               closest_match=closest_match, typed_title=typed,
                               licensed=engine.snapshot.licensed)

    @app.get("/plan")
    def plan_landing():
        """Where a paid customer lands to build their safe-career plan. We only persist the job
        they were on (no accounts), so we rebuild the result for that occupation and open the
        skills capture that powers the green-option match. If no job is in the session, send
        them home to check one."""
        soc = session.get("jb_soc")
        occ = engine.snapshot.occupation(soc) if soc else None
        if occ is None:
            return redirect(url_for("index"))
        prof = Profile(title=occ["title"], country=getattr(g, "country", None))
        result = engine.assess(prof)
        if not result.get("ok"):
            return redirect(url_for("index"))
        return render_template("result.html", r=result, profile=prof,
                               profile_json=json.dumps(asdict(prof)), version=VERSION,
                               licensed=engine.snapshot.licensed, start_skills=True)

    @app.get("/jobs")
    def browse_jobs():
        # No scores on this page (BB, 1 Dec 2026: the score stays locked). Each job carries only its
        # place in the risk order ("r", 0 = most exposed) so the list can still sort by risk; the
        # number itself is not sent to the browser.
        occs = sorted(engine.snapshot.all_occupations(),
                      key=lambda o: (-engine.display_exposure(o), o["title"]))
        # Pay is the visitor's own country's. A job with no local figure shows none, never US dollars.
        from riskcore import countries
        from . import geo
        code = getattr(g, "country", countries.DEFAULT)
        local = code in geo.LOCAL
        jobs = []
        for i, o in enumerate(occs):
            pay = geo.local_median(engine, o, code) if local else o.get("median_wage_national")
            row = {"soc": o["soc"], "title": o["title"], "r": i, "wage": pay or 0}
            if local and pay:
                row["p"] = "/" + code
            jobs.append(row)
        return render_template("jobs.html", version=VERSION, licensed=engine.snapshot.licensed,
                               families=engine.snapshot.families(), jobs=jobs,
                               pay_symbol=countries.currency(code)["symbol"])

    _tour_cache = {}  # (soc, country) -> assessment. These pages take no personal input, so the
                      # generic read is identical per occupation and safe to memoize. This is the
                      # viral path (ads and shares link here), so caching it multiplies capacity.
    @app.get("/jobs/<soc>")
    @app.get("/<any(uk, ca):edition>/jobs/<soc>")
    def occupation_page(soc, edition=None):
        """Programmatic SEO page: a generic read for an occupation (no personal inputs).
        /uk/jobs/<soc> and /ca/jobs/<soc> are the local editions, for jobs with local pay."""
        from riskcore import countries
        from . import geo
        occ = engine.snapshot.occupation(soc)
        if occ is None:
            return redirect(url_for("index"))
        # ?country= is the visitor switching country: send them to that edition's own address. An
        # edition without local pay for this job has no page, so it falls back to the main one.
        picked = (request.args.get("country") or "").strip().lower()
        want = picked if picked in countries.COUNTRIES else (edition or None)
        if want:
            target = want if want in geo.LOCAL and geo.local_median(engine, occ, want) else None
            if target != edition:
                from urllib.parse import urlencode
                keep = [(k, v) for k, v in request.args.items(multi=True) if k != "country"]
                return redirect("%s/jobs/%s%s" % ("/" + target if target else "", soc,
                                                  "?" + urlencode(keep) if keep else ""))
        country = getattr(g, "country", None)
        base = request.host_url.rstrip("/").replace("http://", "https://")
        alts = geo.alternates(engine, occ, base)
        own = edition if edition and geo.indexed(engine, occ, edition) else None
        canonical = "%s%s/jobs/%s" % (base, "/" + own if own else "", soc)
        loc = None
        if country in geo.LOCAL:
            med = geo.local_median(engine, occ, country)
            loc = {"place": geo.LOCAL[country]["in"],
                   "pay": "%s%s a year (%s)" % (countries.currency(country)["symbol"], "{:,}".format(round(med)),
                                                geo.LOCAL[country]["pay_note"]) if med else ""}
        prof = Profile(title=occ["title"], country=country)
        key = (soc, country or "us")
        result = _tour_cache.get(key)
        if result is None:
            result = engine.assess(prof)
            if result.get("ok"):
                if len(_tour_cache) > 6000:
                    _tour_cache.clear()
                _tour_cache[key] = result
        session["jb_soc"] = soc              # so a "notify me" on this page watches this job
        return render_template("result.html", r=result, profile=prof,
                               version=VERSION, licensed=engine.snapshot.licensed, seo=True,
                               loc=loc, canonical_url=canonical,
                               alternates=alts if (own or not edition) else [])

    @app.get("/jobs/<soc>/card.png")
    def occupation_card(soc):
        """Shareable Open Graph score card (PNG) for an occupation."""
        occ = engine.snapshot.occupation(soc)
        if occ is None:
            from flask import abort
            abort(404)
        result = engine.assess(Profile(title=occ["title"]))
        from . import card as card_mod
        from flask import Response
        png = card_mod.render_card(
            occ["title"], result.get("base_level", 0),
            ((result.get("timeline") or {}).get("band") or {}).get("label", ""),
            # No session here (link previews are fetched by robots), so only the demo jobs print a level.
            locked=not (SCORE_FREE or occ["soc"] in app.jinja_env.globals["free_sample_socs"]))
        return Response(png, mimetype="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})

    @app.post("/resume")
    def parse_resume_route():
        f = request.files.get("file")
        if f is None or not f.filename:
            return jsonify({"ok": False, "error": "no_file"}), 400
        data = f.read()
        if not data:
            return jsonify({"ok": False, "error": "empty"}), 400
        text = resume_parser.extract_text(f.filename, data)
        if not text or not text.strip():
            return jsonify({"ok": False, "error": "no_text",
                            "message": "Could not read that file. Try a .txt or .docx, or fill the form manually."}), 422
        parsed = resume_parser.parse_resume(text, engine.snapshot)
        return jsonify({"ok": True, **parsed})

    @app.get("/students")
    def students():
        fam = request.args.get("field") or None
        z = request.args.get("education")
        max_zone = int(z) if z and z.isdigit() else None
        priority = request.args.get("priority", "balanced")
        careers = engine.future_careers(family=fam, max_zone=max_zone, priority=priority)
        # Decorative, data-driven: a glyph per SOC major group, and a short "time in school"
        # hint per O*NET job zone. Both derive from fields already on each career.
        fam_emoji = {"11": "\U0001F4BC", "13": "\U0001F4CA", "15": "\U0001F4BB", "17": "\U0001F3D7",
                     "19": "\U0001F52C", "21": "\U0001F91D", "23": "⚖", "25": "\U0001F393",
                     "27": "\U0001F3A8", "29": "\U0001FA7A", "31": "\U0001F9D1", "33": "\U0001F6E1",
                     "35": "\U0001F373", "37": "\U0001F9F9", "39": "\U0001F487", "41": "\U0001F6D2",
                     "43": "\U0001F5C2", "45": "\U0001F33E", "47": "\U0001F477", "49": "\U0001F527",
                     "51": "\U0001F3ED", "53": "\U0001F69A"}
        school = {1: "Little to none", 2: "High school", 3: "1-2 yrs after HS",
                  4: "~4 yr degree", 5: "Grad school"}
        for c in careers:
            c["emoji"] = fam_emoji.get((c["soc"] or "")[:2], "\U0001F9ED")
            c["school"] = school.get(c.get("job_zone"), "Varies")
        # Side rails stream resilient careers grouped by the schooling they need, each with
        # its AI-safe score, so students can scan "safe options by education level".
        def _rail(zones):
            out = []
            for o in engine.snapshot.all_occupations():
                zone = o.get("job_zone")
                if zone not in zones:
                    continue
                safe = round(100 - engine.display_exposure(o))   # display rescale (percentile)
                if safe < 55:
                    continue
                out.append({"soc": o["soc"], "title": o["title"], "safe": safe,
                            "school": school.get(zone, "Varies")})
            out.sort(key=lambda x: -x["safe"])
            return out[:16]
        rail_early = _rail({2, 3})      # high school / some college or training
        rail_degree = _rail({4, 5})     # bachelor's / graduate
        most, least = _rankings()       # shared full-screen careers browser (same as home)
        return render_template("students.html", version=VERSION, licensed=engine.snapshot.licensed,
                               careers=careers, families=engine.snapshot.families(),
                               sel_field=fam, sel_zone=z, sel_priority=priority,
                               rail_early=rail_early, rail_degree=rail_degree,
                               most_exposed=most, least_exposed=least)

    @app.get("/students/free")
    def students_free():
        return render_template("students_free.html", step="email",
                               version=VERSION, licensed=engine.snapshot.licensed)

    @app.post("/students/free/request")
    def students_free_request():
        from . import student
        email = (request.form.get("email") or "").strip().lower()
        ok, why = student.eligible(email)
        if not ok:
            return render_template("students_free.html", step="email", error=why,
                                   version=VERSION, licensed=engine.snapshot.licensed)
        code = student.request_code(email)
        if not code:
            return render_template("students_free.html", step="email", error="already_used",
                                   version=VERSION, licensed=engine.snapshot.licensed)
        try:
            from . import emailer
            emailer.send(email, "Your JobBreak student code",
                         "Enter this code to unlock JobBreak free for students: " + code + "\n\n"
                         "It expires in 30 minutes.\n")
        except Exception as e:
            print(f"[student] code email failed: {e}", file=sys.stderr, flush=True)
        return render_template("students_free.html", step="code", email=email,
                               version=VERSION, licensed=engine.snapshot.licensed)

    @app.post("/students/free/verify")
    def students_free_verify():
        from . import student
        email = (request.form.get("email") or "").strip().lower()
        code = (request.form.get("code") or "").strip()
        if student.verify(email, code):
            # Students get GENERIC info only (score + safer-careers), NOT the paid breakdown
            # (funnel-score-then-sale). A 'student' tier is not in TIER_RANK, so it stays below
            # every paid gate; result.html renders the student-generic block for it.
            session["jb_tier"] = "student"
            return redirect("/plan")
        return render_template("students_free.html", step="code", email=email, error="bad_code",
                               version=VERSION, licensed=engine.snapshot.licensed)

    from . import i18n

    @app.before_request
    def _set_lang():
        from flask import g
        from riskcore import countries
        g.lang = i18n.resolve_locale(request.args.get("lang"),
                                     request.cookies.get("jb_lang"),
                                     request.headers.get("Accept-Language", ""))
        from . import geo
        # A local address (/uk/jobs/...) always shows that country. Otherwise: what the visitor
        # picked, then where they are, then the US.
        g.country = countries.resolve(geo.path_country(request.path)
                                      or request.args.get("country")
                                      or request.cookies.get("jb_country")
                                      or geo.detected_country(request))

    @app.context_processor
    def _i18n_ctx():
        from flask import g
        from . import geo
        from riskcore import countries
        lang = getattr(g, "lang", i18n.DEFAULT)
        country = getattr(g, "country", countries.DEFAULT)
        return {"lang": lang, "langs": i18n.LANGS, "t": i18n.translator(lang),
                "country": country, "us_dollars": geo.mark_us_dollars(request, country),
                "countries": {c: v["name"] for c, v in countries.COUNTRIES.items()}}

    @app.after_request
    def _persist_lang(resp):
        from riskcore import countries
        chosen = request.args.get("lang")
        if chosen in i18n.LANGS:
            resp.set_cookie("jb_lang", chosen, max_age=31536000, samesite="Lax")
        chosen_c = request.args.get("country")
        if chosen_c and chosen_c.lower() in countries.COUNTRIES:
            resp.set_cookie("jb_country", chosen_c.lower(), max_age=31536000, samesite="Lax")
        return resp

    @app.after_request
    def _attach_ref_cookie(resp):
        # First-touch referral attribution: a friend landing on ?r=<code> (or the share-link
        # alias ?c=<code>) is tagged for 30 days, so when they later subscribe the checkout
        # carries the referrer (see /checkout). ?c= is what the shareable code links use.
        try:
            r = request.args.get("r") or request.args.get("c")
            if r and r.isalnum() and len(r) <= 16 and not request.cookies.get("jb_ref"):
                resp.set_cookie("jb_ref", r, max_age=60 * 60 * 24 * 30,
                                httponly=True, samesite="Lax")
        except Exception:
            pass
        return resp

    @app.post("/referral")
    def referral_link():
        from . import referrals
        src = request.get_json(silent=True) or request.form
        email = (src.get("email") or "").strip()
        if not EMAIL_RE.match(email) or len(email) > 254:
            return jsonify({"ok": False, "error": "invalid_email"}), 400
        st = referrals.status(email)
        if not st.get("code"):
            return jsonify({"ok": False, "error": "invalid_email"}), 400
        # The share link uses the ?c= alias and a name-forward code, so the copied link carries
        # the app name + url + code together - the code itself advertises JobBreak on every share.
        return jsonify({"ok": True, "link": _visitor_base() + "/?c=" + st["code"],
                        "count": st["count"], "threshold": st["threshold"],
                        "rewarded": st["rewarded"]})

    _paylink_sent = {}   # email -> last send time, so one address is not mailed over and over

    @app.post("/v1/email-link")
    def email_pay_link():
        """'Not now? Email me the link' on the score and pay screen (BB, 1 Dec 2026: email capture
        first). Most visitors are inside TikTok's own browser, where Apple Pay is usually missing and
        visits last seconds. This mails the visitor a link back to this job's pay screen, which opens
        in their normal browser. The address is stored as a watch on this job (same store and
        unsubscribe link as the outlook alerts), which the screen tells them before they send."""
        from . import payments as pay
        from . import emailer, store
        src = request.get_json(silent=True) or request.form
        email = (src.get("email") or "").strip().lower()
        if not EMAIL_RE.match(email) or len(email) > 254:
            return jsonify({"ok": False, "error": "invalid_email"}), 400
        soc = (src.get("soc") or "").strip() or session.get("jb_soc")
        occ = engine.snapshot.occupation(soc) if soc else None
        if occ is None:
            return jsonify({"ok": False, "error": "unknown_job"}), 400
        n = int(session.get("jb_mail_n") or 0)
        now = time.time()
        if n >= 3 or now - _paylink_sent.get(email, 0) < 600:
            return jsonify({"ok": False, "error": "too_many"}), 429
        try:
            from .alerts import outlook
            exp, dem = outlook(occ, engine)
        except Exception:
            exp = dem = None
        try:
            from . import geo
            on_sale = geo.sale_allowed(request)
            # "uk_waitlist": asked to hear when the plan goes on sale where they are (geo.NO_SALE).
            token = store.add_watch(email, soc, source="paylink" if on_sale else "uk_waitlist",
                                    exposure=exp, demand=dem)
        except Exception as e:
            print(f"[paylink] store failed: {e}", file=sys.stderr, flush=True)
            return jsonify({"ok": False, "error": "store"}), 500
        base = _visitor_base()
        unsub = f"{base}/unsubscribe?t={token}"
        title = occ["title"]
        o = offer()
        price = (f"{o['price']} one time until {o['ends_label']} (normally {o['regular']})" if o["active"]
                 else f"{o['price']} one time")
        lvl = None
        if SCORE_FREE:
            try:   # same path as the job page itself, so the emailed level matches the page
                lvl = engine.assess(Profile(title=title)).get("base_level")
            except Exception:
                lvl = None
        if lvl is not None:
            # Plan B (4 Dec 2026): "Email me my result". The level is free, so the email carries it.
            link = f"{base}/jobs/{soc}?utm_source=email&utm_medium=result"
            subject = f"Your JobBreak result: {title}, Level {lvl} of 10"
            if on_sale:
                pitch = ["Want to know what to do about it? Your full plan shows the tasks most exposed to AI, "
                         "the timeline and a safer move you already have skills for.",
                         f"{price}. No subscription. Not useful? Full refund within 14 days, no questions asked."]
            else:
                pitch = []     # the plan is not sold where this visitor is (geo.NO_SALE)
            text = (f"{title}: AI Resilience Level {lvl} of 10 (10 = safe, 1 = extinct).\n\n"
                    f"See it again, and how it was worked out: {link}\n\n"
                    + "".join(p + "\n\n" for p in pitch) +
                    f"We may also email you if this job's outlook changes. Stop these emails: {unsub}\n\n"
                    "JobBreak, " + brand.site() + "\n")
            html = (f'<p><b>{title}</b>: AI Resilience Level <b>{lvl} of 10</b> (10 = safe, 1 = extinct).</p>'
                    f'<p><a href="{link}" style="display:inline-block;background:#e0262b;color:#fff;font-weight:800;'
                    f'padding:12px 20px;border-radius:10px;text-decoration:none">See my result &rsaquo;</a></p>'
                    + "".join(f"<p>{p}</p>" for p in pitch) +
                    '<p style="color:#888;font-size:12px">We may also email you if this job&#39;s outlook changes. '
                    f'<a href="{unsub}">Stop these emails</a>. JobBreak, ' + brand.site() + '</p>')
        elif not on_sale:
            link = f"{base}/jobs/{soc}?utm_source=email&utm_medium=waitlist"
            subject = f"You are on the JobBreak list: {title}"
            text = (f"The JobBreak plan for {title} is not on sale in the UK yet. "
                    "You asked us to email you when it is.\n\n"
                    f"Your job page: {link}\n\n"
                    f"We may also email you if this job's outlook changes. Stop these emails: {unsub}\n\n"
                    "JobBreak, " + brand.site() + "\n")
            html = (f'<p>The JobBreak plan for <b>{title}</b> is not on sale in the UK yet. '
                    'You asked us to email you when it is.</p>'
                    f'<p><a href="{link}">Your job page</a></p>'
                    '<p style="color:#888;font-size:12px">We may also email you if this job&#39;s outlook changes. '
                    f'<a href="{unsub}">Stop these emails</a>. JobBreak, ' + brand.site() + '</p>')
        else:
            link = f"{base}/jobs/{soc}?pay=1&utm_source=email&utm_medium=paylink"
            subject = f"Your JobBreak link: {title}"
            text = ("Here is the link you asked for. Open it in Safari or Chrome, where Apple Pay and Google Pay work:\n\n"
                    f"{link}\n\n"
                    f"{title}: your AI resilience level (1 to 10, 10 = safe), the tasks most exposed to AI, "
                    "the timeline and a safer move you already have skills for.\n\n"
                    f"{price}. No subscription. Not useful? Full refund within 14 days, no questions asked.\n\n"
                    f"We may also email you if this job's outlook changes. Stop these emails: {unsub}\n\n"
                    "JobBreak, " + brand.site() + "\n")
            html = ('<p>Here is the link you asked for. Open it in Safari or Chrome, where Apple Pay and Google Pay work.</p>'
                    f'<p><a href="{link}" style="display:inline-block;background:#e0262b;color:#fff;font-weight:800;'
                    f'padding:12px 20px;border-radius:10px;text-decoration:none">See my level for {title} &rsaquo;</a></p>'
                    '<p>Your AI resilience level (1 to 10, 10 = safe), the tasks most exposed to AI, the timeline and a '
                    'safer move you already have skills for.</p>'
                    f'<p>{price}. No subscription. Not useful? Full refund within 14 days, no questions asked.</p>'
                    '<p style="color:#888;font-size:12px">We may also email you if this job&#39;s outlook changes. '
                    f'<a href="{unsub}">Stop these emails</a>. JobBreak, ' + brand.site() + '</p>')
        ok, info = emailer.send(email, subject, text, html)
        if not ok:
            print(f"[paylink] send failed: {info}", file=sys.stderr, flush=True)
            return jsonify({"ok": False, "error": "send"}), 502
        _paylink_sent[email] = now
        if len(_paylink_sent) > 5000:
            _paylink_sent.clear()
        session["jb_mail_n"] = n + 1
        return jsonify({"ok": True})

    @app.post("/subscribe")
    def subscribe():
        src = request.get_json(silent=True) or request.form
        email = (src.get("email") or "").strip()
        if not EMAIL_RE.match(email) or len(email) > 254:
            return jsonify({"ok": False, "error": "invalid_email"}), 400
        context = (src.get("context") or "")[:80]
        # Durable, job-tied watch so we can actually alert later. The job is whatever the
        # person is looking at (posted soc, else the last one they assessed this session).
        soc = (src.get("soc") or "").strip() or session.get("jb_soc")
        occ = engine.snapshot.occupation(soc) if soc else None
        try:
            from . import store
            from .alerts import outlook
            exp, dem = outlook(occ, engine) if occ else (None, None)
            store.add_watch(email, occ and soc, source=context or "signup",
                            exposure=exp, demand=dem)
        except Exception as e:  # never let a store hiccup drop the signup
            print(f"[subscribe] store failed: {e}", file=sys.stderr, flush=True)
        # Keep the legacy append log too (harmless belt-and-braces).
        rec = {"email": email, "soc": (soc if occ else None), "context": context,
               "ts": int(time.time())}
        try:
            SIGNUP_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(SIGNUP_FILE, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        except Exception:
            pass
        return jsonify({"ok": True})

    # ---- SEO: robots + sitemap. Every occupation is its own landing page, so the
    # sitemap lists them all - that is the organic search engine for the site. ----
    def _canonical_base():
        base = (os.environ.get("JOBCAST_BASE_URL") or request.host_url).rstrip("/")
        # Render terminates TLS upstream, so request.host_url arrives as http://.
        # Search engines want canonical https URLs in robots/sitemap.
        if base.startswith("http://"):
            base = "https://" + base[len("http://"):]
        return base

    def _here_base():
        """The address this visitor is on, as https. Render ends the secure connection before the
        app, so request.host_url arrives as http://; a link built from it (the return from the
        pay page, which carries the buyer's plan link) would start on an unprotected hop. A site
        run on this computer keeps http so local testing still works."""
        base = request.host_url.rstrip("/")
        local = (request.host or "").split(":")[0] in ("localhost", "127.0.0.1")
        if base.startswith("http://") and not local:
            base = "https://" + base[len("http://"):]
        return base

    def _visitor_base():
        """Where links handed to this visitor lead (emails, share links): the address they are on
        when it is one of ours, so wereinai.com visitors are not sent to the other name's site."""
        return brand.url() if brand.here() else _canonical_base()

    @app.get("/robots.txt")
    def robots_txt():
        from flask import Response
        body = ("User-agent: *\n"
                "Allow: /\n"
                "Disallow: /login\n"
                "Disallow: /billing\n"
                "Disallow: /tasks\n"
                "Sitemap: %s/sitemap.xml\n" % _canonical_base())
        return Response(body, mimetype="text/plain")

    @app.get("/sitemap.xml")
    def sitemap_xml():
        from flask import Response
        base = _canonical_base()
        paths = ["/", "/how", "/about", "/students", "/jobs", "/methodology", "/privacy", "/terms"]
        from . import geo
        occs = engine.snapshot.all_occupations()
        paths += ["/jobs/" + o["soc"] for o in occs]
        paths += ["/%s/jobs/%s" % (c, o["soc"]) for c in geo.LOCAL for o in occs if geo.indexed(engine, o, c)]
        items = "".join(
            "<url><loc>%s%s</loc><changefreq>monthly</changefreq></url>" % (base, p)
            for p in paths)
        xml = ('<?xml version="1.0" encoding="UTF-8"?>'
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
               + items + '</urlset>')
        return Response(xml, mimetype="application/xml")

    # ---- PWA (installable web app; also the base for the Capacitor native wrap) ----
    @app.get("/manifest.webmanifest")
    def manifest():
        from flask import Response
        data = {
            "name": brand.name(), "short_name": brand.name(),
            "description": "A clear, sourced read on whether AI or robots are likely to take your job, and when.",
            "start_url": "/", "scope": "/", "display": "standalone",
            "background_color": "#0b1a2e", "theme_color": "#112741",
            "icons": [{"src": brand.current()["icon"], "sizes": "any",
                       "type": "image/svg+xml", "purpose": "any maskable"}],
        }
        return Response(json.dumps(data), mimetype="application/manifest+json")

    @app.get("/sw.js")
    def service_worker():
        from flask import Response
        sw = (
            "const CACHE='jobbreak-v1';"
            "self.addEventListener('install',e=>self.skipWaiting());"
            "self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));"
            "self.addEventListener('fetch',e=>{"
            "const u=new URL(e.request.url);"
            "if(e.request.method!=='GET'||u.origin!==location.origin||!u.pathname.startsWith('/static/'))return;"
            "e.respondWith(caches.open(CACHE).then(c=>c.match(e.request).then(r=>"
            "r||fetch(e.request).then(resp=>{if(resp.ok)c.put(e.request,resp.clone());return resp;}))));"
            "});"
        )
        return Response(sw, mimetype="application/javascript",
                        headers={"Service-Worker-Allowed": "/"})

    @app.get("/.well-known/assetlinks.json")
    def assetlinks():
        """Digital Asset Links for the Android TWA (Play Store wrapper): lets the installed
        app verify it owns jobbreak.ai and run without the browser address bar. Filled in by
        env once the Play package exists - JOBCAST_TWA_PACKAGE (the app's package name) and
        JOBCAST_TWA_FINGERPRINTS (comma-separated SHA-256 signing-cert fingerprints from Play
        App Signing). Emits an empty, harmless list until both are set."""
        from flask import Response
        pkg = os.environ.get("JOBCAST_TWA_PACKAGE", "").strip()
        fps = [f.strip() for f in os.environ.get("JOBCAST_TWA_FINGERPRINTS", "").split(",") if f.strip()]
        statements = []
        if pkg and fps:
            statements = [{
                "relation": ["delegate_permission/common.handle_all_urls"],
                "target": {"namespace": "android_app", "package_name": pkg,
                           "sha256_cert_fingerprints": fps},
            }]
        return Response(json.dumps(statements), mimetype="application/json")

    # ---- Payments (Stripe hosted Checkout; env-driven, test-mode ready) ----
    @app.post("/checkout")
    def checkout():
        from . import payments as pay
        from riskcore import countries
        if not pay.configured():
            return jsonify({"ok": False, "error": "payments_disabled"}), 503
        from . import geo
        if not geo.sale_allowed(request):
            return jsonify({"ok": False, "error": "not_on_sale_here"}), 403
        body = request.get_json(silent=True) or request.form
        tier = (body.get("tier") or "").strip()
        period = (body.get("period") or "monthly").strip()
        if tier not in ("tier1", "tier2", "tier3") or period not in ("monthly", "yearly", "once"):
            return jsonify({"ok": False, "error": "bad_request"}), 400
        # The job this purchase is for. A one-time buy unlocks ONLY this job; we take it from the
        # paywall (body) and fall back to the job in session, so a new job needs its own payment.
        soc = (body.get("soc") or session.get("jb_soc") or "").strip()
        base = _here_base()
        # USD only for now (BB, 30 Nov 2026), whatever country the visitor picked.
        cur = "usd"
        success = base + "/billing/success?session_id={CHECKOUT_SESSION_ID}"
        # Embedded pay screen mounts on our own page (Stripe's embedded Checkout widget) and needs
        # a publishable key client-side. If one isn't configured we silently fall through to the
        # hosted redirect, so checkout can never break over a missing pk.
        want_embedded = bool(body.get("embedded")) and bool(pay.publishable_key())
        sess, err = pay.create_checkout_session(
            tier, period,
            success_url=success,
            cancel_url=base + "/billing/cancel",
            email=(body.get("email") or None),
            ref=request.cookies.get("jb_ref"),
            promo_code=(body.get("code") or None),
            currency=cur,
            ui_mode="embedded" if want_embedded else "hosted",
            return_url=success if want_embedded else None,
            soc=soc or None)
        if err or not sess:
            return jsonify({"ok": False, "error": err or "stripe_error"}), 400
        if want_embedded:
            cs = pay._get(sess, "client_secret")
            if cs:
                return jsonify({"ok": True, "client_secret": cs, "pk": pay.publishable_key()})
            # A session with no client_secret should not happen for ui_mode=embedded; if it does,
            # don't hand the browser a dead screen - report an error so it can retry.
            return jsonify({"ok": False, "error": "stripe_error"}), 400
        return jsonify({"ok": True, "url": pay._get(sess, "url")})

    @app.post("/v1/ev")
    def track_event():
        """Record a funnel event (cookie-free, best-effort). Shows in /admin/stats under
        /_ev/<name>, so we can see where people drop in the buy funnel."""
        import re
        body = request.get_json(silent=True) or {}
        name = (body.get("name") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9_]{1,32}", name or ""):
            return ("", 204)
        try:
            ua = request.headers.get("User-Agent", "")
            if any(b in ua.lower() for b in ("bot", "spider", "crawl", "slurp", "headless",
                                             "python-", "curl", "wget")):
                return ("", 204)
            import hashlib
            xff = request.headers.get("X-Forwarded-For", "")
            ip = (xff.split(",")[0].strip() if xff else (request.remote_addr or ""))
            day = time.strftime("%Y-%m-%d", time.gmtime())
            vid = hashlib.sha256(f"{ip}|{ua}|{day}|{app.secret_key}".encode("utf-8", "ignore")).hexdigest()[:16]
            from . import analytics_store as an
            from . import geo
            if name == "pay_err_detail":
                # Why a payment form failed, for the server log only: printable ASCII, short, with any
                # Stripe id or secret and any email address removed.
                d = re.sub(r"[^ -~]", " ", str(body.get("detail") or ""))[:400]
                d = re.sub(r"\b(cs|pk|sk|pi|rk)_[A-Za-z0-9_]+|\S+@\S+", "[removed]", d)[:200]
                print(f"[payform] {brand.current()['key']} {geo.visitor_country(request) or '--'} {d}",
                      file=sys.stderr, flush=True)
                return ("", 204)
            an.record("/_ev/" + name, "", vid, country=geo.visitor_country(request))
        except Exception:
            pass
        return ("", 204)

    @app.get("/billing/success")
    def billing_success():
        from . import payments as pay
        sid = request.args.get("session_id")
        tier = None
        sess = None
        g_soc = None
        g_period = None
        if sid and pay.configured():
            # 1) The webhook may already have recorded this unlock server-side - race-free,
            #    so trust it first and skip the fragile live lookup entirely.
            rec = pay.grant_record_for(sid)
            if rec:
                tier = rec.get("tier")
                g_soc = rec.get("soc")
                g_period = rec.get("period")
            # 2) Otherwise the return redirect (especially Apple Pay) can beat Stripe
            #    finalizing the Checkout Session, so the first retrieve may show it
            #    not-yet-complete. Retry briefly so a genuine payment is never shown as
            #    "not confirmed" over a short consistency lag.
            if not tier:
                for _attempt in range(8):
                    sess = pay.retrieve_session(sid)
                    tier = pay.tier_from_session(sess)
                    if tier or sess is None:  # resolved, or a hard retrieve failure
                        break
                    time.sleep(0.5)
                if tier and sess is not None:
                    g_soc, g_period = pay.meta_from_session(sess)
            if tier:
                # The job this purchase unlocks: the checkout's own metadata first, else the job
                # still in session. A one-time buy unlocks ONLY this job.
                buy_soc = g_soc or session.get("jb_soc")
                pay.record_grant(sid, tier, soc=buy_soc, period=g_period)  # persist for later reloads
                _apply_entitlement(tier, g_period, buy_soc)
                if sess is None:  # granted from the webhook store; fetch details best-effort
                    sess = pay.retrieve_session(sid)
                details = pay._get(sess, "customer_details") or {}
                email = details.get("email") if hasattr(details, "get") else None
                pay.record_subscription({
                    "email": email,
                    "customer": pay._get(sess, "customer"),
                    "subscription": pay._get(sess, "subscription"),
                    "tier": tier, "ts": int(time.time())})
                # Monitor subscribers are watching the job they were on: arm an alert for it.
                soc = session.get("jb_soc")
                occ = engine.snapshot.occupation(soc) if soc else None
                if email and occ:
                    try:
                        from . import store
                        from .alerts import outlook
                        exp, dem = outlook(occ, engine)
                        store.add_watch(email, soc, source="monitor", exposure=exp, demand=dem)
                    except Exception as e:
                        print(f"[billing] watch failed: {e}", file=sys.stderr, flush=True)
        # A session that exists but didn't resolve to a tier is almost always an async
        # payment still settling - reassure rather than alarm a paid customer. If it is
        # NOT settling, surface the raw session state as a short reference so a stuck
        # payment can be diagnosed from the screen (temporary).
        diag = ""
        if sess is not None and not tier:
            smd = pay._get(sess, "metadata") or {}
            diag = "ref %s/%s/%s" % (
                pay._get(sess, "status") or "-",
                pay._get(sess, "payment_status") or "-",
                (smd.get("tier") if hasattr(smd, "get") else None) or "-")
        # Purchase value for ad-conversion tracking (Meta Pixel / Google Ads), from the
        # Stripe session when present. Best-effort; a missing value just omits the amount.
        paid_value = paid_currency = None
        if tier and sess is not None:
            amt = pay._get(sess, "amount_total")
            if amt:
                paid_value = round(amt / 100.0, 2)
                paid_currency = (pay._get(sess, "currency") or "usd").upper()
        return render_template("billing.html", ok=bool(tier), tier=tier,
                               processing=(not tier and sess is not None), session_id=sid, diag=diag,
                               paid_value=paid_value, paid_currency=paid_currency,
                               version=VERSION, licensed=engine.snapshot.licensed)

    @app.get("/unsubscribe")
    def unsubscribe():
        from . import store
        ok = store.deactivate(request.args.get("t", ""))
        return render_template("billing.html", ok=ok, tier=None, unsubscribed=ok,
                               version=VERSION, licensed=engine.snapshot.licensed)

    @app.post("/tasks/check-alerts")
    @app.get("/tasks/check-alerts")
    def check_alerts_task():
        """Run the outlook-shift check. Protected by JOBCAST_ADMIN_KEY (set it to enable;
        with no key set the endpoint is disabled). Intended for a scheduled trigger."""
        admin_key = os.environ.get("JOBCAST_ADMIN_KEY")
        if not admin_key or request.args.get("key") != admin_key:
            from flask import abort
            abort(404)
        # One-off deliverability test: ?test=you@example.com sends a single email and
        # returns the result, so the live Resend pipeline can be verified without a shell.
        test_to = (request.args.get("test") or "").strip()
        if test_to:
            from . import emailer
            ok, info = emailer.send(
                test_to, "JobBreak test alert",
                "Your JobBreak outlook alerts are working. This is a one-time test; no action needed.",
                "<p>Your <b>JobBreak</b> outlook alerts are working. This is a one-time test; no action needed.</p>")
            return jsonify({"ok": ok, "test_sent_to": test_to, "info": (info or "")[:120]})
        from . import alerts
        dry = request.args.get("dry") == "1"
        summary = alerts.run_check(engine, dry_run=dry)
        return jsonify({"ok": True, "dry_run": dry, **summary})

    @app.get("/billing/cancel")
    def billing_cancel():
        return render_template("billing.html", ok=False, canceled=True,
                               version=VERSION, licensed=engine.snapshot.licensed)

    def _mail_buyer(pay, sid, email, period, site_key):
        """After payment, once per purchase: the link that reopens the plan on any device, and the
        receipt (BB, 9 Dec 2026: "Yes, build the email"). Stripe's own receipt emails are off, and a
        buyer inside an app's built-in browser loses the plan when that page closes. Written under
        the name of the site the sale was made on. Never fails the webhook."""
        try:
            if not (sid and email and EMAIL_RE.match(email)) or pay.buyer_mail_sent(sid):
                return
            from . import emailer
            with brand.using(site_key):
                link = brand.url() + "/billing/success?session_id=" + sid
                try:
                    receipt = pay.receipt_for_session(sid)[0]
                except Exception:
                    receipt = None
                once = (period or "once") == "once"
                what = "the JobBreak full plan" if once else "JobBreak Monitor"
                terms = ("This was a one-time payment. There is no subscription and nothing renews." if once else
                         "Your plan renews every %s until you cancel. You can cancel any time at %s/help."
                         % ("year" if period == "yearly" else "month", brand.url()))
                keep = ("Please keep this email. If you change phone or browser, or the page closes, "
                        "this link brings your plan back.")
                refund = "Not useful? Reply to this email within 14 days for a full refund, no questions asked."
                text = (f"Thank you for buying {what}.\n\n"
                        f"Open your plan here, on any device:\n{link}\n\n"
                        f"{keep}\n\n"
                        + (f"Your receipt: {receipt}\n\n" if receipt else "")
                        + f"{terms}\n{refund}\n\n"
                        "JobBreak, " + brand.site() + "\n")
                html = (f"<p>Thank you for buying {what}.</p>"
                        f'<p>Open your plan here, on any device:<br><a href="{link}">{link}</a></p>'
                        f"<p>{keep}</p>"
                        + (f'<p><a href="{receipt}">Your receipt</a></p>' if receipt else "")
                        + f"<p>{terms}<br>{refund}</p>"
                        '<p style="color:#666;font-size:13px">JobBreak, ' + brand.site() + "</p>")
                ok, info = emailer.send(email, "Your JobBreak plan: your link and receipt", text, html,
                                        reply_to=brand.support_email())
            if ok:
                pay.mark_buyer_mail(sid)
            else:
                print(f"[payments] buyer email not sent: {info}", file=sys.stderr, flush=True)
        except Exception as e:
            print(f"[payments] buyer email failed: {e}", file=sys.stderr, flush=True)

    @app.post("/webhooks/stripe")
    def stripe_webhook():
        from . import payments as pay
        if not pay.configured():
            return ("", 503)
        try:
            event = pay.verify_webhook(request.get_data(), request.headers.get("Stripe-Signature", ""))
        except Exception as e:
            print(f"[payments] webhook verify failed: {e}", file=sys.stderr, flush=True)
            return ("bad signature", 400)
        etype = pay._get(event, "type")
        obj = pay._get(pay._get(event, "data"), "object")
        if etype == "checkout.session.completed":
            md = pay._get(obj, "metadata") or {}
            details = pay._get(obj, "customer_details") or {}
            # Authoritative unlock: this fires server-side and never races the browser
            # redirect, so record the grant here keyed to the checkout session id. The
            # success page reads it first, so access unlocks even if the redirect was slow,
            # lost, or closed before Stripe finished.
            gtier = pay.tier_from_session(obj)
            g_soc, g_period = pay.meta_from_session(obj)
            pay.record_grant(pay._get(obj, "id"), gtier, soc=g_soc, period=g_period)
            pay.record_subscription({
                "event": etype,
                "email": details.get("email") if hasattr(details, "get") else None,
                "customer": pay._get(obj, "customer"),
                "subscription": pay._get(obj, "subscription"),
                "tier": gtier or (md.get("tier") if hasattr(md, "get") else None),
                "ts": int(time.time())})
            # Record the buyer's OWN unlock session, so if they later reach the referral
            # threshold their reward can refund it ("money back"). Best-effort.
            buyer_email = details.get("email") if hasattr(details, "get") else None
            if buyer_email and gtier:
                _mail_buyer(pay, pay._get(obj, "id"), buyer_email, g_period,
                            md.get("site") if hasattr(md, "get") else None)
            if buyer_email:
                try:
                    from . import referrals as _refs
                    _refs.record_purchase(buyer_email, pay._get(obj, "id") or "")
                except Exception as e:
                    print(f"[referral] record_purchase failed: {e}", file=sys.stderr, flush=True)
            # Referral: a PAID conversion credits the referrer (keyed by the Stripe session
            # id, so a webhook retry never double-counts). At the threshold, issue a one-time
            # reward code and email it. Wrapped so a referral hiccup never fails the webhook.
            ref = md.get("ref") if hasattr(md, "get") else None
            if ref:
                try:
                    from . import referrals
                    referrals.credit(ref, pay._get(obj, "id") or "")
                    if referrals.needs_reward(ref):
                        # Refer-5 reward (upgraded): MONEY BACK on their own unlock + a FREE YEAR
                        # of Monitor. The refund is best-effort; the free-year code is the kept
                        # reward recorded against the referrer.
                        own = referrals.own_session_for(ref)
                        if own:
                            try:
                                pay.refund_session(own)
                            except Exception as e:
                                print(f"[referral] reward refund failed: {e}", file=sys.stderr, flush=True)
                        code, _err = pay.create_free_year_code()
                        if code and referrals.mark_rewarded(ref, code):
                            remail = referrals.email_for_code(ref)
                            if remail:
                                from . import emailer
                                emailer.send(
                                    remail,
                                    "Your JobBreak reward: money back + a free year",
                                    "Five friends you referred have bought JobBreak - thank you.\n\n"
                                    "Your reward: we are refunding what you paid, and here is a code\n"
                                    "for a FREE YEAR of JobBreak Monitor: " + code + "\n\n"
                                    "Enter it at checkout: " + brand.url() + "\n")
                except Exception as e:
                    print(f"[referral] credit/reward failed: {e}", file=sys.stderr, flush=True)
        return jsonify({"received": True})

    @app.get("/admin/stats")
    def admin_stats():
        """Private traffic dashboard. Protected by JOBCAST_ADMIN_KEY (?key=...); with no
        key set the endpoint is disabled (404)."""
        admin_key = os.environ.get("JOBCAST_ADMIN_KEY")
        if not admin_key or request.args.get("key") != admin_key:
            from flask import abort
            abort(404)
        from . import analytics_store as an
        from . import store as watchstore
        try:
            wc = watchstore.counts()
        except Exception:
            wc = {"active": 0, "job_watches": 0}
        days = request.args.get("days", type=int) or 30
        if days not in (7, 30, 90, 365):
            days = 30
        return render_template("admin_stats.html", s=an.summary(days), watches=wc,
                               jobs=an.top_jobs(days), job_totals=an.assessment_totals(days),
                               key=admin_key, days=days, version=VERSION, noindex=True, licensed=engine.snapshot.licensed)

    @app.get("/admin/ensure-launch-code")
    def admin_ensure_launch_code():
        """Idempotently mint the public launch/awareness promo code (JOBBREAK, 40% off). Protected
        by JOBCAST_ADMIN_KEY (?key=...). Run against Stripe TEST first, then live on deploy."""
        admin_key = os.environ.get("JOBCAST_ADMIN_KEY")
        if not admin_key or request.args.get("key") != admin_key:
            from flask import abort
            abort(404)
        from . import payments as pay
        if not pay.configured():
            return Response("stripe not configured\n", mimetype="text/plain")
        code, err = pay.ensure_launch_code()
        if code:
            return Response("launch code ready: %s (%d%% off)\n" % (code, pay.LAUNCH_PERCENT),
                            mimetype="text/plain")
        return Response("failed: %s\n" % (err or "unknown"), mimetype="text/plain")

    @app.get("/admin/ensure-creator-codes")
    def admin_ensure_creator_codes():
        """Idempotently mint the per-creator public promo codes (JOHN, TASHIANA, OLIVIA, DONOVAN,
        DANIELLE; 40% off each) the Billo ad scripts tell viewers to use. Protected by
        JOBCAST_ADMIN_KEY (?key=...). Safe to re-run; existing codes are left alone."""
        admin_key = os.environ.get("JOBCAST_ADMIN_KEY")
        if not admin_key or request.args.get("key") != admin_key:
            from flask import abort
            abort(404)
        from . import payments as pay
        if not pay.configured():
            return Response("stripe not configured\n", mimetype="text/plain")
        res = pay.ensure_creator_codes()
        lines = ["%s: %s" % (c, s) for c, s in res.items()]
        return Response("creator codes (%d%% off):\n" % pay.LAUNCH_PERCENT
                        + "\n".join(lines) + "\n", mimetype="text/plain")

    @app.get("/admin/export")
    def admin_export():
        """Raw first-party analytics rows as CSV, for offline funnel analysis (time on site, paths,
        sources). Protected by JOBCAST_ADMIN_KEY like /admin/stats. Rows hold only the time, the
        path, the referrer host, the country and the salted per-day visitor hash: no IP, cookie or personal data.
        ?table=pageviews (default) or assessments; ?days=N (1 to 90, default 30)."""
        admin_key = os.environ.get("JOBCAST_ADMIN_KEY")
        if not admin_key or request.args.get("key") != admin_key:
            from flask import abort
            abort(404)
        import csv, io, sqlite3
        from . import analytics_store as an
        days = max(1, min(90, request.args.get("days", type=int) or 30))
        table = request.args.get("table", "pageviews")
        cols = {"pageviews": ("ts", "path", "ref", "vid", "country"),
                "assessments": ("ts", "soc", "title", "score", "green")}.get(table)
        if not cols:
            return Response("bad table", status=400, mimetype="text/plain")
        cutoff = int(time.time()) - days * 86400
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        try:
            with an._conn() as conn:
                for row in conn.execute("SELECT %s FROM %s WHERE ts>=? ORDER BY ts" % (",".join(cols), table),
                                        (cutoff,)):
                    w.writerow([row[c] for c in cols])
        except sqlite3.Error as e:
            return Response("db error: %s" % type(e).__name__, status=500, mimetype="text/plain")
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})

    @app.get("/admin/summary.json")
    def admin_summary():
        """The owner's private back office reads this: counts per UTC day and sales figures, with no personal data.
        The admin key comes in the X-JobBreak-Key header, never in the address, so it stays out of logs and
        browser history. Without it, 404. ?days=N (1 to 90, default 30). A part that could not be read is null with
        its name in `errors`, never an empty list."""
        import hmac
        from flask import abort
        admin_key = os.environ.get("JOBCAST_ADMIN_KEY")
        given = request.headers.get("X-JobBreak-Key", "")
        if not admin_key or not hmac.compare_digest(given.encode("utf-8"), admin_key.encode("utf-8")):
            abort(404)
        from . import analytics_store as an
        from . import payments as pay
        from . import store as watchstore
        days = max(1, min(90, request.args.get("days", 30, type=int)))
        now = int(time.time())
        out, errors = {"as_of": now, "version": VERSION, "offer": pay.offer_info()}, []
        first = (now // 86400 - (days - 1)) * 86400

        def part(name, fn):
            try:
                out[name] = fn()
            except Exception as e:
                print(f"[summary] {name} failed: {type(e).__name__}", file=sys.stderr, flush=True)
                out[name] = None
                errors.append(name)

        part("traffic", lambda: an.daily(days))
        part("watches", watchstore.counts)
        if pay.configured():
            part("sales", lambda: pay.sales_figures(first))
        else:
            out["sales"] = None
            errors.append("sales")
        out["errors"] = errors
        resp = jsonify(out)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Robots-Tag"] = "noindex"
        return resp

    @app.get("/admin/checkouts")
    def admin_checkouts():
        """Diagnostic: the last few real Stripe Checkout sessions and exactly what the
        grant logic sees for each. Protected by JOBCAST_ADMIN_KEY (?key=...). Plain text so
        it reads on a phone. Temporary - for pinning down a stuck 'processing' payment."""
        admin_key = os.environ.get("JOBCAST_ADMIN_KEY")
        if not admin_key or request.args.get("key") != admin_key:
            from flask import abort
            abort(404)
        from . import payments as pay
        if not pay.configured():
            return Response("stripe not configured\n", mimetype="text/plain")
        lines = []
        try:
            stripe = pay._client()
            sessions = stripe.checkout.Session.list(limit=10, expand=["data.line_items"])
            for s in sessions.auto_paging_iter() if hasattr(sessions, "auto_paging_iter") else sessions.data:
                sid = pay._get(s, "id")
                status = pay._get(s, "status")
                pstatus = pay._get(s, "payment_status")
                mode = pay._get(s, "mode")
                md = pay._get(s, "metadata") or {}
                mtier = md.get("tier") if hasattr(md, "get") else None
                mperiod = md.get("period") if hasattr(md, "get") else None
                created = pay._get(s, "created")
                when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(created)) if created else "-"
                grants = pay.tier_from_session(s)
                lines.append(
                    "%s  %s  mode=%s  status=%s  payment=%s  md.tier=%s  md.period=%s  GRANTS=%s" % (
                        when, (sid or "-")[:24], mode or "-", status or "-", pstatus or "-",
                        mtier or "-", mperiod or "-", grants or "NONE"))
                if len(lines) >= 10:
                    break
        except Exception as e:
            lines.append("ERROR %s: %s" % (type(e).__name__, e))
        return Response(("\n".join(lines) or "no sessions") + "\n", mimetype="text/plain")

    @app.get("/privacy")
    def privacy():
        return render_template("privacy.html", version=VERSION, licensed=engine.snapshot.licensed)

    @app.get("/terms")
    def terms():
        return render_template("terms.html", version=VERSION, licensed=engine.snapshot.licensed)

    @app.get("/methodology")
    def methodology():
        return render_template("methodology.html", version=VERSION,
                               sources=engine.snapshot.data.get("sources") or engine.sources.get("sources", []),
                               snapshot_id=engine.snapshot.snapshot_id,
                               calibration=getattr(engine, "calibration", None),
                               licensed=engine.snapshot.licensed,
                               signals=__import__("server.ticker", fromlist=["signals"]).signals())

    _ex_cache = {}

    def _exploratory():
        """analysis/exploratory.json (+ census/sec summaries), read once. Missing file -> {}."""
        if "v" not in _ex_cache:
            try:
                _ex_cache["v"] = json.loads((Path(__file__).resolve().parents[1] / "analysis" / "exploratory.json").read_text(encoding="utf-8"))
            except Exception:
                _ex_cache["v"] = {}
        return _ex_cache["v"]

    def findings():
        """Headline findings that flash on the landing and job pages (BB, 29 Nov). Each one is a
        sourced fact: numbers come from analysis/exploratory.json (our own runs on SEC, Census and
        10-K data) or from a named report. Never add one without a source and URL."""
        ex = _exploratory()
        out = [{"big": "54,836", "text": "US job cuts employers blamed on AI in 2025",
                "src": "Challenger, Gray and Christmas, 2025 year-end report",
                "url": "https://www.challengergray.com/blog/2025-year-end-challenger-report-highest-q4-layoffs-since-2008-lowest-ytd-hiring-since-2010/"}]
        hc = (ex.get("headcounts") or {})
        if hc.get("companies"):
            out.append({"big": "{:,}".format(hc["total_fewer_than_peak"]),
                        "text": "fewer jobs at {} big US employers since their peak".format(hc["n_down_from_peak"]),
                        "src": "Company 10-K annual reports, SEC EDGAR", "url": "/how"})
            intel = next((x for x in hc["companies"] if x["ticker"] == "INTC"), None)
            if intel:
                out.append({"big": "{:.0f}%".format(intel["change_pct"]),
                            "text": "Intel's workforce: {:,} ({}) to {:,} ({})".format(intel["peak"], intel["peak_fy"], intel["latest"], intel["latest_fy"]),
                            "src": "Intel 10-K annual reports, SEC EDGAR",
                            "url": "https://www.sec.gov/Archives/edgar/data/50863/000005086326000011/intc-20251227.htm"})
        out.append({"big": "41%", "text": "of Microsoft's May 2025 Washington layoffs were software engineers",
                    "src": "Microsoft WARN filing, reported by GeekWire",
                    "url": "https://www.geekwire.com/2025/microsoft-will-cut-nearly-2000-jobs-in-washington-state-as-part-of-broader-layoffs/"})
        out.append({"big": "4,000", "text": "Salesforce customer-support jobs cut as AI agents took over",
                    "src": "Salesforce CEO, via NBC News, Sept 2025",
                    "url": "https://www.nbcnews.com/business/business-news/salesforce-ceo-confirms-4000-layoffs-need-less-heads-ai-rcna228703"})
        se = ex.get("sec") or {}
        if se.get("fold_change_2023_on"):
            out.append({"big": "{}x".format(se["fold_change_2023_on"]), "text": "more SEC filings pairing AI with layoffs since 2023",
                        "src": "SEC EDGAR full-text search of 10-K, 10-Q and 8-K filings", "url": "/how"})
        out.append({"big": "-19%", "text": "employment for 22 to 25 year-olds in the most AI-exposed jobs",
                    "src": "Stanford Digital Economy Lab, relative to less-exposed jobs",
                    "url": "https://digitaleconomy.stanford.edu/publication/canaries-in-the-coal-mine/"})
        # Last slide (locked funnel, screen 2): the JobBreak method at a high level.
        out.append({"big": "JobBreak", "kind": "method",
                    "text": "scores your job from government data (BLS, O*NET), SEC filings and the Census, with machine learning tested on 2020 to 2025 job losses",
                    "src": "How we do it and every source: More info", "url": "/how"})
        return out

    SITE_SOURCES = [
        ("BLS Occupational Employment and Wage Statistics", "https://www.bls.gov/oes/"),
        ("BLS Employment Projections", "https://www.bls.gov/emp/"),
        ("US Census Bureau / BLS Current Population Survey", "https://www.bls.gov/cps/cpsaat11.htm"),
        ("O*NET (US Department of Labor)", "https://www.onetonline.org/"),
        ("SEC EDGAR filings", "https://www.sec.gov/edgar/search/"),
        ("Eloundou et al., Science 2024", "https://github.com/openai/GPTs-are-GPTs"),
        ("Frey and Osborne, Oxford", "https://doi.org/10.1016/j.techfore.2016.08.019"),
        ("Felten, Raj and Seamans AIOE", "https://github.com/AIOE-Data/AIOE"),
        ("Challenger, Gray and Christmas", "https://www.challengergray.com/"),
        ("Stanford Digital Economy Lab", "https://digitaleconomy.stanford.edu/publication/canaries-in-the-coal-mine/"),
        ("State WARN notices", "https://esd.wa.gov/about-employees/WARN"),
    ]
    app.jinja_env.globals["findings"] = findings
    app.jinja_env.globals["site_sources"] = SITE_SOURCES

    @app.get("/how")
    def how():
        """The flashy 'how we do it' page (BB, 29 Nov). Numbers come from the live calibration record."""
        return render_template("how.html", version=VERSION, calibration=getattr(engine, "calibration", None),
                               ex=_exploratory(), licensed=engine.snapshot.licensed)

    @app.get("/play")
    def play():
        """Guess the Level is off the site (BB, 27 Dec 2026): it gave away the level of 26 jobs.
        Old links land on the home page."""
        return redirect(url_for("index"))

    # --- Customer support ---------------------------------------------------------------
    SUPPORT_TOPICS = {"refund": "Refund request", "cancel": "Cancel subscription",
                      "access": "No access after paying", "receipt": "Receipt / invoice",
                      "other": "General question"}

    def _support_email():
        return brand.support_email()

    _contact_hits = {}

    def _support_rate_ok(req):
        """Best-effort per-IP throttle (5 messages / 10 min). Per gunicorn worker, so it is a
        soft guard against an abusive burst, not a hard quota."""
        import hashlib
        xff = req.headers.get("X-Forwarded-For", "")
        ip = (xff.split(",")[0].strip() if xff else (req.remote_addr or ""))
        k = hashlib.sha256(ip.encode("utf-8", "ignore")).hexdigest()[:16]
        now = time.time()
        hits = [t for t in _contact_hits.get(k, []) if now - t < 600]
        if len(hits) >= 5:
            _contact_hits[k] = hits
            return False
        hits.append(now)
        _contact_hits[k] = hits
        return True

    @app.get("/help")
    def help_page():
        return render_template("help.html", version=VERSION, licensed=engine.snapshot.licensed)

    @app.get("/about")
    def about():
        # Who is behind JobBreak (BB, 5 Dec 2026: "Yes, use my name"): the trust page for visitors and
        # for career centres judging a pilot.
        return render_template("about.html", version=VERSION, licensed=engine.snapshot.licensed)

    @app.get("/support")
    def support_alias():
        return redirect(url_for("help_page"))

    @app.post("/support/contact")
    def support_contact():
        from . import emailer
        form = request.form
        # Honeypot: a filled hidden field means a bot. Accept quietly, send nothing.
        if (form.get("website") or "").strip():
            return render_template("help.html", sent=True, version=VERSION, licensed=engine.snapshot.licensed)
        email = (form.get("email") or "").strip()
        message = (form.get("message") or "").strip()
        topic = (form.get("topic") or "other").strip()
        sid = (form.get("session_id") or "").strip()
        keep = {"email": email, "message": message, "session_id": sid}
        if "@" not in email or len(email) > 254 or len(message) < 5:
            return render_template("help.html", error="Please add a valid email and a short message.",
                                   form=keep, version=VERSION, licensed=engine.snapshot.licensed), 400
        if not _support_rate_ok(request):
            return render_template("help.html",
                                   error="Thanks - that came through. If you sent several, give us a minute.",
                                   form=keep, version=VERSION, licensed=engine.snapshot.licensed), 429
        label = SUPPORT_TOPICS.get(topic, "General question")
        body = ("Topic: %s\nFrom: %s\nCheckout session: %s\n\n%s\n"
                % (label, email, sid or "-", message[:4000]))
        emailer.send(_support_email(), "[JobBreak support] " + label, body, reply_to=email)
        return render_template("help.html", sent=True, version=VERSION, licensed=engine.snapshot.licensed)

    @app.post("/support/restore")
    def support_restore():
        from . import payments as pay
        sid = (request.form.get("session_id") or "").strip()
        if not pay.valid_session_id(sid):
            return render_template("support_result.html", ok=False, heading="That does not look right",
                                   message="Please paste the full checkout session id - it starts with cs_. "
                                           "If you cannot find it, use the contact form with the email you paid with.",
                                   version=VERSION, licensed=engine.snapshot.licensed), 400
        # Reuse the race-safe grant path: it re-grants the cookie from the session id.
        return redirect("/billing/success?session_id=" + sid)

    @app.post("/support/manage")
    def support_manage():
        from . import payments as pay
        sid = (request.form.get("session_id") or "").strip()
        if not pay.valid_session_id(sid):
            return render_template("support_result.html", ok=False, heading="That does not look right",
                                   message="Please paste the full checkout session id (it starts with cs_), "
                                           "or use the contact form below and we will help.",
                                   version=VERSION, licensed=engine.snapshot.licensed), 400
        if not pay.configured():
            return render_template("support_result.html", ok=False, heading="Billing is unavailable",
                                   message="We could not open your billing page right now. Please use the contact form.",
                                   version=VERSION, licensed=engine.snapshot.licensed)
        base = _here_base()
        url, err = pay.billing_portal_url(sid, return_url=base + "/help")
        if err == "no_customer":
            return render_template("support_result.html", ok=False, heading="Nothing to manage",
                                   message="That purchase is a one-time plan, not a subscription, so there is "
                                           "nothing recurring to cancel. For a refund, use the contact form.",
                                   version=VERSION, licensed=engine.snapshot.licensed)
        if err or not url:
            return render_template("support_result.html", ok=False, heading="We could not open your billing page",
                                   message="Please try again in a moment, or use the contact form and we will "
                                           "cancel it for you.",
                                   version=VERSION, licensed=engine.snapshot.licensed)
        return redirect(url)

    @app.get("/admin/support")
    def admin_support():
        admin_key = os.environ.get("JOBCAST_ADMIN_KEY")
        if not admin_key or request.args.get("key") != admin_key:
            from flask import abort
            abort(404)
        from . import payments as pay
        q = (request.args.get("q") or "").strip()
        info = pay.lookup(q) if q else None
        return render_template("admin_support.html", key=admin_key, q=q, info=info,
                               stripe_ok=pay.configured(), version=VERSION, noindex=True,
                               licensed=engine.snapshot.licensed,
                               msg=request.args.get("msg"), msg_ok=(request.args.get("ok") == "1"))

    @app.post("/admin/support/action")
    def admin_support_action():
        admin_key = os.environ.get("JOBCAST_ADMIN_KEY")
        if not admin_key or request.form.get("key") != admin_key:
            from flask import abort
            abort(404)
        from . import payments as pay
        from . import emailer
        sid = (request.form.get("q") or "").strip()
        action = (request.form.get("action") or "").strip()
        msg, ok = "Done.", True
        if not pay.configured():
            msg, ok = "Stripe is not configured.", False
        elif action == "refund":
            _r, err = pay.refund_session(sid)
            ok = not err
            msg = "Refund issued." if ok else ("Refund failed: " + (err or "error") + ".")
        elif action == "cancel":
            _s, err = pay.cancel_subscription_for(sid, at_period_end=True)
            ok = not err
            msg = "Subscription set to cancel at period end." if ok else ("Cancel failed: " + (err or "error") + ".")
        elif action == "regrant":
            info = pay.lookup(sid)
            tier = info.get("grants") if isinstance(info, dict) else None
            email = info.get("email") if isinstance(info, dict) else None
            if not tier:
                msg, ok = "No paid tier to grant for that session.", False
            else:
                # Preserve the job + period from the original grant so the restore link re-applies
                # the SAME access (one-time = that job only; subscription = open).
                _rec = pay.grant_record_for(sid)
                pay.record_grant(sid, tier,
                                 soc=(_rec.get("soc") if _rec else None),
                                 period=(_rec.get("period") if _rec else None))  # persist for the link
                if email:
                    link = request.host_url.rstrip("/").replace("http://", "https://") + "/billing/success?session_id=" + sid
                    sent_ok, _i = emailer.send(
                        email, "Your JobBreak access",
                        "Here is your access link - open it on the device where you want JobBreak unlocked:\n\n"
                        + link + "\n\nIt restores your plan right away. Reply to this email if you need anything.",
                        '<p>Here is your access link - open it on the device where you want JobBreak unlocked:</p>'
                        '<p><a href="' + link + '">' + link + '</a></p>'
                        '<p>It restores your plan right away. Reply to this email if you need anything.</p>',
                        reply_to=_support_email())
                    msg = ("Access re-granted and link emailed to " + email + ".") if sent_ok \
                        else "Access re-granted, but the email could not be sent."
                else:
                    msg = "Access re-granted. No email on file to send the link to."
        elif action == "receipt":
            url, email = pay.receipt_for_session(sid)
            if url and email:
                emailer.send(email, "Your JobBreak receipt",
                             "Here is your JobBreak receipt:\n\n" + url + "\n",
                             '<p>Here is your JobBreak receipt:</p><p><a href="' + url + '">' + url + '</a></p>',
                             reply_to=_support_email())
                msg = "Receipt re-sent to " + email + "."
            elif url:
                msg, ok = "Found the receipt but no email on file: " + url, False
            else:
                msg, ok = "Could not find a receipt for that session.", False
        else:
            msg, ok = "Unknown action.", False
        from urllib.parse import quote
        return redirect("/admin/support?key=" + quote(admin_key) + "&q=" + quote(sid)
                        + "&ok=" + ("1" if ok else "0") + "&msg=" + quote(msg))

    from . import colleges, schools
    schools.register(app, engine, colleges.register(app, engine))

    return app


app = create_app()
