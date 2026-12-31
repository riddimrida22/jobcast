"""Stripe web payments via hosted Checkout, for the subscription tiers.

Env-driven, so no keys ever live in the repo:
  JOBCAST_STRIPE_SECRET_KEY        - sk_test_... / sk_live_...
  JOBCAST_STRIPE_PUBLISHABLE_KEY   - pk_test_... (not strictly needed for hosted Checkout)
  JOBCAST_STRIPE_WEBHOOK_SECRET    - whsec_... (verifies webhook calls)
  JOBCAST_STRIPE_PRICE_TIER{1,2,3}_{MONTHLY,YEARLY} - the Stripe Price IDs

Degrades gracefully: with no secret key, configured() is False and the app keeps its
free/preview behaviour (clicking a plan just generates the plan, nothing is charged)."""

import os
import sys
import json
import time
import secrets
from pathlib import Path

# Persist on the mounted disk in production (auto-detected), so subscriber records
# survive deploys; falls back to the repo data dir for local dev.
from .datadir import data_dir as _data_dir
from . import brand
SUBS_FILE = _data_dir() / "subscriptions.jsonl"

TIER_RANK = {"free": 0, "tier1": 1, "tier2": 2, "tier3": 3}

# (tier, period) -> env var holding that plan's Stripe Price ID
PRICE_ENV = {
    ("tier1", "monthly"): "JOBCAST_STRIPE_PRICE_TIER1_MONTHLY",
    ("tier1", "yearly"): "JOBCAST_STRIPE_PRICE_TIER1_YEARLY",
    ("tier2", "monthly"): "JOBCAST_STRIPE_PRICE_TIER2_MONTHLY",
    ("tier2", "yearly"): "JOBCAST_STRIPE_PRICE_TIER2_YEARLY",
    ("tier3", "monthly"): "JOBCAST_STRIPE_PRICE_TIER3_MONTHLY",
    ("tier3", "yearly"): "JOBCAST_STRIPE_PRICE_TIER3_YEARLY",
}

# Prices in cents, set right here via inline price_data - change the number to change the
# price, no Stripe dashboard step needed. (tier2 = the "Monitor" plan.)
PRICE_CENTS = {
    ("tier2", "once"): 499,       # $4.99 one-time (full plan, no subscription)
    ("tier2", "monthly"): 199,    # $1.99 / month
    ("tier2", "yearly"): 1200,    # $12 / year  (~$1/mo)
}

# Time-limited intro offer on the one-time plan (BB, 29 Nov 2026): $0.99 instead of $4.99, shown
# honestly as "Intro offer $0.99 (normally $4.99)" with an end date, never as "free". Promo codes
# are paused while it runs so there are never two competing deals. Set "ends" to None to switch off.
INTRO_OFFER = {"cents": 99, "ends": "2026-12-13"}   # last day the offer applies (inclusive, US Eastern)


def intro_active(today=None):
    """True while the intro offer runs (through its end date, US Eastern)."""
    ends = INTRO_OFFER.get("ends")
    if not ends:
        return False
    try:
        import datetime as _dt
        from zoneinfo import ZoneInfo
        d = today or _dt.datetime.now(ZoneInfo("America/New_York")).date()
        return d <= _dt.date.fromisoformat(ends)
    except Exception:
        return False


def offer_info():
    """Display info for templates: the live one-time price and, during the intro, the regular one."""
    regular = PRICE_CENTS[("tier2", "once")]
    active = intro_active()
    cents = INTRO_OFFER["cents"] if active else regular
    out = {"active": active, "price": "$%.2f" % (cents / 100.0), "regular": "$%.2f" % (regular / 100.0)}
    if active:
        import datetime as _dt
        d = _dt.date.fromisoformat(INTRO_OFFER["ends"])
        out["ends_label"] = d.strftime("%b ") + str(d.day)
    return out


def _secret():
    return os.environ.get("JOBCAST_STRIPE_SECRET_KEY")


def configured():
    return bool(_secret())


def publishable_key():
    return os.environ.get("JOBCAST_STRIPE_PUBLISHABLE_KEY", "")


def _client():
    import stripe
    stripe.api_key = _secret()
    # Pin the Stripe API version. The newest default (2026-10-28) changed the promotion-code
    # create params, so coupon-based codes broke on stripe-python v17; `stripe>=7.0` is unpinned,
    # so a rebuild could pull it. Pinning keeps every call deterministic across SDK upgrades.
    stripe.api_version = "2023-10-16"
    return stripe


def price_id(tier, period):
    env = PRICE_ENV.get((tier, period))
    return os.environ.get(env) if env else None


def promo_code_id(code):
    """The Stripe PromotionCode id for a customer-entered code, or None if it is blank,
    unknown or inactive. Cheap, swallow-all guard so a bad code never blocks checkout."""
    code = (code or "").strip()
    if not code:
        return None
    try:
        res = _client().PromotionCode.list(code=code, active=True, limit=1)
        data = _get(res, "data") or []
        return _get(data[0], "id") if data else None
    except Exception as e:
        print(f"[payments] promo lookup failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return None


def promo_price(code):
    """What a typed coupon does to the one-time price: {"valid": False}, or {"valid": True, "cents": n} (n is None when
    Stripe does not say how much it takes off). Raises when Stripe cannot be asked, so that is never read as a bad code."""
    code = (code or "").strip()[:60]
    if not code:
        return {"valid": False}
    data = _get(_client().PromotionCode.list(code=code, active=True, limit=1), "data") or []
    if not data:
        return {"valid": False}
    coupon = _get(data[0], "coupon") or _get(_get(data[0], "promotion") or {}, "coupon")
    full, off, amount = PRICE_CENTS[("tier2", "once")], None, None
    if coupon and not isinstance(coupon, str):
        off, amount = _get(coupon, "percent_off"), _get(coupon, "amount_off")
    cents = round(full * (1 - off / 100)) if off else max(0, full - amount) if amount else None
    return {"valid": True, "cents": cents}


def create_checkout_session(tier, period, success_url, cancel_url, email=None, ref=None,
                            promo_code=None, currency="usd", ui_mode="hosted", return_url=None,
                            soc=None):
    """Return (session, None) on success or (None, error_code). The price is set inline
    (price_data from PRICE_CENTS), so it can be changed in code with no Stripe dashboard
    step. Entitlement is carried by metadata, not the price id.

    promo_code: a code the user typed on our own plan page. If it resolves to a live Stripe
    promotion code we PRE-APPLY it (discounts=[...]) so the discounted price shows on Stripe's
    page; otherwise we fall back to allow_promotion_codes=True (Stripe shows its own code box).
    Stripe forbids passing both, so it is one or the other.

    currency: the ISO code of the charge. The site passes "usd" only for now (BB, 30 Nov 2026),
    and Stripe's Adaptive Pricing is switched off per session so Stripe does not convert the
    price into the visitor's local currency.

    ui_mode: "hosted" (default) builds a redirect Checkout Session carrying success_url/cancel_url
    and returns a session with a `url`. "embedded" builds a Session that mounts inside our own
    page (Stripe's embedded Checkout widget) and returns a session with a `client_secret`; it takes
    a single `return_url` (where Stripe sends the top window once payment completes) instead of
    success_url/cancel_url. Everything else - mode, price, metadata, promo - is identical, so the
    webhook + /billing/success path is shared."""
    cents = PRICE_CENTS.get((tier, period))
    if not cents:
        return None, "price_not_configured"
    intro = (tier, period) == ("tier2", "once") and intro_active()
    if intro:
        cents = INTRO_OFFER["cents"]
    cur = (currency or "usd").strip().lower()
    if cur not in ("usd", "gbp", "cad"):
        cur = "usd"
    onetime = (period == "once")
    price_data = {
        "currency": cur,
        "unit_amount": cents,
        "product_data": {"name": brand.apply("JobBreak full plan" if onetime else "JobBreak Monitor"),
                         # Said on Stripe's own pay box, right under the price, so nobody wonders
                         # whether a $0.99 tap signs them up for something that renews (BB, 29 Nov).
                         "description": ("One-time payment. No subscription, nothing renews." if onetime else
                                         "Renews every %s. Cancel anytime." % ("year" if period == "yearly" else "month"))},
    }
    if not onetime:
        price_data["recurring"] = {"interval": "year" if period == "yearly" else "month"}
    try:
        stripe = _client()
        kwargs = dict(
            mode="payment" if onetime else "subscription",
            line_items=[{"price_data": price_data, "quantity": 1}],
            customer_email=email or None,
            # soc ties a ONE-TIME purchase to the specific job it unlocks (per-job access, so a
            # new job is a new payment). Subscriptions carry it too but grant open access regardless.
            # site: which name the buyer bought under, so the email after payment carries it.
            metadata={"tier": tier, "period": period, "site": brand.current()["key"],
                      **({"intro": "1"} if intro else {}),
                      **({"soc": soc} if soc else {}),
                      **({"ref": ref} if ref else {})},
        )
        suffix = brand.statement_suffix() if onetime else ""
        if suffix:
            # The card statement reads "<account name>* <suffix>", so a buyer who knows the site
            # by its old name still recognises the charge. One-time payments only: Stripe does not
            # take this on a subscription session.
            kwargs["payment_intent_data"] = {"statement_descriptor_suffix": suffix}
        if ui_mode == "embedded":
            # Mounted on our own page; one return_url, no success/cancel redirect pair.
            kwargs["ui_mode"] = "embedded"
            kwargs["return_url"] = return_url
        else:
            kwargs["success_url"] = success_url
            kwargs["cancel_url"] = cancel_url
        if not intro:   # promo codes are paused during the intro offer (one honest deal at a time)
            pid = promo_code_id(promo_code)
            if pid:
                kwargs["discounts"] = [{"promotion_code": pid}]
            else:
                kwargs["allow_promotion_codes"] = True
        kwargs["custom_text"] = {"submit": {"message": (
            "One-time payment. No subscription, nothing renews." if onetime else
            "Renews every %s until you cancel. Cancel anytime from your plan page." % ("year" if period == "yearly" else "month"))}}
        # Show the price in USD only: no automatic conversion to the visitor's local currency.
        kwargs["adaptive_pricing"] = {"enabled": False}

        def drop_text():
            kwargs.pop("custom_text", None)
            for li in kwargs["line_items"]:
                li["price_data"]["product_data"].pop("description", None)

        try:
            session = stripe.checkout.Session.create(**kwargs)
        except Exception as e:
            # Never lose a sale over an optional setting: drop whichever one Stripe objected to.
            print(f"[payments] checkout create failed, retrying without an extra: {type(e).__name__}: {e}",
                  file=sys.stderr, flush=True)
            if "statement_descriptor" in str(e) or "payment_intent_data" in str(e):
                kwargs.pop("payment_intent_data", None)
            elif "adaptive_pricing" in str(e):
                kwargs.pop("adaptive_pricing", None)
            else:
                drop_text()
            try:
                session = stripe.checkout.Session.create(**kwargs)
            except Exception as e2:
                print(f"[payments] checkout create failed again, retrying plain: {type(e2).__name__}: {e2}",
                      file=sys.stderr, flush=True)
                kwargs.pop("adaptive_pricing", None)
                kwargs.pop("payment_intent_data", None)
                drop_text()
                session = stripe.checkout.Session.create(**kwargs)
        return session, None
    except Exception as e:
        print(f"[payments] checkout create failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return None, "stripe_error"


def create_promo_code(percent, code=None, max_redemptions=1, name=None, duration="once",
                      duration_in_months=None):
    """Create a percent-off coupon plus a promotion code customers redeem at checkout (which
    already has allow_promotion_codes=True). `code=None` auto-generates; `max_redemptions=None`
    means unlimited (a public launch/awareness code), default 1 (a single-use reward). For a
    multi-month subscription discount pass duration="repeating" + duration_in_months.
    Returns (code, None) or (None, error)."""
    try:
        stripe = _client()
        coupon_kwargs = {"percent_off": percent, "duration": duration, "name": brand.apply(name or "JobBreak")}
        if duration == "repeating" and duration_in_months:
            coupon_kwargs["duration_in_months"] = duration_in_months
        coupon = stripe.Coupon.create(**coupon_kwargs)
        the_code = code or ("REF" + secrets.token_hex(3).upper())
        kwargs = {"coupon": coupon.id, "code": the_code}
        if max_redemptions is not None:
            kwargs["max_redemptions"] = max_redemptions
        promo = stripe.PromotionCode.create(**kwargs)
        return _get(promo, "code") or the_code, None
    except Exception as e:
        print(f"[payments] promo create failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return None, "stripe_error"


def create_reward_promo_code(percent=50):
    """A single-use referral-reward code (thin wrapper over create_promo_code)."""
    return create_promo_code(percent, name="JobBreak referral reward", max_redemptions=1)


def create_free_year_code():
    """The refer-5 reward: a single-use 100%-off, 12-month coupon = a FREE YEAR of Monitor.
    Returns (code, None) or (None, error)."""
    return create_promo_code(100, duration="repeating", duration_in_months=12,
                             max_redemptions=1, name="JobBreak referral reward - free year")


# --- Launch / awareness code: the app NAME is the code -------------------------------------
# "use code JOBBREAK for 40% off" repeats the brand name as the CTA in every ad and post, so the
# code itself advertises the app (BB: "get the name of the app out"). $4.99 -> $2.99.
LAUNCH_CODE = "JOBBREAK"
LAUNCH_PERCENT = 40


def ensure_launch_code(code=LAUNCH_CODE, percent=LAUNCH_PERCENT):
    """Idempotently ensure the public launch/awareness promo code exists (unlimited redemptions).
    Safe to call repeatedly: if it already exists we return it without creating a duplicate.
    Returns (code, None) or (None, error)."""
    try:
        existing = _client().PromotionCode.list(code=code, limit=1)
        if (_get(existing, "data") or []):
            return code, None                      # already live
    except Exception:
        pass                                       # not found / list failed -> try to create
    return create_promo_code(percent, code=code, max_redemptions=None,
                             name="JobBreak launch (" + code + ")")


# Per-creator public discount codes for the Billo ad campaign. Each creator's first name is the
# code they say on camera ("use code JOHN, 40% off"), so the code both gives the discount AND
# repeats a brand shout. Same 40% as the launch code; reusable (unlimited redemptions).
CREATOR_CODES = ["JOHN", "TASHIANA", "OLIVIA", "DONOVAN", "DANIELLE"]


def ensure_creator_codes(codes=None, percent=LAUNCH_PERCENT):
    """Idempotently ensure each per-creator public promo code exists (unlimited redemptions,
    `percent` off). Returns {code: 'exists'|'created'|'failed: <err>'}. Safe to call repeatedly;
    an already-live code is never duplicated."""
    out = {}
    for code in (codes or CREATOR_CODES):
        try:
            existing = _client().PromotionCode.list(code=code, limit=1)
            if (_get(existing, "data") or []):
                out[code] = "exists"
                continue
        except Exception:
            pass
        made, err = create_promo_code(percent, code=code, max_redemptions=None,
                                      name="JobBreak creator (" + code + ")")
        out[code] = "created" if made else ("failed: " + (err or "unknown"))
    return out


def retrieve_session(session_id):
    try:
        return _client().checkout.Session.retrieve(session_id, expand=["line_items"])
    except Exception as e:
        print(f"[payments] session retrieve failed: {e}", file=sys.stderr, flush=True)
        return None


def _get(obj, key):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _tier_for_price(pid):
    if not pid:
        return None
    for (tier, _period), env in PRICE_ENV.items():
        if os.environ.get(env) == pid:
            return tier
    return None


def _sole_paid_tier():
    """The highest-rank tier that actually has a price for sale. A completed, paid checkout
    can only have bought a tier we sell, so this is the safe fallback when a session's
    metadata is missing (the inline-price path leaves no price id to match). Today only
    tier2 (Monitor) has prices, so this returns 'tier2'."""
    tiers = {t for (t, _period) in PRICE_CENTS.keys()}
    return max(tiers, key=lambda t: TIER_RANK.get(t, 0)) if tiers else None


def tier_from_session(session):
    """The advice tier a completed checkout grants, or None. Robust to subscription mode
    (which signals completion via status == 'complete') and to missing metadata: a session
    that is genuinely complete/paid but carries no tier falls back to the only paid tier on
    sale, so a real payment is never left locked out over a metadata gap."""
    if not session:
        return None
    status = _get(session, "status")
    pstatus = _get(session, "payment_status")
    md = _get(session, "metadata") or {}
    tier = md.get("tier") if hasattr(md, "get") else None
    if not tier:
        try:
            items = _get(_get(session, "line_items"), "data") or []
            for it in items:
                tier = _tier_for_price(_get(_get(it, "price"), "id"))
                if tier:
                    break
        except Exception:
            pass
    done = (status == "complete") or (pstatus in ("paid", "no_payment_required"))
    if not tier and done:
        # A genuinely paid checkout with no resolvable tier (inline prices leave no price id
        # to match, and metadata can be absent). Grant the only paid tier rather than leave a
        # paying customer stuck on "processing".
        tier = _sole_paid_tier()
    print(f"[payments] success session tier={tier} status={status} payment_status={pstatus}",
          file=sys.stderr, flush=True)
    if done and tier in TIER_RANK and tier != "free":
        return tier
    return None


# --- Durable, race-free unlock: session_id -> granted tier ------------------------------
# The checkout.session.completed webhook fires server-side and never races the browser
# redirect, so it records the grant here; /billing/success reads it first. Append-only so
# concurrent writes (webhook + success page) can't corrupt it, and grants are idempotent.
GRANTS_FILE = _data_dir() / "grants.jsonl"


def record_grant(session_id, tier, soc=None, period=None):
    if not session_id or not tier:
        return
    try:
        GRANTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        rec = {"sid": session_id, "tier": tier, "ts": int(time.time())}
        if soc:
            rec["soc"] = soc
        if period:
            rec["period"] = period
        with open(GRANTS_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except Exception:
        pass


# --- The email a buyer gets after paying: sent once per checkout session -----------------
BUYER_MAIL_FILE = _data_dir() / "buyer-emails.jsonl"


def buyer_mail_sent(session_id):
    if not session_id or not BUYER_MAIL_FILE.exists():
        return False
    try:
        with open(BUYER_MAIL_FILE, encoding="utf-8") as fh:
            return any(json.loads(line).get("sid") == session_id for line in fh if line.strip())
    except Exception:
        return False


def mark_buyer_mail(session_id):
    try:
        BUYER_MAIL_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(BUYER_MAIL_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"sid": session_id, "ts": int(time.time())}) + "\n")
    except Exception:
        pass


def grant_record_for(session_id):
    """The full grant recorded for this checkout session: {tier, soc, period} or None.
    Last write wins. Carries the job (soc) so a one-time purchase unlocks only that job."""
    if not session_id or not GRANTS_FILE.exists():
        return None
    found = None
    try:
        with open(GRANTS_FILE, encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("sid") == session_id and rec.get("tier"):
                    found = rec
    except Exception:
        return None
    return found


def grant_for(session_id):
    """The tier recorded for this checkout session, or None. Last write wins."""
    rec = grant_record_for(session_id)
    return rec.get("tier") if rec else None


def meta_from_session(session):
    """(soc, period) carried in a checkout session's metadata, or (None, None)."""
    md = _get(session, "metadata") or {}
    if not hasattr(md, "get"):
        return None, None
    return md.get("soc"), md.get("period")


def verify_webhook(payload, sig_header):
    """Construct a verified Stripe event. Falls back to unverified parse only when no
    webhook signing secret is set (local dev)."""
    secret = os.environ.get("JOBCAST_STRIPE_WEBHOOK_SECRET")
    if secret:
        return _client().Webhook.construct_event(payload, sig_header, secret)
    return json.loads(payload)


def record_subscription(rec):
    try:
        SUBS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(SUBS_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    except Exception:
        pass


# --- Customer-service helpers -----------------------------------------------------------
# All keyed off a Stripe Checkout Session id, which the customer has from their receipt / the
# billing-success URL and which is hard to guess, so it doubles as proof of ownership for the
# self-serve paths. The money actions (refund, cancel) are only ever called from the
# admin-key-gated routes.

def valid_session_id(session_id):
    """A plausible Stripe Checkout Session id (cs_test_... / cs_live_...). Cheap guard so a
    bad paste never reaches the Stripe API or an open redirect."""
    sid = (session_id or "").strip()
    return bool(sid) and sid.startswith("cs_") and len(sid) <= 120 and sid.replace("_", "").isalnum()


def email_for_session(session_id):
    """The email on a checkout session (customer_details.email), best-effort, or None."""
    sess = retrieve_session(session_id)
    details = _get(sess, "customer_details") or {}
    return details.get("email") if hasattr(details, "get") else None


def refund_session(session_id):
    """Refund the payment behind a checkout session. Returns (refund, None) or (None, err).
    Works for the one-time plan and for a subscription's latest invoice payment."""
    try:
        stripe = _client()
        sess = stripe.checkout.Session.retrieve(session_id)
        pi = _get(sess, "payment_intent")
        if not pi:
            # Subscription checkouts carry no top-level payment_intent; refund the latest
            # invoice's charge instead.
            sub = _get(sess, "subscription")
            if sub:
                s = stripe.Subscription.retrieve(sub, expand=["latest_invoice"])
                inv = _get(s, "latest_invoice") or {}
                pi = _get(inv, "payment_intent")
        if not pi:
            return None, "no_payment"
        refund = stripe.Refund.create(payment_intent=pi if isinstance(pi, str) else _get(pi, "id"))
        return refund, None
    except Exception as e:
        print(f"[payments] refund failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return None, "stripe_error"


def cancel_subscription_for(session_id, at_period_end=True):
    """Cancel the subscription attached to a checkout session. Returns (sub, None) or
    (None, err). at_period_end keeps access until the paid period ends (the kind default);
    pass False for an immediate cancel."""
    try:
        stripe = _client()
        sess = stripe.checkout.Session.retrieve(session_id)
        sub = _get(sess, "subscription")
        if not sub:
            return None, "no_subscription"
        if at_period_end:
            updated = stripe.Subscription.modify(sub, cancel_at_period_end=True)
        else:
            updated = stripe.Subscription.cancel(sub)
        return updated, None
    except Exception as e:
        print(f"[payments] cancel failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return None, "stripe_error"


def billing_portal_url(session_id, return_url):
    """A Stripe-hosted customer-portal URL for the customer behind a checkout session, where
    they can cancel, update their card, and see invoices. Returns (url, None) or (None, err).
    err 'no_customer' means a one-time purchase (no subscription to manage). The portal must
    be enabled once in Stripe -> Settings -> Billing -> Customer portal, else 'stripe_error'."""
    try:
        stripe = _client()
        sess = stripe.checkout.Session.retrieve(session_id)
        cust = _get(sess, "customer")
        if not cust:
            return None, "no_customer"
        ps = stripe.billing_portal.Session.create(customer=cust, return_url=return_url)
        return _get(ps, "url"), None
    except Exception as e:
        print(f"[payments] portal failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return None, "stripe_error"


def receipt_for_session(session_id):
    """(receipt_url, email) for a checkout session's charge, best-effort; either may be None.
    Used to re-send a receipt."""
    try:
        stripe = _client()
        sess = stripe.checkout.Session.retrieve(session_id)
        details = _get(sess, "customer_details") or {}
        email = details.get("email") if hasattr(details, "get") else None
        pi = _get(sess, "payment_intent")
        if not pi:
            sub = _get(sess, "subscription")
            if sub:
                s = stripe.Subscription.retrieve(sub, expand=["latest_invoice"])
                inv = _get(s, "latest_invoice") or {}
                url = _get(inv, "hosted_invoice_url")
                if url:
                    return url, email
                pi = _get(inv, "payment_intent")
        pid = pi if isinstance(pi, str) else _get(pi, "id")
        if pid:
            pio = stripe.PaymentIntent.retrieve(pid)
            charge_id = _get(pio, "latest_charge")
            if charge_id:
                ch = stripe.Charge.retrieve(charge_id if isinstance(charge_id, str) else _get(charge_id, "id"))
                return _get(ch, "receipt_url"), (email or _get(ch, "receipt_email"))
        return None, email
    except Exception as e:
        print(f"[payments] receipt lookup failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return None, None


def sales_figures(since, cap=500):
    """Figures only, for the owner's private back office: each successful Stripe charge since `since` (unix time) and how
    many checkouts were started or finished per UTC day. No name, email, card or Stripe id leaves the server; `ref` is a
    one-way hash so the same payment is recognised next time. Raises on a Stripe error, so a failure is never
    read as no sales. `complete` is False when the cap cut the list short."""
    import hashlib
    stripe = _client()

    def pull(listing):
        out = []
        for obj in listing.auto_paging_iter():
            if len(out) >= cap:
                return out, False
            out.append(obj)
        return out, True

    charges, ok1 = pull(stripe.Charge.list(limit=100, created={"gte": int(since)}))
    sessions, ok2 = pull(stripe.checkout.Session.list(limit=100, created={"gte": int(since)}))
    payments = [{"ref": hashlib.sha256(str(_get(c, "id")).encode()).hexdigest()[:12],
                 "ts": _get(c, "created"), "cents": _get(c, "amount") or 0,
                 "refunded_cents": _get(c, "amount_refunded") or 0,
                 "currency": (_get(c, "currency") or "").upper(),
                 "disputed": bool(_get(c, "disputed")), "live": bool(_get(c, "livemode"))}
                for c in charges if _get(c, "status") == "succeeded" and _get(c, "paid")]
    by_day = {}
    for s in sessions:
        day = time.strftime("%Y-%m-%d", time.gmtime(_get(s, "created") or 0))
        d = by_day.setdefault(day, {"day": day, "started": 0, "finished": 0})
        d["started"] += 1
        d["finished"] += _get(s, "status") == "complete"
    return {"payments": payments, "checkouts": [by_day[k] for k in sorted(by_day)], "complete": ok1 and ok2}


def lookup(query):
    """Admin lookup: find the Stripe checkout session for a session id OR an email. Returns a
    plain dict of the fields the admin tool shows, or {'error': ...}. Email search scans the
    recent sessions list (most recent match wins)."""
    q = (query or "").strip()
    if not q:
        return {"error": "empty"}
    try:
        stripe = _client()
        sess = None
        if q.startswith("cs_"):
            sess = stripe.checkout.Session.retrieve(q, expand=["line_items"])
        else:
            # treat as email; scan recent sessions
            ql = q.lower()
            for s in stripe.checkout.Session.list(limit=50).auto_paging_iter():
                det = _get(s, "customer_details") or {}
                em = (det.get("email") if hasattr(det, "get") else None) or ""
                if em.lower() == ql:
                    sess = stripe.checkout.Session.retrieve(_get(s, "id"), expand=["line_items"])
                    break
        if not sess:
            return {"error": "not_found"}
        details = _get(sess, "customer_details") or {}
        md = _get(sess, "metadata") or {}
        created = _get(sess, "created")
        amt = _get(sess, "amount_total")
        return {
            "id": _get(sess, "id"),
            "email": details.get("email") if hasattr(details, "get") else None,
            "mode": _get(sess, "mode"),
            "status": _get(sess, "status"),
            "payment_status": _get(sess, "payment_status"),
            "customer": _get(sess, "customer"),
            "subscription": _get(sess, "subscription"),
            "tier": (md.get("tier") if hasattr(md, "get") else None),
            "period": (md.get("period") if hasattr(md, "get") else None),
            "grants": tier_from_session(sess),
            "amount": (round(amt / 100.0, 2) if amt else None),
            "currency": (_get(sess, "currency") or "usd").upper(),
            "created": (time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(created)) if created else None),
        }
    except Exception as e:
        print(f"[payments] lookup failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return {"error": "stripe_error"}
