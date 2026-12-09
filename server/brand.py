"""The public name of the site, kept in one place.

The site was built as JobBreak and that name is written through the pages, the emails and the
translations. The new name, WeReinAI (BB, 9 Dec 2026), is switched on here instead of by editing
every one of those places, so it can be built, looked at and turned on or off without a second
code change:

  - JOBCAST_BRAND=wereinai (or jobbreak) on the host forces one name everywhere.
  - Otherwise a visit to a name's own address (wereinai.com) shows that name, so the new site can
    be seen at its own address while the old one still runs.
  - Otherwise the main address (JOBCAST_PRIMARY_HOST) decides, and with nothing set it is JobBreak.

An address that is being retired (JOBCAST_MOVE_FROM_HOSTS) never decides the name: payment
webhooks still arrive there after a move, and the emails they send must carry the current name.
"""
import contextlib
import contextvars
import os

# Set by using(): the name a piece of work is being done for, whatever address it arrived at.
_FOR = contextvars.ContextVar("brand_for", default=None)

OLD_NAME = "JobBreak"
# Stands for the old name in a page that must still show it ("formerly JobBreak"); put back by apply().
KEEP_OLD = "[[former-name]]"

BRANDS = {
    "jobbreak": {"key": "jobbreak", "name": "JobBreak", "head": "Job", "tail": "Break",
                 "host": "getjobbreak.com", "support": "support@jobbreak.ai", "statement": "JOBBREAK", "icon": "/static/icon.svg", "mark": "", "student_mark": "", "was": ""},
    "wereinai": {"key": "wereinai", "name": "WeReinAI", "head": "WeRein", "tail": "AI",
                 "host": "wereinai.com", "support": "support@wereinai.com", "icon": "/static/icon-wereinai.svg",
                 # The emblem shown beside the name. It moves: the stallion rears once when the page opens,
                 # then holds the still mark. Main pages show a western rider; school and college pages
                 # show a graduate man and woman taking turns (BB, 9 Dec 2026). "icon" is the still
                 # version for browser tabs and phone tiles, which cannot move. All are placeholders
                 # until the illustrator's final art.
                 "mark": "/static/icon-wereinai-anim.svg", "student_mark": "/static/icon-wereinai-grad-anim.svg",
                 "was": OLD_NAME},
}
DEFAULT = BRANDS["jobbreak"]


def by_host(host):
    host = (host or "").split(":")[0].strip().lower()
    if host.startswith("www."):
        host = host[4:]
    for b in BRANDS.values():
        if host and host == b["host"]:
            return b
    return None


def here():
    """The name whose own address this visit is on, or None: not one of our addresses, an address
    being retired, or no visit at all (a script, a scheduled job)."""
    try:
        from flask import has_request_context, request
        if has_request_context():
            host = (request.host or "").split(":")[0].lower()
            retired = {h.strip().lower() for h in (os.environ.get("JOBCAST_MOVE_FROM_HOSTS") or "").split(",")}
            if host not in retired:
                return by_host(host)
    except Exception:
        pass
    return None


@contextlib.contextmanager
def using(key):
    """Do a piece of work under one name. A payment made on wereinai.com is confirmed by a webhook
    that arrives at the main address; the email it sends must still say WeReinAI and link there.
    An unknown or empty key changes nothing."""
    b = BRANDS.get((key or "").strip().lower())
    token = _FOR.set(b) if b else None
    try:
        yield
    finally:
        if token is not None:
            _FOR.reset(token)


def current():
    forced = BRANDS.get((os.environ.get("JOBCAST_BRAND") or "").strip().lower())
    return _FOR.get() or forced or here() or by_host(os.environ.get("JOBCAST_PRIMARY_HOST")) or DEFAULT


def name():
    return current()["name"]


def site():
    """The address to print in emails and share links, without https://. A visitor on one of our
    own addresses gets that address back, so an email asked for on wereinai.com leads to wereinai.com
    while both sites run. Anything else (a payment webhook at a retired address, a scheduled job)
    gets the main address."""
    visited = _FOR.get() or here()
    if visited:
        return visited["host"]
    return (os.environ.get("JOBCAST_PRIMARY_HOST") or "").strip().lower() or current()["host"]


def url():
    return "https://" + site()


def statement_suffix():
    """The word added to the card-statement line for a sale under the current name, or "".

    The payment account is named WeReinAI (BB, 9 Dec 2026), so every statement starts WEREINAI.
    A sale made on getjobbreak.com adds JOBBREAK ("WEREINAI* JOBBREAK"), so a buyer who only met
    the old name still recognises the charge. JOBCAST_STATEMENT_SUFFIX_<NAME> overrides it; set
    it empty to switch it off. The bank shows 22 characters at most, which leaves 12 for this."""
    b = current()
    raw = os.environ.get("JOBCAST_STATEMENT_SUFFIX_" + b["key"].upper())
    if raw is None:
        raw = b.get("statement") or ""
    word = "".join(ch for ch in raw.upper() if ch.isascii() and (ch.isalnum() or ch in " .-"))
    word = word.strip()[:12].strip()
    return word if any(ch.isalpha() for ch in word) else ""


def support_email():
    """The inbox shown on the help pages and used by the contact form: each name has its own
    (both forward to the owner's mailbox, set up at the registrar 9 Dec 2026). The host can set
    another: JOBCAST_SUPPORT_EMAIL for JobBreak, JOBCAST_SUPPORT_EMAIL_WEREINAI for WeReinAI."""
    b = current()
    own = os.environ.get("JOBCAST_SUPPORT_EMAIL_" + b["key"].upper())
    shared = os.environ.get("JOBCAST_SUPPORT_EMAIL") if b is DEFAULT else None
    return (own or shared or b["support"]).strip()


def apply(text):
    """Write the current name wherever the text says JobBreak."""
    if not text or not isinstance(text, str):
        return text
    n = name()
    if n != OLD_NAME and OLD_NAME in text:
        text = text.replace(OLD_NAME, n)
    return text.replace(KEEP_OLD, OLD_NAME) if KEEP_OLD in text else text
