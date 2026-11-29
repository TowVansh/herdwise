"""Herdwise prototype, step 3: the impact model.

Predicts the extra cost a crowd of Q contracts per leg pays AT THE NEXT FIRING (minute M), from the market 60 s
before (the moment the card and the router have to decide). Three LightGBM quantile models: P10, P50, P90.
Baseline (plain arithmetic, no AI): walk the book as it is 60 s before. The models learn the change from that
baseline to the firing (quotes pulled or added, refill), so the prediction is baseline + learned change.

Split by time, never by random rows: train on the earlier data, test on held-out later hours or days, with a gap.

Usage: py impact.py      reads proto/data/impact_rows.parquet + perp_mid.parquet, writes proto/out/impact_*.
"""
import json
import os

import lightgbm as lgb
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DATA, OUT = os.path.join(HERE, "data"), os.path.join(HERE, "out")
QS = [50, 200, 1000, 5000, 20000, 50000]
ALPHAS = {"p10": 0.1, "p50": 0.5, "p90": 0.9}
FEATURES = ["u_eth", "strangle", "sell", "logq", "q_top1", "q_top5", "q_top10", "q_depth1", "spread_now",
            "premium_pct", "hours_to_exp", "minute", "is_hour", "is_roll", "is_algotest", "rv_1m", "rv_15m", "baseline"]
US = 1_000_000


def realised(mids, M, secs):
    """Square root of summed squared log returns of the perp mid over the `secs` seconds that end 60 s before M."""
    t, m = mids
    lo, hi = np.searchsorted(t, M - (60 + secs) * US), np.searchsorted(t, M - 60 * US)
    x = m[lo:hi]
    return float(np.sqrt(np.sum(np.diff(np.log(x)) ** 2))) if len(x) > 2 else np.nan


def features(rows, perp, qs=QS):
    mids = {u: (g["t"].to_numpy(), g["mid"].to_numpy()) for u, g in
            perp.sort_values("t").assign(u=lambda d: d["sym"].str[:3]).groupby("u")}
    rv = {(M, u): (realised(mids[u], M, 60), realised(mids[u], M, 900))
          for M, u in rows[["M", "u"]].drop_duplicates().itertuples(index=False)}
    out = []
    for r in rows.itertuples(index=False):
        r = r._asdict()
        rv1, rv15 = rv[(r["M"], r["u"])]
        for side in ("sell", "buy"):
            book = "bid" if side == "sell" else "ask"
            for q in qs:
                now = r.get(f"now_{side}_{q}", np.nan)  # the app asks for any q; the walk is only stored for the grid
                out.append({"M": r["M"], "day": r["day"], "u": r["u"], "st": r["st"], "side": side, "q": q,
                            "u_eth": int(r["u"] == "ETH"), "strangle": int(r["st"] == "strangle"), "sell": int(side == "sell"),
                            "logq": np.log10(q),
                            **{f"q_top{k}": q / max(r[f"{book}_top{k}_now"], 1) for k in (1, 5, 10)},
                            "q_depth1": q / max(r["depth1_now"], 1), "spread_now": r["spread_now"],
                            "premium_pct": r["premium_now"] / r["spot"] * 100, "hours_to_exp": r["hours_to_exp"],
                            "minute": r["minute"], "is_hour": int(r["minute"] == 0),
                            "is_roll": int(r["minute"] == 0 and r["hour"] == 12),
                            "is_algotest": int(r["minute"] == 55 and r["hour"] == 12),
                            "rv_1m": rv1, "rv_15m": rv15,
                            "baseline": now, "target": r.get(f"fire_{side}_{q}", np.nan)})
    return pd.DataFrame(out)


def split(df):
    """Hold out whole later days when there are at least 3 days with 6+ hours each; otherwise the last 30% of the
    time, with a 60-minute gap so no minute is seen twice."""
    hours = df.groupby("day")["M"].nunique() / 60
    good = [d for d, h in hours.items() if h >= 6]
    if len(good) >= 3:
        test_days = [good[-1]]
        return df[df["day"] < test_days[0]], df[df["day"].isin(test_days)], f"held-out day {test_days[0]}"
    ms = np.sort(df["M"].unique())
    cut = ms[int(len(ms) * 0.7)]
    test = df[df["M"] >= cut + 3600 * US]
    hrs = test["M"].nunique() / 60
    return df[df["M"] < cut], test, f"held-out last {hrs:.0f} hours (from {pd.to_datetime(cut + 3600 * US, unit='us')} UTC)"


def train(tr):
    models = {}
    for name, a in ALPHAS.items():
        m = lgb.LGBMRegressor(objective="quantile", alpha=a, n_estimators=400, learning_rate=0.05, num_leaves=15,
                              min_child_samples=40, subsample=0.8, subsample_freq=1, colsample_bytree=0.8, verbose=-1)
        m.fit(tr[FEATURES], tr["target"] - tr["baseline"])  # learn how the book changes before the firing
        models[name] = m
    return models


def predict(models, X):
    p = {k: X["baseline"].to_numpy() + m.predict(X[FEATURES]) for k, m in models.items()}
    lo = np.minimum.reduce([p["p10"], p["p50"], p["p90"]])
    hi = np.maximum.reduce([p["p10"], p["p50"], p["p90"]])
    return lo, np.clip(p["p50"], lo, hi), hi  # quantile models can cross; keep the range ordered


def metrics(t):
    def block(x):
        return {"rows": len(x), "coverage_p10_p90": round(float(((x.target >= x.p10) & (x.target <= x.p90)).mean()), 3),
                "mae_model_p50": round(float((x.target - x.p50).abs().mean() * 100), 3),
                "mae_baseline_walk_now": round(float((x.target - x.baseline).abs().mean() * 100), 3)}
    return {"all": block(t), "top_of_hour": block(t[t.is_hour == 1]), "q_5000_plus": block(t[t.q >= 5000]),
            "eth_q_5000_plus": block(t[(t.q >= 5000) & (t.u_eth == 1)])}


def plot(t, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    x = t[(t.q >= 5000)].sort_values("p50")
    ax = axes[0]
    ax.fill_between(range(len(x)), x.p10 * 100, x.p90 * 100, color="#9ecae1", label="predicted P10-P90")
    ax.plot(range(len(x)), x.p50 * 100, color="#08519c", lw=1, label="predicted P50")
    ax.scatter(range(len(x)), x.target * 100, s=3, color="#c0392b", label="real cost at the firing")
    ax.set_ylim(0, max(1, float(np.nanpercentile(x.target * 100, 99))))
    ax.set_xlabel("held-out cases (crowds of 5,000+ contracts), sorted by prediction")
    ax.set_ylabel("extra cost, % of premium")
    ax.legend(fontsize=8)
    ax.set_title("Predicted range vs what really happened")
    ax = axes[1]
    cov = t.groupby("q").apply(lambda d: ((d.target >= d.p10) & (d.target <= d.p90)).mean() * 100, include_groups=False)
    ax.bar([f"{q:,}" for q in cov.index], cov.values, color="#6baed6")
    ax.axhline(80, color="#333", ls=":", lw=1)
    ax.set_ylim(0, 100)
    ax.set_xlabel("crowd size, contracts per leg")
    ax.set_ylabel("% of real costs inside the range")
    ax.set_title("Calibration (target about 80%)")
    fig.tight_layout()
    fig.savefig(path, dpi=110)


def main():
    os.makedirs(OUT, exist_ok=True)
    rows = pd.read_parquet(os.path.join(DATA, "impact_rows.parquet"))
    perp = pd.read_parquet(os.path.join(DATA, "perp_mid.parquet"))
    df = features(rows, perp)
    finite = np.isfinite(df["baseline"]) & np.isfinite(df["target"])  # out-of-book rows: the card shows "over capacity"
    df, dropped = df[finite].reset_index(drop=True), int((~finite).sum())
    tr, te, label = split(df)
    models = train(tr)
    te = te.copy()
    te["p10"], te["p50"], te["p90"] = predict(models, te)
    res = {"test": label, "train_rows": len(tr), "test_rows": len(te), "out_of_book_rows_dropped": dropped,
           **metrics(te)}
    final = train(df)  # the served model uses all data
    for k, m in final.items():
        m.booster_.save_model(os.path.join(OUT, f"impact_{k}.txt"))
    te.to_parquet(os.path.join(OUT, "impact_test.parquet"))
    json.dump(res, open(os.path.join(OUT, "impact_metrics.json"), "w"), indent=1)
    plot(te, os.path.join(OUT, "impact_calibration.png"))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
