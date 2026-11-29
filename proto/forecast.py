"""Herdwise prototype, step 5: forecast how big each herd will be at its next firing.

Subscriber histories live only inside Delta, so they are simulated: 8 Marketplace strategies over 90 days, each with
subscribers joining after good days and leaving after bad ones, a weekend dip, and one strategy that starts trending
on the homepage on day 60 (a surge the model has never seen). The herd at each daily firing is the subscribers who
are online and copying.

Model: LightGBM with a Poisson objective on what Delta knows the day before (yesterday's herd, the 3- and 7-day
trend, subscribers, day of week, the strategy's last return, whether it is listed on the homepage).
P10-P90 come from the Poisson distribution around the prediction.
Test: walk-forward, trained on days < 60, tested on days 60-89 (including the surge). Baseline: "same as yesterday".

Usage: py forecast.py     writes proto/out/forecast.json and forecast.png
"""
import json
import os

import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy.stats import poisson

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
DAYS, SPLIT, TREND_DAY = 90, 60, 60
FEATURES = ["last", "mean3", "slope7", "subs", "dow", "ret", "homepage"]


def simulate(seed=3):
    rng = np.random.default_rng(seed)
    rows = []
    for s in range(8):
        subs, edge = int(rng.integers(20, 300)), rng.normal(0.3, 0.6)
        for d in range(DAYS):
            homepage = int(s == 0 and d >= TREND_DAY)
            ret = rng.normal(edge, 2.0)                       # the strategy's daily return, %
            joins = rng.poisson(max(0.5, 0.02 * subs * (1 + 0.4 * ret) + 25 * homepage))
            leaves = rng.binomial(subs, min(0.2, max(0.005, 0.02 - 0.01 * ret)))
            subs = max(1, subs + joins - leaves)
            online = 0.75 if d % 7 in (5, 6) else 0.92         # weekends: fewer copies go out
            rows.append({"strategy": f"S{s}", "day": d, "subs": subs, "ret": ret, "homepage": homepage,
                         "herd": int(rng.binomial(subs, online))})
    return pd.DataFrame(rows)


def add_features(df):
    out = []
    for _, g in df.groupby("strategy"):
        g = g.sort_values("day").copy()
        # Everything is known the day before the firing.
        g["last"] = g["herd"].shift(1).clip(lower=1)
        g["mean3"] = g["herd"].shift(1).rolling(3).mean() / g["last"]          # ratios, so the trees see shape, not level
        g["slope7"] = (g["herd"].shift(1) - g["herd"].shift(8)) / 7 / g["last"]
        g["subs"] = g["subs"].shift(1) / g["last"]
        g["ret"] = g["ret"].shift(1)
        g["dow"] = g["day"] % 7
        out.append(g)
    return pd.concat(out).dropna()


def main():
    os.makedirs(OUT, exist_ok=True)
    df = add_features(simulate())
    tr, te = df[df.day < SPLIT], df[df.day >= SPLIT].copy()
    # Poisson with log(yesterday's herd) as offset: the trees learn the growth factor, so herds bigger than any
    # seen in training (a homepage surge) can still be forecast.
    m = lgb.LGBMRegressor(objective="poisson", n_estimators=300, learning_rate=0.05, num_leaves=15,
                          min_child_samples=20, verbose=-1).fit(tr[FEATURES], tr["herd"], init_score=np.log(tr["last"]))
    te["pred"] = te["last"] * np.exp(m.predict(te[FEATURES], raw_score=True))
    te["p10"], te["p90"] = poisson.ppf(0.1, te["pred"]), poisson.ppf(0.9, te["pred"])
    inside = (te.herd >= te.p10) & (te.herd <= te.p90)
    res = {"test": f"days {SPLIT}-{DAYS - 1} of {DAYS}, 8 simulated strategies, walk-forward",
           "mae_model": round(float((te.herd - te.pred).abs().mean()), 1),
           "mae_same_as_yesterday": round(float((te.herd - te["last"]).abs().mean()), 1),
           "coverage_p10_p90": round(float(inside.mean()), 3),
           "trending_strategy": {"mae_model": round(float((te[te.strategy == "S0"].herd - te[te.strategy == "S0"].pred).abs().mean()), 1),
                                 "mae_same_as_yesterday": round(float((te[te.strategy == "S0"].herd - te[te.strategy == "S0"]["last"]).abs().mean()), 1)},
           "series": te[te.strategy == "S0"][["day", "herd", "pred", "p10", "p90"]].round(1).to_dict("records")}
    assert res["coverage_p10_p90"] > 0, "forecast range never holds the real herd"
    json.dump(res, open(os.path.join(OUT, "forecast.json"), "w"), indent=1)

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    full = df[df.strategy == "S0"]
    s = te[te.strategy == "S0"]
    fig, ax = plt.subplots(figsize=(9, 3.8))
    ax.plot(full.day, full.herd, color="#333", lw=1.2, label="real herd size (simulated)")
    ax.fill_between(s.day, s.p10, s.p90, color="#9ecae1", label="forecast P10-P90")
    ax.plot(s.day, s.pred, color="#08519c", lw=1.2, label="forecast")
    ax.axvline(TREND_DAY, color="#c0392b", ls=":", lw=1)
    ax.text(TREND_DAY + 0.5, ax.get_ylim()[1] * 0.92, "listed on the homepage", color="#c0392b", fontsize=8)
    ax.set_xlabel("day")
    ax.set_ylabel("copies at the daily firing")
    ax.set_title("Crowd forecast for a strategy that starts trending (test days only)")
    ax.legend(fontsize=8, loc="upper left")
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, "forecast.png"), dpi=110)
    print(json.dumps({k: v for k, v in res.items() if k != "series"}, indent=1))


if __name__ == "__main__":
    main()
