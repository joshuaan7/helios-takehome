"""PROTOTYPE, throwaway. Question: which one change should age-v2 make?

Scores each candidate with the same nested, participant-grouped validation as age-v1, then
applies it to the real D1/D2 patients to see what a clinic would see. Run from the repo root
after the pipeline has loaded D1 and D2:  python prototypes/PROTOTYPE_age_v2_candidates.py
"""
import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold

from helios import config, db, model as M

d = pd.read_csv(config.DATA / "research" / "cohort_results.csv")
sig_cols = [c for c in d.columns if c.endswith(" [SIG]")]
names = [c[:-6] for c in sig_cols]
y = d.age_at_draw.to_numpy(float)
g = d.participant_id.to_numpy()
raw = d[sig_cols].to_numpy(float)
with db.connect("model") as conn:
    sigmax = dict(conn.execute("SELECT analyte_name, sig_max_4pl FROM assay.analyte").fetchall())
cap = 0.95 * np.array([sigmax[n] for n in names])
BANDS = M.AGE_BANDS


def band(age):
    return np.searchsorted([hi for _, hi in BANDS], age, side="right").clip(0, len(BANDS) - 1)


def fit(Xr, yr, gr, kind):
    """Returns predict(X, true_age) -> (pred, lo_err, hi_err) arrays."""
    X = M.features(np.minimum(Xr, cap) if kind == "clip" else Xr)
    alpha, _ = M._choose_alpha(X, yr, gr)
    oof = M._out_of_fold(X, yr, gr, alpha)
    a, b = 0.0, 1.0
    if kind == "debias":
        b, a = np.polyfit(yr, oof, 1)          # oof ~ a + b * age: the pull toward the middle
        oof = (oof - a) / b
    err = oof - yr
    if kind == "mondrian":
        bounds = {k: M._conformal(err[band(yr) == k]) for k in range(len(BANDS))}
    else:
        bounds = {k: M._conformal(err) for k in range(len(BANDS))}
    f = M._fit(X, yr, alpha)

    def predict(Xn, age):
        Xn = M.features(np.minimum(Xn, cap) if kind == "clip" else Xn)
        p = (M._predict(f, Xn) - a) / b
        lo = np.array([bounds[k][0] for k in band(age)])
        hi = np.array([bounds[k][1] for k in band(age)])
        return p, lo, hi
    return predict


def nested(kind):
    pred, cov = np.empty(len(y)), np.empty(len(y), bool)
    width = np.empty(len(y))
    for tr, te in GroupKFold(5).split(raw, y, g):
        p, lo, hi = fit(raw[tr], y[tr], g[tr], kind)(raw[te], y[te])
        pred[te], cov[te], width[te] = p, (p - y[te] >= lo) & (p - y[te] <= hi), hi - lo
    gap = pred - y
    row = {"candidate": kind, "MAE": np.abs(gap).mean(), "coverage": cov.mean(),
           "width": width.mean(), "corr(gap, age)": np.corrcoef(gap, y)[0, 1]}
    for k, (lo, hi) in enumerate(BANDS):
        m = band(y) == k
        row[f"{lo}-{hi - 1} gap/cov"] = f"{gap[m].mean():+.1f} / {cov[m].mean():.0%}"
    return row


print(pd.DataFrame([nested(k) for k in ["v1", "debias", "mondrian", "clip"]]).round(3).to_string(index=False))

# What a clinic would see: the real patients, each candidate trained on the whole cohort.
with db.connect("model") as conn:
    wells = pd.DataFrame(conn.execute("""
        SELECT s.sample_key, s.delivery_id, s.plate_id, s.kind, s.reference_material_id, d.patient_ref,
               d.age_at_draw::float AS age
        FROM assay.sample s LEFT JOIN assay.draw d USING (draw_key) WHERE s.passed_qc AND s.kind <> 'empty'
    """).fetchall(), columns=["sample_key", "delivery", "plate", "kind", "material", "patient", "age"])
    sig = pd.DataFrame(conn.execute("""
        SELECT m.sample_key, a.analyte_name, m.value FROM assay.measurement m JOIN assay.analyte a USING (analyte_key)
        WHERE m.unit = 'SIG'""").fetchall(), columns=["sample_key", "analyte", "value"]).pivot(
        index="sample_key", columns="analyte", values="value")[names]
X = sig.loc[wells.sample_key].to_numpy(float)

print("\nOn the D1/D2 patients (repeat patients' verdicts):")
v1_pred = None
for kind in ["v1", "debias", "mondrian", "clip"]:
    p, lo, hi = fit(raw, y, g, kind)(X, wells.age.fillna(50).to_numpy())
    w = wells.assign(pred=p)
    v1_pred = p if v1_pred is None else v1_pred
    moved = np.abs(p - v1_pred)[(wells.kind == "patient").to_numpy()]
    ref = w[w.kind == "reference"]
    base = ref[ref.delivery == "D1"].groupby("material").pred.mean()
    off = (ref.pred - ref.material.map(base)).groupby(ref.plate).median()
    pat = w[w.kind == "patient"].assign(gap=lambda x: x.pred - x.age, off=lambda x: x.plate.map(off))
    pair = pat.pivot_table(index="patient", columns="delivery", values=["gap", "off"]).dropna()
    dg, do = pair["gap"]["D2"] - pair["gap"]["D1"], (pair["off"]["D2"] - pair["off"]["D1"]).abs()
    changed = sorted(pair.index[(do <= 1.5) & (dg.abs() >= 3)])
    print(f"  {kind:9s} plate offsets {off.round(1).to_dict()}  changes: {changed}  "
          f"moves patients vs v1: mean {moved.mean():.1f}, max {moved.max():.1f} y")
