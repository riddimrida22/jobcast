# JobBreak - Exploratory analyses

Run by `python -m analysis.exploratory`. These analyses test and sharpen the deployed model; none of them sets the live score (the engine reads only the interpretable blend from calibrate.py).

Data: 702 occupations, 2020-2025 (OEWS May), outcome = 5-year employment change (%).

## Is the deployed ranking real?

- Bootstrap (2000 resamples): AUC 95% CI [0.648, 0.724], Spearman 95% CI [0.254, 0.387].
- Permutation test (5000 shuffles): observed AUC 0.686, p = 0.0002.
- Mann-Whitney U (declined vs grew): {'U': 82830.0, 'p_value': 0.0, 'median_score_declined': 46.6, 'median_score_grew': 41.2}.

## Machine-learning challengers (5-fold out-of-fold)

| Model | AUC (decline) | Spearman | Top-risk decile | Bottom-risk decile |
|---|---|---|---|---|
| ridge_cv | 0.727 | 0.419 | -5.4 | 18.9 |
| lasso_cv | 0.719 | 0.404 | -7.7 | 21.2 |
| elastic_net_cv | 0.721 | 0.406 | -7.8 | 21.0 |
| bayesian_ridge | 0.729 | 0.422 | -5.8 | 18.7 |
| random_forest | 0.734 | 0.438 | -14.5 | 18.8 |
| gradient_boosting | 0.738 | 0.45 | -15.2 | 18.3 |
| hist_gradient_boosting | 0.716 | 0.412 | -14.6 | 18.4 |
| logistic_regression | 0.726 |  |  |  |

Challengers include wage and employment-size controls; the live score uses task structure only.

- LASSO kept: ['interpersonal', 'routine_structured', 'job_zone', 'log_median', 'log_emp0']; elastic net kept: ['interpersonal', 'routine_structured', 'job_zone', 'log_median', 'log_emp0'].
- Permutation importance (random forest): [{'feature': 'interpersonal', 'importance': 0.3826}, {'feature': 'log_emp0', 'importance': 0.2632}, {'feature': 'log_median', 'importance': 0.1987}, {'feature': 'ai', 'importance': 0.1173}, {'feature': 'robo', 'importance': 0.1163}, {'feature': 'routine_structured', 'importance': 0.0901}, {'feature': 'creative', 'importance': 0.0549}, {'feature': 'job_zone', 'importance': 0.0112}].
- Permutation importance (gradient boosting): [{'feature': 'log_emp0', 'importance': 0.3871}, {'feature': 'log_median', 'importance': 0.2121}, {'feature': 'interpersonal', 'importance': 0.2105}, {'feature': 'robo', 'importance': 0.1027}, {'feature': 'ai', 'importance': 0.1025}, {'feature': 'routine_structured', 'importance': 0.0652}, {'feature': 'creative', 'importance': 0.0515}, {'feature': 'job_zone', 'importance': 0.0026}].

## Distributional and calibration checks

- Quantile regression of job change on exposure (slope per SD): {'q10': {'slope_per_sd': -8.11, 'p_value': 0.0}, 'q25': {'slope_per_sd': -7.01, 'p_value': 0.0}, 'q50': {'slope_per_sd': -7.43, 'p_value': 0.0}, 'q75': {'slope_per_sd': -5.16, 'p_value': 1e-05}, 'q90': {'slope_per_sd': -6.98, 'p_value': 8e-05}}.
- Isotonic P(decline) by exposure percentile: [{'score_pctile': 10, 'score': 31.6, 'p_decline': 0.149}, {'score_pctile': 30, 'score': 39.2, 'p_decline': 0.35}, {'score_pctile': 50, 'score': 43.5, 'p_decline': 0.405}, {'score_pctile': 70, 'score': 48.0, 'p_decline': 0.538}, {'score_pctile': 90, 'score': 53.5, 'p_decline': 0.634}].
- Variance inflation factors: {'ai': 1.79, 'robo': 2.67, 'interpersonal': 1.2, 'routine_structured': 2.28, 'job_zone': 3.81, 'creative': 1.63, 'log_median': 2.44, 'log_emp0': 1.11}.

## Structure

- PCA variance explained: [0.503, 0.16, 0.134, 0.109, 0.05, 0.044]; PC1 loadings {'ai': 0.414, 'robo': -0.459, 'interpersonal': 0.213, 'routine_structured': -0.418, 'job_zone': 0.482, 'creative': 0.406}.
- K-means silhouette by k: {'2': 0.309, '3': 0.241, '4': 0.24, '5': 0.236, '6': 0.231, '7': 0.22, '8': 0.216}; best k = 2.
- Clusters: [{'cluster': 0, 'n': 378, 'mean_emp_change_pct': 0.4, 'share_declined': 0.508, 'profile': {'ai': 0.152, 'robo': 0.317, 'interpersonal': 0.497, 'routine_structured': 0.568, 'job_zone': 2.204, 'creative': 0.493}}, {'cluster': 1, 'n': 324, 'mean_emp_change_pct': 10.2, 'share_declined': 0.34, 'profile': {'ai': 0.429, 'robo': 0.222, 'interpersonal': 0.595, 'routine_structured': 0.471, 'job_zone': 4.041, 'creative': 0.697}}].
- Kruskal-Wallis across clusters: {'H': 30.73, 'p_value': 3e-08}.

## Census Bureau survey data (CPS)

```json
{
 "source": "Current Population Survey 2025 annual averages (US Census Bureau for BLS), tables 11 and 11b",
 "n_matched_occupations": 496,
 "workers_covered_k": 136087.0,
 "share_of_all_employed": 0.832,
 "workers_in_level_1_3_k": 34868.0,
 "groups": {
  "women": {
   "share_of_level_1_3_jobs": 0.366,
   "share_of_all_jobs": 0.493,
   "mean_level_for_group": 5.9,
   "mean_level_everyone": 5.57
  },
  "black": {
   "share_of_level_1_3_jobs": 0.123,
   "share_of_all_jobs": 0.126,
   "mean_level_for_group": 5.66,
   "mean_level_everyone": 5.57
  },
  "asian": {
   "share_of_level_1_3_jobs": 0.055,
   "share_of_all_jobs": 0.077,
   "mean_level_for_group": 5.84,
   "mean_level_everyone": 5.57
  },
  "hispanic": {
   "share_of_level_1_3_jobs": 0.274,
   "share_of_all_jobs": 0.196,
   "mean_level_for_group": 5.11,
   "mean_level_everyone": 5.57
  },
  "age_55_plus": {
   "share_of_level_1_3_jobs": 0.217,
   "share_of_all_jobs": 0.232,
   "mean_level_for_group": 5.67,
   "mean_level_everyone": 5.56
  },
  "age_16_24": {
   "share_of_level_1_3_jobs": 0.132,
   "share_of_all_jobs": 0.125,
   "mean_level_for_group": 5.56,
   "mean_level_everyone": 5.56
  }
 },
 "spearman_level_vs_demographics": {
  "median_age": {
   "spearman_with_level": 0.05,
   "p_value": 0.376458,
   "n": 316
  },
  "pct_women": {
   "spearman_with_level": 0.162,
   "p_value": 0.00388,
   "n": 316
  },
  "pct_black": {
   "spearman_with_level": 0.064,
   "p_value": 0.257997,
   "n": 316
  },
  "pct_asian": {
   "spearman_with_level": 0.026,
   "p_value": 0.640744,
   "n": 316
  },
  "pct_hispanic": {
   "spearman_with_level": -0.13,
   "p_value": 0.020725,
   "n": 316
  },
  "share_55p": {
   "spearman_with_level": 0.034,
   "p_value": 0.445746,
   "n": 495
  },
  "share_u25": {
   "spearman_with_level": -0.035,
   "p_value": 0.437923,
   "n": 495
  }
 },
 "wls_level_on_demographics": {
  "n": 316,
  "r2": 0.146,
  "std_coef": {
   "median_age": {
    "coef": -0.072,
    "p": 0.58742
   },
   "pct_women": {
    "coef": 0.366,
    "p": 0.01751
   },
   "pct_black": {
    "coef": 0.227,
    "p": 0.17286
   },
   "pct_hispanic": {
    "coef": -0.834,
    "p": 0.0
   },
   "pct_asian": {
    "coef": 0.015,
    "p": 0.92471
   }
  }
 }
}
```

## Corporate filings (SEC EDGAR)

```json
{
 "source": "SEC EDGAR full-text search, forms 10-K,10-Q,8-K, run 2026-11-29",
 "queries": {
  "A1": "\"artificial intelligence\" \"reduction in force\"",
  "A2": "\"artificial intelligence\" \"workforce reduction\"",
  "A3": "\"artificial intelligence\" \"headcount reduction\"",
  "B": "\"artificial intelligence\""
 },
 "note": "A = sum of the three AI + workforce-cut phrase pairs (file-level hits; a filing can count more than once).",
 "by_year": {
  "2019": {
   "ai_and_cuts": 63,
   "ai_any": 1838,
   "share_pct": 3.43
  },
  "2020": {
   "ai_and_cuts": 117,
   "ai_any": 2117,
   "share_pct": 5.53
  },
  "2021": {
   "ai_and_cuts": 159,
   "ai_any": 3268,
   "share_pct": 4.87
  },
  "2022": {
   "ai_and_cuts": 181,
   "ai_any": 3525,
   "share_pct": 5.13
  },
  "2023": {
   "ai_and_cuts": 577,
   "ai_any": 4724,
   "share_pct": 12.21
  },
  "2024": {
   "ai_and_cuts": 952,
   "ai_any": 8456,
   "share_pct": 11.26
  },
  "2025": {
   "ai_and_cuts": 834,
   "ai_any": 8999,
   "share_pct": 9.27
  }
 },
 "mean_per_quarter_pre_2023": 32.5,
 "mean_per_quarter_2023_on": 214.8,
 "fold_change_2023_on": 6.61,
 "quasi_poisson_trend": {
  "growth_per_year_pct": 64.9,
  "p_value": 0.0
 },
 "rate_vs_all_ai_filings": {
  "rate_ratio_per_year": 1.164,
  "p_value": 3e-05
 },
 "top_sics_reduction_in_force_2024_2025": [
  [
   "7372",
   76
  ],
  [
   "2834",
   57
  ],
  [
   "7370",
   41
  ],
  [
   "7374",
   28
  ],
  [
   "2836",
   28
  ],
  [
   "7389",
   15
  ],
  [
   "3826",
   11
  ],
  [
   "3674",
   10
  ]
 ]
}
```
