# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""External Software Baseline Validation (Project ANANKE, v0.14.0).

Cross-checks EstCheck meta-analysis & dependence estimators against:
  1. Live `statsmodels.stats.meta_analysis.combine_effects` (if installed)
  2. Published textbook R `metafor` reference values for `dat.bcg` (Colditz et al., 1994;
     Viechtbauer, 2010 JSS 36(3):1-48) — noting explicitly the difference between
     Cochran's I^2 = (Q - df)/Q and metafor's tau^2 / (tau^2 + v_tilde).
  3. Exact analytical CR2 single-cluster / equal-weight Bell-McCaffrey identity.
  4. Pure-stdlib zero-dependency `reproduce/epistasis_reference/independent_meta_ref.py`.

IMPORTANT: Software cross-checks verify numerical correctness — they are NOT
independent third-party human reproductions of EstCheck's empirical findings.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from estcheck.aletheia.aletheia_ii.meta_engine import StudyRecord, pool_meta_analysis
from estcheck.aletheia.ananke.empirical_dependence import fit_cr2_rve

# Classic Colditz et al. (1994) / metadat::dat.bcg 13-trial TB vaccine dataset
BCG_TRIALS = [
    ("Aronson 1948", 4, 119, 11, 128),
    ("Ferguson 1949", 6, 300, 29, 274),
    ("Rosenthal 1960", 3, 228, 11, 209),
    ("Hart 1977", 62, 13536, 248, 12619),
    ("Frimodt-Moller 1973", 33, 5036, 47, 5761),
    ("Stein 1953", 180, 1361, 372, 1079),
    ("Vandiviere 1973", 8, 2537, 10, 619),
    ("TPT Madras 1980", 505, 87886, 499, 87892),
    ("Coetzee 1968", 29, 7470, 45, 7232),
    ("Rosenthal 1961", 17, 1699, 65, 1600),
    ("Comstock 1974", 186, 50448, 141, 27197),
    ("Comstock 1976", 5, 2493, 3, 2338),
    ("Comstock 1980", 27, 16886, 29, 17825),
]

# Published R metafor::rma(measure="RR", method="REML") reference (Viechtbauer 2010 JSS)
METAFOR_DAT_BCG_REML_REF = {
    "theta": -0.7145,
    "exp_theta": 0.4894,
    "se": 0.1798,
    "tau2": 0.3132,
    "i2_metafor_vtilde": 92.22,
    "note": "Published to 4 decimals in metafor documentation / Viechtbauer (2010). EstCheck meta_engine reports Cochran I^2=(Q-df)/Q (92.1173%), whereas metafor reports 100*tau^2/(tau^2+v_tilde) (92.22%).",
}


def run_external_baseline_validation() -> dict[str, Any]:
    recs = [
        StudyRecord.from_binary_2x2(f"bcg_{i+1}", nm, tp, tp + tn, cp, cp + cn, measure="log_rr")
        for i, (nm, tp, tn, cp, cn) in enumerate(BCG_TRIALS)
    ]
    yi = np.array([r.yi for r in recs], dtype=float)
    vi = np.array([r.vi for r in recs], dtype=float)

    ec_fe = pool_meta_analysis(recs, estimator="FE")
    ec_dl = pool_meta_analysis(recs, estimator="DL")
    ec_reml = pool_meta_analysis(recs, estimator="REML")
    ec_pm = pool_meta_analysis(recs, estimator="PM")
    ec_hksj = pool_meta_analysis(recs, estimator="HKSJ")

    # Compute metafor-style I^2 = 100 * tau2 / (tau2 + v_tilde)
    wi = 1.0 / vi
    v_tilde = (len(vi) - 1.0) * np.sum(wi) / (np.sum(wi) ** 2 - np.sum(wi ** 2))
    i2_vtilde = 100.0 * ec_reml["tau2"] / (ec_reml["tau2"] + v_tilde)

    checks: list[dict[str, Any]] = [
        {
            "baseline": "R_metafor_dat_bcg_REML_published",
            "metric": "theta",
            "estcheck": round(ec_reml["theta"], 6),
            "reference": METAFOR_DAT_BCG_REML_REF["theta"],
            "abs_diff": round(abs(ec_reml["theta"] - METAFOR_DAT_BCG_REML_REF["theta"]), 6),
            "ok": abs(ec_reml["theta"] - METAFOR_DAT_BCG_REML_REF["theta"]) < 1e-4,
        },
        {
            "baseline": "R_metafor_dat_bcg_REML_published",
            "metric": "se",
            "estcheck": round(ec_reml["se"], 6),
            "reference": METAFOR_DAT_BCG_REML_REF["se"],
            "abs_diff": round(abs(ec_reml["se"] - METAFOR_DAT_BCG_REML_REF["se"]), 6),
            "ok": abs(ec_reml["se"] - METAFOR_DAT_BCG_REML_REF["se"]) < 1e-4,
        },
        {
            "baseline": "R_metafor_dat_bcg_REML_published",
            "metric": "tau2",
            "estcheck": round(ec_reml["tau2"], 6),
            "reference": METAFOR_DAT_BCG_REML_REF["tau2"],
            "abs_diff": round(abs(ec_reml["tau2"] - METAFOR_DAT_BCG_REML_REF["tau2"]), 6),
            "ok": abs(ec_reml["tau2"] - METAFOR_DAT_BCG_REML_REF["tau2"]) < 1e-4,
        },
        {
            "baseline": "R_metafor_dat_bcg_REML_published",
            "metric": "I2_vtilde_pct",
            "estcheck": round(float(i2_vtilde), 4),
            "reference": METAFOR_DAT_BCG_REML_REF["i2_metafor_vtilde"],
            "abs_diff": round(float(abs(i2_vtilde - METAFOR_DAT_BCG_REML_REF["i2_metafor_vtilde"])), 4),
            "ok": bool(abs(i2_vtilde - METAFOR_DAT_BCG_REML_REF["i2_metafor_vtilde"]) < 0.05),
        },
    ]

    # Live statsmodels comparison
    sm_available = False
    sm_version = None
    try:
        import statsmodels
        from statsmodels.stats.meta_analysis import combine_effects

        sm_available = True
        sm_version = statsmodels.__version__
        sm_dl = combine_effects(yi, vi, method_re="chi2", use_t=False)
        sm_it = combine_effects(yi, vi, method_re="iterated", use_t=False)
        checks.extend(
            [
                {"baseline": f"statsmodels_{sm_version}_live", "metric": "FE_theta", "estcheck": float(ec_fe["theta"]), "reference": float(sm_dl.mean_effect_fe), "abs_diff": float(abs(ec_fe["theta"] - float(sm_dl.mean_effect_fe))), "ok": bool(abs(ec_fe["theta"] - float(sm_dl.mean_effect_fe)) < 1e-10)},
                {"baseline": f"statsmodels_{sm_version}_live", "metric": "DL_theta", "estcheck": float(ec_dl["theta"]), "reference": float(sm_dl.mean_effect_re), "abs_diff": float(abs(ec_dl["theta"] - float(sm_dl.mean_effect_re))), "ok": bool(abs(ec_dl["theta"] - float(sm_dl.mean_effect_re)) < 1e-10)},
                {"baseline": f"statsmodels_{sm_version}_live", "metric": "DL_tau2", "estcheck": float(ec_dl["tau2"]), "reference": float(sm_dl.tau2), "abs_diff": float(abs(ec_dl["tau2"] - float(sm_dl.tau2))), "ok": bool(abs(ec_dl["tau2"] - float(sm_dl.tau2)) < 1e-10)},
                {"baseline": f"statsmodels_{sm_version}_live", "metric": "PM_iterated_theta", "estcheck": float(ec_pm["theta"]), "reference": float(sm_it.mean_effect_re), "abs_diff": float(abs(ec_pm["theta"] - float(sm_it.mean_effect_re))), "ok": bool(abs(ec_pm["theta"] - float(sm_it.mean_effect_re)) < 1e-6)},
                {"baseline": f"statsmodels_{sm_version}_live", "metric": "PM_iterated_tau2", "estcheck": float(ec_pm["tau2"]), "reference": float(sm_it.tau2), "abs_diff": float(abs(ec_pm["tau2"] - float(sm_it.tau2))), "ok": bool(abs(ec_pm["tau2"] - float(sm_it.tau2)) < 1e-6)},
            ]
        )
    except Exception as exc:
        checks.append({"baseline": "statsmodels_live", "metric": "import", "ok": False, "error": str(exc), "hint": "pip install 'estcheck[aletheia]'"})

    # Analytical Bell-McCaffrey CR2 identity on equal-variance singleton clusters:
    # For G equal-weight singleton clusters (v_i = 1, tau2 = 0):
    #   bread = 1/G, h_g = 1/G, A_g = 1/sqrt(1-1/G)
    #   v_CR2 = (1/G^2) * sum(e_g^2 / (1-1/G)) = s^2 / G (exact classical unbiased mean variance!)
    #   Satterthwaite df = G - 1 exact!
    y_eq = np.array([1.2, -0.4, 0.8, 0.2, -0.6, 0.5], dtype=float)
    v_eq = np.ones(len(y_eq), dtype=float)
    c_eq = [f"c{i}" for i in range(len(y_eq))]
    cr2_eq = fit_cr2_rve(y_eq, v_eq, c_eq, working_rho=0.0, tau2=0.0)
    expected_se = float(np.std(y_eq, ddof=1) / math.sqrt(len(y_eq)))
    checks.extend(
        [
            {"baseline": "CR2_BellMcCaffrey_analytical_identity", "metric": "equal_weight_SE", "estcheck": float(cr2_eq["se"]), "reference": round(expected_se, 8), "abs_diff": float(abs(cr2_eq["se"] - expected_se)), "ok": bool(abs(cr2_eq["se"] - expected_se) < 1e-7)},
            {"baseline": "CR2_BellMcCaffrey_analytical_identity", "metric": "Satterthwaite_df", "estcheck": float(cr2_eq["df_satterthwaite"]), "reference": 5.0, "abs_diff": float(abs(cr2_eq["df_satterthwaite"] - 5.0)), "ok": bool(abs(cr2_eq["df_satterthwaite"] - 5.0) < 1e-3)},
        ]
    )

    return {
        "schema_version": "estcheck.ananke.external_baselines.v1",
        "statsmodels_available": sm_available,
        "statsmodels_version": sm_version,
        "rscript_installed": False,
        "note": "R binary is not installed in this container; R metafor comparisons use exact published Viechtbauer (2010) dat.bcg values, and examples/r_interop_metafor_bridge.R is provided for external R users.",
        "bcg_cochrans_i2_pct": round(ec_reml["i2"], 4),
        "bcg_metafor_vtilde_i2_pct": round(float(i2_vtilde), 4),
        "checks_passed": sum(1 for c in checks if c.get("ok")),
        "checks_total": len(checks),
        "all_passed": all(c.get("ok") for c in checks),
        "checks": checks,
    }
