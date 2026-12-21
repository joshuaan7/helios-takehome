"""The age model: trained once into a frozen file, then applied with plain arithmetic.

  train(version)   read the research cohort (research key only), validate honestly, write
                   models/<version>.json; refuses to overwrite a version that exists
  load(version)    the frozen model, its fingerprint checked; .predict(sig) and .interval(age)

Input: every analyte's SIG, arcsinh-transformed and standardized. Not pgML: about 41% of pgML
cells are blank, and the blanks are information (a draw's blank rate correlates -0.58 with
age), so filling them with any number invents data, while SIG is present in every passing well.
The validation section of each file holds the evidence (see _blank_evidence).

Honest error: nested cross-validation, split by participant so one person's draws are never on
both sides (TRIPOD and Steyerberg prefer resampling to a single split at this size). The 80%
interval is split conformal: the 10th to 90th percentile of errors on people the model never saw.

Nothing here can reach identity data: the cohort is de-identified and read with the research key,
and scoring runs as the model database user.
"""
import hashlib
import io
import json
import logging
import math
import subprocess

import numpy as np
import pandas as pd
from sklearn.linear_model import ElasticNet
from sklearn.model_selection import GroupKFold, KFold
from sklearn.preprocessing import StandardScaler

from helios import config

log = logging.getLogger(__name__)

MODELS = config.ROOT / "models"
COHORT_KEY = "cohort_results.csv"
ALPHAS = [0.25, 0.5, 1.0, 2.0]   # regularization strengths tried; the inner loop picks one
L1_RATIO = 0.5
FOLDS = 5
COVERAGE = 0.80
AGE_BANDS = [(25, 40), (40, 55), (55, 70), (70, 81)]

# Each version's recipe. The recipe is code; the trained result is the frozen file.
VERSIONS = {
    "age-v1": {"correct_age_bias": False},
    # v2 changes one thing: it undoes the pull toward middle age that every model of this kind
    # has (regression to the mean), so the age gap means the same at 30 and at 75.
    "age-v2": {"correct_age_bias": True},
}


# ---------- the cohort ----------

def read_cohort(s3):
    """The research cohort and exactly which object version it came from."""
    bucket = config.BUCKETS["research"]
    head = s3.head_object(Bucket=bucket, Key=COHORT_KEY)
    body = s3.get_object(Bucket=bucket, Key=COHORT_KEY, VersionId=head["VersionId"])["Body"].read()
    sha = hashlib.sha256(body).hexdigest()
    source = {"bucket": bucket, "key": COHORT_KEY, "version_id": head["VersionId"], "sha256": sha,
              "cohort_version": f"cohort-{sha[:12]}"}
    return pd.read_csv(io.BytesIO(body)), source


def features(sig):
    """The model's view of a well: arcsinh of each SIG (log-like, but defined for negative signals)."""
    return np.arcsinh(np.asarray(sig, dtype=float))


# ---------- fitting ----------

def _fit(X, y, alpha):
    scaler = StandardScaler().fit(X)
    net = ElasticNet(alpha=alpha, l1_ratio=L1_RATIO, max_iter=10_000).fit(scaler.transform(X), y)
    return scaler, net


def _predict(fitted, X):
    scaler, net = fitted
    return net.predict(scaler.transform(X))


def _out_of_fold(X, y, groups, alpha, splitter=None):
    """Each draw predicted by a model that never saw its participant."""
    pred = np.empty(len(y))
    for tr, te in (splitter or GroupKFold(FOLDS)).split(X, y, groups):
        pred[te] = _predict(_fit(X[tr], y[tr], alpha), X[te])
    return pred


def _bias(oof, y):
    """How held-out predictions lag true age: predicted = intercept + slope * true. Learned from
    held-out predictions only, since in-sample ones understate the lag (de Lange and Cole 2020)."""
    slope, intercept = np.polyfit(y, oof, 1)
    return {"intercept": float(intercept), "slope": float(slope)}


def _unbias(pred, bias):
    return pred if bias is None else (pred - bias["intercept"]) / bias["slope"]


def _develop(X, y, groups, recipe):
    """Everything that is learned from data, in order: alpha, the bias correction, the interval.
    Returns the fitted model, alpha, bias (or None), interval bounds and held-out predictions."""
    alpha, maes = _choose_alpha(X, y, groups)
    oof = _out_of_fold(X, y, groups, alpha)
    bias = _bias(oof, y) if recipe["correct_age_bias"] else None
    oof = _unbias(oof, bias)
    return _fit(X, y, alpha), alpha, bias, _conformal(oof - y), oof, maes


def _choose_alpha(X, y, groups):
    maes = {a: float(np.mean(np.abs(_out_of_fold(X, y, groups, a) - y))) for a in ALPHAS}
    return min(maes, key=maes.get), maes


def _conformal(errors):
    """Split-conformal bounds on error = predicted - true: each tail holds 10%, with the
    finite-sample correction (Lei et al. 2018)."""
    n, tail = len(errors), (1 - COVERAGE) / 2
    lo = np.quantile(errors, max(0.0, math.floor((n + 1) * tail) / n), method="lower")
    hi = np.quantile(errors, min(1.0, math.ceil((n + 1) * (1 - tail)) / n), method="higher")
    return float(lo), float(hi)


def _inside(y, pred, bounds):
    lo, hi = bounds
    # true age lies in [pred - hi, pred - lo] exactly when lo <= pred - y <= hi
    return (pred - y >= lo) & (pred - y <= hi)


# ---------- validation ----------

def nested_cv(X, y, groups, recipe):
    """The honest error: an outer loop scores participants the whole procedure never saw; inside
    each outer fold, the inner loop alone picks alpha, the bias correction and the interval."""
    folds, pred, covered = [], np.empty(len(y)), np.empty(len(y), dtype=bool)
    for k, (tr, te) in enumerate(GroupKFold(FOLDS).split(X, y, groups)):
        fitted, alpha, bias, bounds, _, _ = _develop(X[tr], y[tr], groups[tr], recipe)
        pred[te] = _unbias(_predict(fitted, X[te]), bias)
        covered[te] = _inside(y[te], pred[te], bounds)
        folds.append({"fold": k + 1, "participants": int(len(set(groups[te]))), "draws": int(len(te)),
                      "alpha": alpha, "mae_years": round(float(np.mean(np.abs(pred[te] - y[te]))), 3),
                      "interval_coverage": round(float(covered[te].mean()), 3)})
    maes = [f["mae_years"] for f in folds]
    gap = pred - y
    return {
        "method": f"nested cross-validation, {FOLDS} outer x {FOLDS} inner folds, split by participant",
        "mae_years": round(float(np.mean(np.abs(gap))), 3),
        "mae_spread_across_folds": [min(maes), max(maes)],
        "interval_coverage": round(float(covered.mean()), 3),
        "correlation_of_gap_with_age": round(float(np.corrcoef(gap, y)[0, 1]), 3),
        "folds": folds,
        "by_age_band": [{"ages": f"{lo}-{hi - 1}", "draws": int(m.sum()),
                         "mean_gap_years": round(float(gap[m].mean()), 2),
                         "mae_years": round(float(np.abs(gap[m]).mean()), 2),
                         "interval_coverage": round(float(covered[m].mean()), 3)}
                        for lo, hi in AGE_BANDS for m in [(y >= lo) & (y < hi)]],
    }


def leaky_contrast(X, y, groups, alphas=(0.05, 1.0)):
    """Why the split is by participant: splitting rows lets the same person's other draws into
    training, which flatters the error and rewards the wrong amount of regularization."""
    rows = KFold(FOLDS, shuffle=True, random_state=0)
    return [{"alpha": a,
             "mae_split_by_participant": round(float(np.mean(np.abs(_out_of_fold(X, y, groups, a) - y))), 3),
             "mae_split_by_row_leaky": round(float(np.mean(np.abs(_out_of_fold(X, y, groups, a, rows) - y))), 3)}
            for a in alphas]


def _blank_evidence(cohort, sig_cols, pg_cols, llod, X, y, groups, alpha):
    """The same model and split with four ways of treating a blank pgML."""
    pg = cohort[pg_cols].to_numpy(float)
    blank = np.isnan(pg)
    rate = blank.mean(axis=1)
    complete = ~blank.any(axis=0)

    def mae(features_):
        return round(float(np.mean(np.abs(_out_of_fold(features_, y, groups, alpha) - y))), 3)

    return {
        "blank_share_of_pgml_cells": round(float(blank.mean()), 3),
        "correlation_of_a_draws_blank_rate_with_age": round(float(np.corrcoef(rate, y)[0, 1]), 3),
        "analytes_never_blank": int(complete.sum()),
        "mae_years_by_treatment": {
            "SIG for every analyte (chosen: present in every passing well, no invented values)": mae(X),
            "pgML, blank filled with half the lower limit": mae(np.log10(np.where(blank, llod / 2, pg))),
            "pgML, blank filled with 1 pg/mL (as if near zero)": mae(np.log10(np.where(blank, 1.0, pg))),
            "pgML, only analytes that are never blank": mae(np.log10(pg[:, complete])),
        },
    }


# ---------- training ----------

def _code_version():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=config.ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def train(version, s3, panel_llod):
    """Train one model version and freeze it. panel_llod: {analyte_name: pgml_llod}, for the
    blank-handling evidence only."""
    if version not in VERSIONS:
        raise SystemExit(f"no recipe for {version}: add it to model.VERSIONS")
    recipe = VERSIONS[version]
    path = MODELS / f"{version}.json"
    if path.exists():
        raise SystemExit(f"{path.name} exists. A model version is frozen once trained: name a new version.")
    cohort, source = read_cohort(s3)
    lots = set(cohort["reagent_lot"])
    sig_cols = [c for c in cohort.columns if c.endswith(" [SIG]")]
    pg_cols = [c[:-len(" [SIG]")] + " [pgML]" for c in sig_cols]
    analytes = [c[:-len(" [SIG]")] for c in sig_cols]
    X = features(cohort[sig_cols].to_numpy(float))
    y = cohort["age_at_draw"].to_numpy(float)
    groups = cohort["participant_id"].to_numpy()

    log.info("training %s on %d draws from %d participants", version, len(y), len(set(groups)))
    honest = nested_cv(X, y, groups, recipe)
    (scaler, net), alpha, bias, bounds, oof, alpha_maes = _develop(X, y, groups, recipe)

    artifact = {
        "model_version": version,
        "kind": "elastic net on arcsinh(SIG), standardized",
        "recipe": recipe,
        "cohort": {**source, "draws": int(len(y)), "participants": int(len(set(groups))),
                   "reagent_lots": sorted(lots)},
        "code_version": _code_version(),
        "analytes": analytes,
        "center": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(),
        "weights": net.coef_.tolist(),
        "intercept": float(net.intercept_),
        "alpha": alpha,
        "l1_ratio": L1_RATIO,
        # biological age = (raw prediction - intercept) / slope; null when not corrected
        "age_bias_correction": bias,
        # predicted minus true age, 10th and 90th percentile, on participants the model never saw
        "interval_error_bounds_years": list(bounds),
        # each cohort draw's age gap from a model that never saw that participant: the frozen
        # reference every percentile is ranked against
        "cohort_gaps_years": [round(float(g), 4) for g in oof - y],
        "validation": {
            "held_out": honest,
            "alpha_search_mae_years": {str(a): round(m, 3) for a, m in alpha_maes.items()},
            "leaky_split_contrast": leaky_contrast(X, y, groups),
            "blank_handling": _blank_evidence(cohort, sig_cols, pg_cols,
                                              np.array([panel_llod[a] for a in analytes]), X, y, groups, alpha),
            "analytes_used": int(np.count_nonzero(net.coef_)),
        },
    }
    MODELS.mkdir(exist_ok=True)
    path.write_text(json.dumps(artifact, indent=1) + "\n", encoding="utf-8", newline="\n")
    log.info("%s: held-out MAE %.2f y (folds %s), 80%% interval coverage %.0f%%, %d analytes used",
             version, honest["mae_years"], honest["mae_spread_across_folds"],
             100 * honest["interval_coverage"], artifact["validation"]["analytes_used"])
    return artifact


# ---------- serving ----------

class Model:
    """A frozen model version. Prediction is arithmetic on stored numbers, so a library upgrade
    can never change an old version's results."""

    def __init__(self, artifact, sha256):
        self.version = artifact["model_version"]
        self.sha256 = sha256
        self.cohort = artifact["cohort"]
        self.code_version = artifact["code_version"]
        self.analytes = artifact["analytes"]
        self.inputs = [a for a, w in zip(self.analytes, artifact["weights"]) if w != 0]   # the analytes it weighs
        self._center = np.array(artifact["center"])
        self._scale = np.array(artifact["scale"])
        self._weights = np.array(artifact["weights"])
        self._intercept = artifact["intercept"]
        self._bias = artifact.get("age_bias_correction")
        self._bounds = artifact["interval_error_bounds_years"]
        self._gaps = np.sort(np.array(artifact["cohort_gaps_years"]))
        self.held_out = artifact["validation"]["held_out"]

    def predict(self, sig):
        """sig: one row per well, one column per analyte in self.analytes order."""
        z = (features(sig) - self._center) / self._scale
        return _unbias(z @ self._weights + self._intercept, self._bias)

    def interval(self, predicted):
        """80% interval: in held-out validation, 80% of true ages fell in this range."""
        lo, hi = self._bounds
        return predicted - hi, predicted - lo

    def percentile(self, gap):
        """Share of the frozen cohort reference with a smaller gap (ties count half), 0-100."""
        below = np.searchsorted(self._gaps, gap, side="left")
        at_or_below = np.searchsorted(self._gaps, gap, side="right")
        return 100.0 * (below + at_or_below) / 2 / len(self._gaps)


def load(version):
    path = MODELS / f"{version}.json"
    raw = path.read_bytes()
    return Model(json.loads(raw), hashlib.sha256(raw).hexdigest())
