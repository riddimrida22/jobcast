"""Turn the official Canadian and UK downloads into the small, committed source files that ca_overlay and uk_overlay read.

Run: python -m ingest.intl_sources <folder with the downloads>, then python -m ingest.ca_overlay and python -m ingest.uk_overlay

Canada, both under the Open Government Licence - Canada:
  2a71-das-wage2026opendata-esdc-all-18nov2026-vf.csv   Job Bank wages: Canada (ER00), Ontario (ER35), Toronto region (ER3530)
  summary_sommaire_2026_2035.csv                        COPS: people employed in 2025, growth 2026-2035, expected conditions
UK, both under the Open Government Licence v3.0:
  PROV - Occupation  SOC20 (4) Table 14.7a   Annual pay - Gross 2026.xlsx   ONS ASHE, all employees
  nm218_uk_soc2020_latest.csv                           ONS Annual Population Survey through Nomis: people employed
"""
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "data" / "sources"
OGL_CA, OGL_UK = "Open Government Licence - Canada", "Open Government Licence v3.0"
WAGES = "https://open.canada.ca/data/en/dataset/adad580f-76b0-4502-bd05-20c125de9116"
COPS = "https://open.canada.ca/data/en/dataset/e80851b8-de68-43bd-a85c-c72e1b3a3890"
ASHE = ("https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/earningsandworkinghours/datasets/"
        "occupation4digitsoc2010ashetable14")


def find(base, name):
    got = [p for p in Path(base).rglob(name)]
    if len(got) != 1:
        raise SystemExit(f"{name}: found {len(got)} files, need exactly 1")
    return got[0]


def num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def write(path, rows):
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    print(path.name, len(rows) - 1, "groups")


def canada(base):
    out = {"_meta": {"source": "Government of Canada Job Bank - Wages (2026 open data), prevailing wages by NOC 2021", "url": WAGES, "licence": OGL_CA,
                     "file": "2a71-das-wage2026opendata-esdc-all-18nov2026-vf.csv", "classification": "NOC 2021 v1.0, 5-digit unit groups", "currency": "CAD",
                     "measure": "median wage; hourly medians annualized at 2080 h/yr (40h x 52wk) full-time equiv; annual-flagged occupations used as-is",
                     "areas": {"annual_cad": "Canada", "ontario": "Ontario", "toronto": "Toronto economic region"}}}
    want = {"ER00": "annual_cad", "ER35": "ontario", "ER3530": "toronto"}
    with open(find(base, "2a71-das-wage2026opendata-esdc-all-18nov2026-vf.csv"), encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            key, m = want.get(r["ER_Code_Code_RE"]), num(r["Median_Wage_Salaire_Median"])
            noc = re.sub(r"\D", "", r["NOC_CNP"])
            if not key or len(noc) != 5:
                continue
            row = out.setdefault(noc, {"title_en": r["NOC_Title_eng"], "title_fr": r["NOC_Title_fra"], "annual_cad": None})
            if m:
                row[key] = round(m if r["Annual_Wage_Flag_Salaire_annuel"].strip() == "1" else m * 2080)
    write(ROOT / "ca" / "jobbank_noc_2026.json", out)

    out = {"_meta": {"source": "Employment and Social Development Canada, Canadian Occupational Projection System (COPS) 2026-2035", "url": COPS, "licence": OGL_CA,
                     "file": "summary_sommaire_2026_2035.csv", "classification": "NOC 2021 5-digit unit groups",
                     "measure": "jobs: people employed in 2025; growth_pct: employment growth 2026-2035 as a share of 2025"}}
    with open(find(base, "summary_sommaire_2026_2035.csv"), encoding="cp1252", newline="") as f:
        for r in csv.DictReader(f):
            noc, jobs, up = r["NOC2021_CNP2021"].strip(), num(r["Employment_emploi_2025"]), num(r["Employment_Growth_Croissance_emploi"])
            if re.fullmatch(r"\d{5}", noc) and noc != "00000" and jobs and up is not None:
                out[noc] = {"title": r["Occupation_Name"].strip(), "jobs": round(jobs), "growth_pct": round(100 * up / jobs, 1), "outlook": r["Future_Labour_Market_Conditions"].strip()}
    write(ROOT / "ca" / "cops_2026_2035.json", out)


def uk(base):
    import openpyxl
    out = {"_meta": {"source": "UK ONS Annual Survey of Hours and Earnings (ASHE), Table 14.7a Annual pay - Gross, All employees", "edition": "2026 provisional", "url": ASHE,
                     "licence": OGL_UK, "classification": "SOC2020 4-digit unit groups", "currency": "GBP", "measure": "median gross annual pay", "field": "median_annual_gbp",
                     "note": "a missing median was withheld by ONS as unreliable or disclosive"}}
    wb = openpyxl.load_workbook(find(base, "PROV - Occupation*Table 14.7a*Annual pay - Gross 2026.xlsx"), read_only=True, data_only=True)
    for r in wb["All"].iter_rows(values_only=True):
        code = str(r[1] or "").strip().lstrip("'")
        if re.fullmatch(r"\d{4}", code):
            out[code] = {"title": re.sub(r"\s+", " ", str(r[0])).strip(), "median_annual_gbp": num(r[3]), "n_jobs_thousand": num(r[2])}
    write(ROOT / "uk" / "ashe_t14_7a_2026p.json", out)

    out = {"_meta": {"source": "UK ONS Annual Population Survey, employment by occupation (SOC 2020), through Nomis", "period": "July 2025 to June 2026",
                     "url": "https://www.nomisweb.co.uk/datasets/aps218", "licence": OGL_UK, "measure": "jobs: people employed, UK"}}
    with open(find(base, "nm218_uk_soc2020_latest.csv"), encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            m = re.fullmatch(r"(\d{4}) : (.+)", r["SOC2020_FULL_NAME"].strip())
            if m and r["MEASURES_NAME"] == "Value" and num(r["OBS_VALUE"]):
                out[m.group(1)] = {"title": m.group(2), "jobs": round(num(r["OBS_VALUE"]))}
    write(ROOT / "uk" / "aps_soc2020_2026.json", out)


if __name__ == "__main__":
    canada(sys.argv[1])
    uk(sys.argv[1])
