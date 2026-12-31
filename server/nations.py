"""Canadian and UK figures for the school and college portals and the local job pages.

Pay, the number of people employed, the job outlook and the schooling come from each country's own government data (see
ingest/intl_sources.py). A figure that a country does not publish for a job is shown as not published, never replaced with the US one.
The level and the task ratings describe the work itself and come from US task data everywhere; the pages say so."""

from typing import Any, Dict, Optional

TEER = {        # NOC 2021: the second digit of the code. Wording follows the official TEER descriptions.
    "0": ("Usually a degree or diploma plus experience", None),
    "1": ("University degree", "a university degree"),
    "2": ("College diploma or apprenticeship", "a college diploma or an apprenticeship of two years or more"),
    "3": ("Short college program, apprenticeship or on-the-job training", "a college program or apprenticeship of under two years, or on-the-job training"),
    "4": ("High school diploma", "a high school diploma"),
    "5": ("No set requirement", None),
}
NATIONS: Dict[str, Dict[str, Any]] = {
    "us": {"code": "us", "name": "US", "in": "the US", "symbol": "$", "span": "2025 to 2035", "school": True, "growth": True},
    "ca": {"code": "ca", "name": "Canada", "in": "Canada", "symbol": "C$", "span": "2026 to 2035", "school": True, "growth": True,
           "areas": {"toronto": "Toronto region", "ontario": "Ontario"},
           "source": "Pay: Government of Canada Job Bank wages, 2026. Jobs and outlook: Canadian Occupational Projection System 2026 to 2035, Employment and Social "
                     "Development Canada. Schooling: National Occupational Classification 2021. Contains information licensed under the Open Government Licence - Canada."},
    "uk": {"code": "uk", "name": "UK", "in": "the UK", "symbol": "\u00a3", "span": None, "school": False, "growth": False,
           "source": "Pay: Office for National Statistics, Annual Survey of Hours and Earnings, 2026 provisional, or 2024 where the newer figure is withheld. Jobs: Annual "
                     "Population Survey, July 2025 to June 2026. Contains public sector information licensed under the Open Government Licence v3.0."},
}


def nation(code: Any) -> Dict[str, Any]:
    return NATIONS.get(str(code or "us").lower(), NATIONS["us"])


def figures(engine, soc: str, code: str) -> Optional[Dict[str, Any]]:
    """{pay, jobs, growth, group, ...} for a job in Canada or the UK, or None when the country has no matching group."""
    ov = engine.overlays.get(code) or {}
    row = (ov.get("soc_jobs") or {}).get(soc) or (ov.get("soc_jobs") or {}).get(soc[:7])
    if not row:
        return None
    pay = ov["soc_median"].get(soc) or ov["soc_median"].get(soc[:7])
    return {**row, "pay": pay, "older": soc[:7] in (ov.get("soc_older") or []) or None}


def schooling(row: Optional[Dict[str, Any]]) -> tuple:
    return TEER.get((row or {}).get("teer"), ("Not published", None))


def localize(engine, r: Dict[str, Any], code: str, area: Optional[str] = None) -> Dict[str, Any]:
    """A career page's facts with the country's own figures. The input is shared, so it is copied, not changed."""
    f = figures(engine, r["soc"], code)
    table, said = schooling(f)
    out = {**r, "pay": (f or {}).get("pay"), "growth": (f or {}).get("growth"), "people": (f or {}).get("jobs"), "group": (f or {}).get("group"), "outlook": (f or {}).get("outlook"),
           "older": (f or {}).get("older"), "school": table, "school_said": said, "local": (f or {}).get(area) if area else None}
    moves = []
    for m in r["moves_all"]:
        g = figures(engine, m["soc"], code)
        if not g or not g["pay"] or (g.get("growth") is not None and g["growth"] < 0):
            continue                    # not known here, or expected to shrink here
        if not m["picked"] and out["pay"] and g["pay"] < 0.9 * out["pay"]:
            continue
        moves.append({**m, "pay": g["pay"], "growth": g.get("growth"), "school": schooling(g)[0]})
    out["moves"] = moves if r["moves_all"] and r["moves_all"][0]["picked"] else moves[:2]
    return out
