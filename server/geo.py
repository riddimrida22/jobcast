"""Where a visitor is, and what follows from it: which country's pay and pages they see,
whether advertising pixels may load, and which local job pages are offered to search engines.

Cloudflare sits in front of the site and adds CF-IPCountry (a two-letter code). Nothing here
stores an IP address. If the header is missing, the browser's own language region is the fallback."""

from typing import Any, Dict, List, Optional

# Visitor's ISO country -> the site's country code (riskcore/countries.py).
SITE = {"GB": "uk", "CA": "ca"}

# Advertising cookies need the visitor's consent first in the UK and the EEA (and Switzerland),
# and the site has no consent step, so no advertising pixel loads there at all.
NO_PIXEL = frozenset((
    "GB GG JE IM CH IS LI NO AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE"
).split())

# How each local edition is named in an address, a title and an hreflang tag.
LOCAL = {
    "uk": {"hreflang": "en-gb", "in": "in the UK", "pay_note": "full and part time, ONS"},
    "ca": {"hreflang": "en-ca", "in": "in Canada", "pay_note": "Job Bank Canada"},
}

# Local pages exist for every job with local pay, but only these widely searched jobs are offered to
# search engines (sitemap, own canonical address, hreflang). The rest point back to the main page, so a
# young site does not hand Google two thousand near-copies. Widen once these are indexed.
INDEXED = frozenset("""
13-2011 23-1011 43-9021 43-4051 43-3031 43-6014 43-4171 15-1252 15-1251 15-1212 15-2051 15-1255 27-1024
27-3043 27-3091 27-3023 27-3041 27-4021 11-2021 13-1161 13-1071 11-3121 13-2051 13-2052 13-2053 13-2082
15-2011 23-2011 29-1141 29-1051 29-1224 29-1123 29-1122 29-2034 29-1131 21-1021 21-1014 19-3033 25-2021
25-2031 25-1199 25-4022 25-9042 17-1011 17-2051 17-2141 17-3011 47-2111 47-2152 47-2031 47-2061 49-3023
49-9021 51-4121 53-3032 53-3033 53-2011 53-7065 41-2011 41-2031 41-9022 41-9041 41-3041 35-2014 35-3031
39-5012 33-3051 33-2011 31-1122 13-1111 11-3031 43-3071 13-1022 27-3031 15-1232 15-1244 15-1253 11-9021
37-2011
""".split())


def visitor_country(req) -> str:
    """ISO country of this request ('' when unknown)."""
    c = (req.headers.get("CF-IPCountry") or "").strip().upper()
    return c if len(c) == 2 and c.isalpha() and c != "XX" else ""


def _language_region(req) -> str:
    first = (req.headers.get("Accept-Language") or "").split(",")[0].split(";")[0].strip()
    parts = first.replace("_", "-").split("-")
    return parts[-1].upper() if len(parts) > 1 and len(parts[-1]) == 2 else ""


# The plan is not sold to visitors in the UK until UK VAT is settled (BB, 6 Dec 2026): overseas sellers
# owe it from the first sale. The Isle of Man is in the same VAT area. Goes by where the visitor is, not
# by the edition on screen, and /checkout enforces it. Empty this set to start selling there.
NO_SALE = frozenset(("GB", "IM"))


def sale_allowed(req) -> bool:
    return (visitor_country(req) or _language_region(req)) not in NO_SALE


def mark_us_dollars(req, shown: str) -> bool:
    """Write prices as US$ for someone in Canada or reading the Canadian pages (the charge is in USD)."""
    return shown == "ca" or (visitor_country(req) or _language_region(req)) == "CA"


def path_country(path: str) -> Optional[str]:
    """'uk' for /uk/jobs/..., 'ca' for /ca/jobs/..., otherwise None."""
    c = (path or "")[1:].split("/", 1)[0]
    return c if c in LOCAL else None


def detected_country(req) -> Optional[str]:
    """The site country to show someone who has not picked one, or None for the default."""
    return SITE.get(visitor_country(req) or _language_region(req))


def pixels_allowed(req) -> bool:
    return (visitor_country(req) or _language_region(req)) not in NO_PIXEL


def local_median(engine, occ: Dict[str, Any], code: str) -> Optional[float]:
    """Local median pay for a job, or None. A local page exists only where this does."""
    table = (engine.overlays.get(code) or {}).get("soc_median") or {}
    return table.get(occ["soc"]) or table.get(occ["soc"][:7])


def indexed(engine, occ: Dict[str, Any], code: str) -> bool:
    return (occ["soc"].endswith(".00") and occ["soc"][:7] in INDEXED
            and bool(local_median(engine, occ, code)))


def alternates(engine, occ: Dict[str, Any], base: str) -> List[Dict[str, str]]:
    """hreflang set for a job, the same on every edition of it. Empty when it has no indexed local page."""
    codes = [c for c in LOCAL if indexed(engine, occ, c)]
    if not codes:
        return []
    main = "%s/jobs/%s" % (base, occ["soc"])
    out = [{"lang": "x-default", "url": main}, {"lang": "en-us", "url": main}]
    return out + [{"lang": LOCAL[c]["hreflang"], "url": "%s/%s/jobs/%s" % (base, c, occ["soc"])} for c in codes]
