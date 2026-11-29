"""Exploratory analyses (BB, 29 Nov 2026): stress-test and sharpen the deployed exposure model with
the wider statistical and machine-learning toolkit, on the same backtest data as calibrate.py.

NOTHING here changes the live score. The engine still reads only the interpretable blend set by
calibrate.py. These analyses are run, their results saved, and the "how we do it" page reports
them as exploratory, with their actual numbers (good or bad).

Run:  python -m analysis.exploratory      (writes analysis/exploratory.json and EXPLORATORY.md)
Needs scikit-learn and statsmodels (analysis-only; the live server does not import them).
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Dict, List

import numpy as np
from scipy import stats

from analysis import calibrate as cal

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "analysis" / "exploratory.json"
OUT_MD = ROOT / "EXPLORATORY.md"
FEATS = ["ai", "robo", "interpersonal", "routine_structured", "job_zone", "creative", "log_median", "log_emp0"]
SEED = 7


def _r(x, n=3):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), n)


def _deployed(rows):
    w = json.loads((ROOT / "analysis" / "calibration.json").read_text(encoding="utf-8"))["deployed_model"]["weights"]
    return cal.deployed_scores(rows, w), w


def _xy(rows):
    X = np.array([[r[f] for f in FEATS] for r in rows], dtype=float)
    y = np.array([r["emp_change_pct"] for r in rows], dtype=float)
    return X, y


def bootstrap_ci(score, y, n=2000):
    """Nonparametric bootstrap 95% CIs for rank AUC (decline) and Spearman."""
    rng = np.random.default_rng(SEED)
    dec = (y < 0).astype(int)
    aucs, sps = [], []
    for _ in range(n):
        i = rng.integers(0, len(y), len(y))
        if dec[i].min() == dec[i].max():
            continue
        aucs.append(cal.auc_decline(score[i], dec[i]))
        sps.append(stats.spearmanr(-score[i], y[i]).statistic)
    q = lambda a: [_r(np.percentile(a, 2.5)), _r(np.percentile(a, 97.5))]
    return {"n_resamples": n, "auc_ci95": q(aucs), "spearman_ci95": q(sps)}


def permutation_test(score, y, n=5000):
    """Exact-style permutation test: how often does a shuffled outcome reach the observed AUC?"""
    rng = np.random.default_rng(SEED)
    dec = (y < 0).astype(int)
    obs = cal.auc_decline(score, dec)
    null = np.array([cal.auc_decline(score, rng.permutation(dec)) for _ in range(n)])
    return {"n_permutations": n, "observed_auc": _r(obs), "p_value": _r((1 + (null >= obs).sum()) / (n + 1), 5),
            "null_mean": _r(null.mean())}


def mann_whitney(score, y):
    dec = y < 0
    u = stats.mannwhitneyu(score[dec], score[~dec], alternative="greater")
    return {"U": _r(u.statistic, 1), "p_value": _r(u.pvalue, 8),
            "median_score_declined": _r(np.median(score[dec]), 1), "median_score_grew": _r(np.median(score[~dec]), 1)}


def ml_models(X, y):
    """Cross-validated machine learning: out-of-fold predictions for each model, scored on the
    same rank metrics as the deployed blend, plus permutation feature importance."""
    from sklearn.model_selection import KFold, cross_val_predict, StratifiedKFold
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.linear_model import LassoCV, ElasticNetCV, LogisticRegression, RidgeCV, BayesianRidge
    from sklearn.ensemble import RandomForestRegressor, HistGradientBoostingRegressor, GradientBoostingRegressor
    from sklearn.inspection import permutation_importance
    kf = KFold(5, shuffle=True, random_state=SEED)
    models = {
        "ridge_cv": make_pipeline(StandardScaler(), RidgeCV(alphas=np.logspace(-2, 3, 30))),
        "lasso_cv": make_pipeline(StandardScaler(), LassoCV(cv=5, random_state=SEED, max_iter=20000)),
        "elastic_net_cv": make_pipeline(StandardScaler(), ElasticNetCV(l1_ratio=[.1, .3, .5, .7, .9, .99], cv=5, random_state=SEED, max_iter=20000)),
        "bayesian_ridge": make_pipeline(StandardScaler(), BayesianRidge()),
        "random_forest": RandomForestRegressor(n_estimators=500, min_samples_leaf=5, random_state=SEED, n_jobs=-1),
        "gradient_boosting": GradientBoostingRegressor(n_estimators=300, max_depth=3, learning_rate=0.03, subsample=0.8, random_state=SEED),
        "hist_gradient_boosting": HistGradientBoostingRegressor(max_depth=4, learning_rate=0.05, max_iter=300, l2_regularization=1.0, random_state=SEED),
    }
    out = {}
    for name, m in models.items():
        oof = cross_val_predict(m, X, y, cv=kf)
        met = cal.rank_metrics(oof, y)
        out[name] = {k: met[k] for k in ("spearman", "auc_decline", "decile_top_risk_mean_change", "decile_bottom_risk_mean_change")}
    # sparse selection: which features LASSO / elastic net keep on the full data
    for name in ("lasso_cv", "elastic_net_cv"):
        m = models[name].fit(X, y)
        coef = m[-1].coef_
        out[name]["kept_features"] = [f for f, c in zip(FEATS, coef) if abs(c) > 1e-9]
        out[name]["alpha"] = _r(m[-1].alpha_, 4)
    # logistic classifier of decline, stratified CV
    dec = (y < 0).astype(int)
    lr = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000))
    p = cross_val_predict(lr, X, dec, cv=StratifiedKFold(5, shuffle=True, random_state=SEED), method="predict_proba")[:, 1]
    out["logistic_regression"] = {"auc_decline": _r(cal.auc_decline(p, dec))}
    # permutation importance on the tree ensembles (held-out by refitting per fold would be costlier;
    # here: fit on all, importance by shuffling each feature, measured in R2 drop)
    imp = {}
    for name in ("random_forest", "gradient_boosting"):
        m = models[name].fit(X, y)
        pi = permutation_importance(m, X, y, n_repeats=20, random_state=SEED, n_jobs=-1)
        imp[name] = sorted([{"feature": f, "importance": _r(v, 4)} for f, v in zip(FEATS, pi.importances_mean)],
                           key=lambda d: -d["importance"])
    out["permutation_importance"] = imp
    return out


def quantile_regression(score, y):
    import statsmodels.api as sm
    X = sm.add_constant((score - score.mean()) / score.std())
    res = {}
    for q in (0.1, 0.25, 0.5, 0.75, 0.9):
        f = sm.QuantReg(y, X).fit(q=q)
        res[f"q{int(q * 100)}"] = {"slope_per_sd": _r(f.params[1], 2), "p_value": _r(f.pvalues[1], 5)}
    return res


def vif(X):
    import statsmodels.api as sm
    from statsmodels.stats.outliers_influence import variance_inflation_factor
    Xc = sm.add_constant((X - X.mean(0)) / X.std(0))
    return {f: _r(variance_inflation_factor(Xc, i + 1), 2) for i, f in enumerate(FEATS)}


def isotonic_calibration(score, y):
    """Monotone (isotonic) map from exposure score to the probability an occupation shrank."""
    from sklearn.isotonic import IsotonicRegression
    dec = (y < 0).astype(float)
    iso = IsotonicRegression(out_of_bounds="clip").fit(score, dec)
    grid = np.percentile(score, [10, 30, 50, 70, 90])
    return [{"score_pctile": p, "score": _r(g, 1), "p_decline": _r(iso.predict([g])[0], 3)} for p, g in zip((10, 30, 50, 70, 90), grid)]


def pca_and_clusters(X, y):
    from sklearn.preprocessing import StandardScaler
    from sklearn.decomposition import PCA
    from sklearn.cluster import KMeans
    from sklearn.metrics import silhouette_score
    task = X[:, :6]                      # task-structure features only (no wage/size controls)
    Z = StandardScaler().fit_transform(task)
    pca = PCA().fit(Z)
    best = None
    sil = {}
    for k in range(2, 9):
        km = KMeans(k, n_init=20, random_state=SEED).fit(Z)
        s = silhouette_score(Z, km.labels_)
        sil[k] = _r(s)
        if best is None or s > best[1]:
            best = (k, s, km)
    k, s, km = best
    clusters = []
    for c in range(k):
        m = km.labels_ == c
        prof = {f: _r(task[m, i].mean()) for i, f in enumerate(FEATS[:6])}
        clusters.append({"cluster": c, "n": int(m.sum()), "mean_emp_change_pct": _r(y[m].mean(), 1),
                         "share_declined": _r((y[m] < 0).mean()), "profile": prof})
    kw = stats.kruskal(*[y[km.labels_ == c] for c in range(k)])
    return {"pca_variance_explained": [_r(v) for v in pca.explained_variance_ratio_],
            "pca_pc1_loadings": {f: _r(v) for f, v in zip(FEATS[:6], pca.components_[0])},
            "kmeans_silhouette_by_k": sil, "kmeans_best_k": k, "kmeans_best_silhouette": _r(s),
            "clusters": sorted(clusters, key=lambda d: d["mean_emp_change_pct"]),
            "kruskal_wallis_across_clusters": {"H": _r(kw.statistic, 2), "p_value": _r(kw.pvalue, 8)}}


def correlation_matrix(X):
    rho = stats.spearmanr(X).statistic
    return {FEATS[i]: {FEATS[j]: _r(rho[i, j], 2) for j in range(len(FEATS))} for i in range(len(FEATS))}


def run() -> Dict:
    rows = cal.build_dataset(2020, 2025)
    X, y = _xy(rows)
    score, w = _deployed(rows)
    res = {
        "note": "Exploratory analyses. They test and sharpen the deployed model; none of them sets the live score.",
        "n_occupations": len(rows), "horizon": "2020-2025 (OEWS May)", "outcome": "5-year employment change (%)",
        "deployed_weights": w,
        "deployed_bootstrap": bootstrap_ci(score, y),
        "deployed_permutation_test": permutation_test(score, y),
        "deployed_mann_whitney": mann_whitney(score, y),
        "machine_learning_cv": ml_models(X, y),
        "quantile_regression": quantile_regression(score, y),
        "variance_inflation": vif(X),
        "isotonic_p_decline": isotonic_calibration(score, y),
        "pca_kmeans": pca_and_clusters(X, y),
        "spearman_feature_matrix": correlation_matrix(X),
    }
    r22 = cal.build_dataset(2022, 2025)
    if r22:
        X2, y2 = _xy(r22)
        s2, _ = _deployed(r22)
        res["post_2022_holdout"] = {"n": len(r22), **{k: v for k, v in cal.rank_metrics(-s2, y2).items() if k in ("spearman", "auc_decline")},
                                    "bootstrap": bootstrap_ci(s2, y2, 1000)}
    return res


if __name__ == "__main__":
    out = run()
    OUT_JSON.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("n_occupations", "deployed_bootstrap", "deployed_permutation_test")}, indent=1))
    ml = out["machine_learning_cv"]
    for k, v in ml.items():
        if isinstance(v, dict) and "auc_decline" in v:
            print(f"{k:24s} AUC {v.get('auc_decline')}  rho {v.get('spearman')}  kept {v.get('kept_features', '')}")
    print("perm importance RF:", ml["permutation_importance"]["random_forest"][:4])
    print("kmeans best k", out["pca_kmeans"]["kmeans_best_k"], [(c["n"], c["mean_emp_change_pct"]) for c in out["pca_kmeans"]["clusters"]])
    print("PCA var", out["pca_kmeans"]["pca_variance_explained"][:3], "quantile", out["quantile_regression"])
    print("iso", out["isotonic_p_decline"]); print("post2022", out.get("post_2022_holdout"))


def write_md(res: Dict) -> None:
    """Human-readable record of every exploratory analysis and its result."""
    ml = res["machine_learning_cv"]; bs = res["deployed_bootstrap"]; pt = res["deployed_permutation_test"]
    L = ["# JobBreak - Exploratory analyses\n",
         "Run by `python -m analysis.exploratory`. These analyses test and sharpen the deployed model; "
         "none of them sets the live score (the engine reads only the interpretable blend from calibrate.py).\n",
         f"Data: {res['n_occupations']} occupations, {res['horizon']}, outcome = {res['outcome']}.\n",
         "## Is the deployed ranking real?\n",
         f"- Bootstrap ({bs['n_resamples']} resamples): AUC 95% CI {bs['auc_ci95']}, Spearman 95% CI {bs['spearman_ci95']}.",
         f"- Permutation test ({pt['n_permutations']} shuffles): observed AUC {pt['observed_auc']}, p = {pt['p_value']}.",
         f"- Mann-Whitney U (declined vs grew): {res['deployed_mann_whitney']}.\n",
         "## Machine-learning challengers (5-fold out-of-fold)\n",
         "| Model | AUC (decline) | Spearman | Top-risk decile | Bottom-risk decile |", "|---|---|---|---|---|"]
    for k, v in ml.items():
        if isinstance(v, dict) and "auc_decline" in v:
            L.append(f"| {k} | {v.get('auc_decline')} | {v.get('spearman', '')} | {v.get('decile_top_risk_mean_change', '')} | {v.get('decile_bottom_risk_mean_change', '')} |")
    L += ["\nChallengers include wage and employment-size controls; the live score uses task structure only.\n",
          f"- LASSO kept: {ml['lasso_cv'].get('kept_features')}; elastic net kept: {ml['elastic_net_cv'].get('kept_features')}.",
          f"- Permutation importance (random forest): {ml['permutation_importance']['random_forest']}.",
          f"- Permutation importance (gradient boosting): {ml['permutation_importance']['gradient_boosting']}.\n",
          "## Distributional and calibration checks\n",
          f"- Quantile regression of job change on exposure (slope per SD): {res['quantile_regression']}.",
          f"- Isotonic P(decline) by exposure percentile: {res['isotonic_p_decline']}.",
          f"- Variance inflation factors: {res['variance_inflation']}.\n",
          "## Structure\n",
          f"- PCA variance explained: {res['pca_kmeans']['pca_variance_explained']}; PC1 loadings {res['pca_kmeans']['pca_pc1_loadings']}.",
          f"- K-means silhouette by k: {res['pca_kmeans']['kmeans_silhouette_by_k']}; best k = {res['pca_kmeans']['kmeans_best_k']}.",
          f"- Clusters: {res['pca_kmeans']['clusters']}.",
          f"- Kruskal-Wallis across clusters: {res['pca_kmeans']['kruskal_wallis_across_clusters']}.\n"]
    for key, title in (("census", "## Census Bureau survey data (CPS)"), ("sec", "## Corporate filings (SEC EDGAR)")):
        if res.get(key):
            L += [title + "\n", "```json", json.dumps(res[key], indent=1)[:6000], "```\n"]
    OUT_MD.write_text("\n".join(L), encoding="utf-8")


# ------------------------------------------------------------------ Census Bureau survey (CPS)
CENSUS_DIR = ROOT / "data" / "sources" / "census"


def _read_pipe(name):
    out = []
    for line in (CENSUS_DIR / name).read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or line.startswith("occupation|") or not line.strip():
            continue
        out.append(line.split("|"))
    return out


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _tokens(t):
    import re
    stop = {"and", "or", "the", "of", "all", "other", "except", "including", "workers", "occupations"}
    return {w for w in re.findall(r"[a-z]+", t.lower()) if w not in stop}


def census(engine) -> Dict:
    """Join CPS 2025 (Census Bureau for BLS) worker demographics to our occupations by title, then
    ask who works in the most exposed jobs. Only confident title matches are kept."""
    age = {r[0]: r for r in _read_pipe("cps_age_by_occupation_2025.txt")}
    demo = {r[0]: r for r in _read_pipe("cps_demographics_by_occupation_2025.txt")}
    total_emp = _num(age["Total employed"][1])
    rows, seen = [], set()
    for name, a in age.items():
        d = demo.get(name)
        if name == "Total employed" or "occupations" in name.lower():   # CPS group/subtotal rows
            continue
        occ = engine.snapshot.match_title(name)
        if not d or not occ:
            continue
        ta, tb = _tokens(name), _tokens(occ["title"])
        if not ta or len(ta & tb) / len(ta | tb) < 0.6:
            continue
        soc6 = occ["soc"][:7]
        if soc6 in seen:
            continue
        seen.add(soc6)
        tot = _num(a[1])
        lvl = engine.resilience_level(round(engine.display_exposure(occ)))
        rows.append({"cps": name, "soc": occ["soc"], "level": lvl, "total_k": tot,
                     "median_age": _num(a[9]), "share_55p": ((_num(a[7]) or 0) + (_num(a[8]) or 0)) / tot if tot else None,
                     "share_u25": ((_num(a[2]) or 0) + (_num(a[3]) or 0)) / tot if tot else None,
                     "pct_women": _num(d[2]), "pct_black": _num(d[4]), "pct_asian": _num(d[5]), "pct_hispanic": _num(d[6])})
    W = np.array([r["total_k"] for r in rows])
    L = np.array([r["level"] for r in rows], dtype=float)
    hi = L <= 3
    res = {"source": "Current Population Survey 2025 annual averages (US Census Bureau for BLS), tables 11 and 11b",
           "n_matched_occupations": len(rows), "workers_covered_k": _r(W.sum(), 0),
           "share_of_all_employed": _r(W.sum() / total_emp), "workers_in_level_1_3_k": _r(W[hi].sum(), 0)}

    def wshare(key, scale=100.0):
        v = np.array([(r[key] if r[key] is not None else np.nan) for r in rows], dtype=float)
        ok = ~np.isnan(v)
        g = v[ok] / scale * W[ok]                  # people in the group, per occupation (thousands)
        hi_ok = hi[ok]
        return {"share_of_level_1_3_jobs": _r(g[hi_ok].sum() / W[ok][hi_ok].sum()),
                "share_of_all_jobs": _r(g.sum() / W[ok].sum()),
                "mean_level_for_group": _r((L[ok] * g).sum() / g.sum(), 2),
                "mean_level_everyone": _r((L[ok] * W[ok]).sum() / W[ok].sum(), 2)}

    res["groups"] = {"women": wshare("pct_women"), "black": wshare("pct_black"), "asian": wshare("pct_asian"),
                     "hispanic": wshare("pct_hispanic"), "age_55_plus": wshare("share_55p", 1.0),
                     "age_16_24": wshare("share_u25", 1.0)}
    cors = {}
    for key in ("median_age", "pct_women", "pct_black", "pct_asian", "pct_hispanic", "share_55p", "share_u25"):
        v = np.array([(r[key] if r[key] is not None else np.nan) for r in rows], dtype=float)
        ok = ~np.isnan(v)
        sp = stats.spearmanr(L[ok], v[ok])
        cors[key] = {"spearman_with_level": _r(sp.statistic), "p_value": _r(sp.pvalue, 6), "n": int(ok.sum())}
    res["spearman_level_vs_demographics"] = cors
    # weighted least squares: Level on demographic composition (employment weights)
    import statsmodels.api as sm
    keys = ["median_age", "pct_women", "pct_black", "pct_hispanic", "pct_asian"]
    M = np.array([[r[k] for k in keys] for r in rows], dtype=float)
    ok = ~np.isnan(M).any(1)
    Z = (M[ok] - M[ok].mean(0)) / M[ok].std(0)
    f = sm.WLS(L[ok], sm.add_constant(Z), weights=W[ok]).fit()
    res["wls_level_on_demographics"] = {"n": int(ok.sum()), "r2": _r(f.rsquared),
                                        "std_coef": {k: {"coef": _r(f.params[i + 1]), "p": _r(f.pvalues[i + 1], 5)} for i, k in enumerate(keys)}}
    return res


# ---------------------------------------------------------------------- SEC EDGAR filings
SEC_DIR = ROOT / "data" / "sources" / "sec"


def sec() -> Dict:
    """Trend in 10-K/10-Q/8-K filings that mention 'artificial intelligence' alongside workforce-cut
    language, with a Poisson log-linear trend test and the share of all AI-mentioning filings."""
    import statsmodels.api as sm
    d = json.loads((SEC_DIR / "sec_ai_workforce_filings_quarterly.json").read_text(encoding="utf-8"))
    qs = d["quarterly"]
    A = np.array([sum(q[k]["value"] for k in ("A1", "A2", "A3")) for q in qs], dtype=float)
    B = np.array([q["B_ai"]["value"] for q in qs], dtype=float)
    t = np.arange(len(qs)) / 4.0                                   # years since 2019Q1
    q4 = np.array([1.0 if q["quarter"][-1] == "1" else 0.0 for q in qs])   # 10-K season dummy
    X = sm.add_constant(np.column_stack([t, q4]))
    trend = sm.GLM(A, X, family=sm.families.Poisson()).fit(scale="X2")          # quasi-Poisson
    rel = sm.GLM(A, X, family=sm.families.Poisson(), offset=np.log(B)).fit(scale="X2")
    pre = np.array([q["quarter"] < "2023Q1" for q in qs])
    years = {}
    for q, a, b in zip(qs, A, B):
        y = q["quarter"][:4]
        years.setdefault(y, [0, 0]); years[y][0] += a; years[y][1] += b
    return {"source": "SEC EDGAR full-text search, forms " + d["forms"] + ", run " + d["run_date"],
            "queries": d["queries"], "note": "A = sum of the three AI + workforce-cut phrase pairs (file-level hits; a filing can count more than once).",
            "by_year": {y: {"ai_and_cuts": int(v[0]), "ai_any": int(v[1]), "share_pct": _r(100 * v[0] / v[1], 2)} for y, v in years.items()},
            "mean_per_quarter_pre_2023": _r(A[pre].mean(), 1), "mean_per_quarter_2023_on": _r(A[~pre].mean(), 1),
            "fold_change_2023_on": _r(A[~pre].mean() / A[pre].mean(), 2),
            "quasi_poisson_trend": {"growth_per_year_pct": _r(100 * (np.exp(trend.params[1]) - 1), 1), "p_value": _r(trend.pvalues[1], 6)},
            "rate_vs_all_ai_filings": {"rate_ratio_per_year": _r(np.exp(rel.params[1]), 3), "p_value": _r(rel.pvalues[1], 5)},
            "top_sics_reduction_in_force_2024_2025": d["tallies"]["A1"].get("top15_sics_from_paged_hits", [])[:8]}


def headcounts() -> Dict:
    """Year-end headcount read from each company's 10-K text (data/sources/sec/sec_headcounts_10k_text.json):
    peak since FY2019 vs the latest filing. Dell is measured from FY2022, after the VMware spin-off,
    so the VMware staff in earlier totals do not count as cuts."""
    d = json.loads((SEC_DIR / "sec_headcounts_10k_text.json").read_text(encoding="utf-8"))
    names = {"META": "Meta", "MSFT": "Microsoft", "GOOGL": "Alphabet (Google)", "AMZN": "Amazon", "CRM": "Salesforce",
             "INTC": "Intel", "CSCO": "Cisco", "ORCL": "Oracle", "DELL": "Dell", "HPQ": "HP", "WDAY": "Workday",
             "UPS": "UPS", "C": "Citigroup", "WFC": "Wells Fargo", "CHGG": "Chegg", "DBX": "Dropbox", "PYPL": "PayPal"}
    out = []
    for c in d["companies"]:
        s = [x for x in c["series"] if x.get("headcount")]
        if c["ticker"] == "DELL":
            s = [x for x in s if x["fiscal_year"] >= 2022]
        if len(s) < 2:
            continue
        pk = max(s, key=lambda x: x["headcount"]); la = max(s, key=lambda x: x["fiscal_year"])
        out.append({"ticker": c["ticker"], "name": names.get(c["ticker"], c.get("name")), "peak_fy": pk["fiscal_year"],
                    "peak": pk["headcount"], "latest_fy": la["fiscal_year"], "latest": la["headcount"],
                    "change_pct": _r(100 * (la["headcount"] / pk["headcount"] - 1), 1),
                    "fewer_than_peak": pk["headcount"] - la["headcount"]})
    out.sort(key=lambda x: x["change_pct"])
    return {"source": "SEC EDGAR 10-K annual reports, headcount sentence in the text (Human Capital / Employees)",
            "run_date": d.get("run_date"), "companies": out,
            "total_fewer_than_peak": int(sum(x["fewer_than_peak"] for x in out)),
            "n_down_from_peak": sum(1 for x in out if x["change_pct"] < 0), "n": len(out)}
