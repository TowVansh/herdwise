"""Herdwise prototype demo (Streamlit). Run: run_demo.bat   (or: py -m streamlit run app.py)

Every number comes from Delta's recorded public order books (proto/data) or from the simulated flow in herds.py;
simulated or assumed inputs are labelled on screen.
"""
import gzip
import json
import os
import time
from datetime import datetime, timezone

import altair as alt
import lightgbm as lgb
import numpy as np
import pandas as pd
import streamlit as st

import live
import live_route
from impact import FEATURES, QS, features

HERE = os.path.dirname(os.path.abspath(__file__))
DATA, OUT = os.path.join(HERE, "data"), os.path.join(HERE, "out")
EVIDENCE_PNG = os.path.join(OUT, "hourly_herd_chart.png")

st.set_page_config(page_title="Herdwise demo", layout="wide")


@st.cache_resource
def load():
    rows = pd.read_parquet(os.path.join(DATA, "impact_rows.parquet"))
    perp = pd.read_parquet(os.path.join(DATA, "perp_mid.parquet"))
    models = {k: lgb.Booster(model_file=os.path.join(OUT, f"impact_{k}.txt")) for k in ("p10", "p50", "p90")}
    return rows, perp, models


def card_curve(row, perp, models, side, qs):
    X = features(pd.DataFrame([row]), perp, qs=qs)
    X = X[X.side == side].reset_index(drop=True)
    # The recorded walk exists only on the grid; between grid points interpolate on log(q).
    grid = [row[f"now_{side}_{q}"] for q in QS]
    finite = [(np.log10(q), v) for q, v in zip(QS, grid) if np.isfinite(v)]
    X["baseline"] = [np.interp(np.log10(q), *zip(*finite)) if finite and np.log10(q) <= finite[-1][0] else np.inf
                     for q in X.q]
    fin = X.baseline.replace(np.inf, np.nan)
    p = {k: (fin + m.predict(X[FEATURES].replace(np.inf, np.nan))).to_numpy() for k, m in models.items()}
    lo, hi = np.minimum(p["p10"], p["p90"]), np.maximum(p["p10"], p["p90"])
    X["p10"], X["p50"], X["p90"] = lo, np.clip(p["p50"], lo, hi), hi
    X.loc[~np.isfinite(X.baseline), ["p10", "p50", "p90"]] = np.inf  # the book can't fill it at all
    return X


def stat(col, label, value, note):
    col.metric(label, value)
    if note:
        col.caption(note)


rows, perp, models = load()
st.title("Herdwise: price the crowd before you join it")
st.caption("Prototype on Delta Exchange's recorded public order books "
           f"({pd.to_datetime(rows.M.min(), unit='us'):%d %b %H:%M} to {pd.to_datetime(rows.M.max(), unit='us'):%d %b %H:%M} UTC). "
           "Marketplace subscriptions and webhook orders are simulated: only Delta can see them.")
with st.sidebar:
    st.header("How Herdwise works")
    st.markdown("1. **Detect** herds: orders that are the same trade at the same moment (HDBSCAN).\n"
                "2. **Forecast** how big each herd will be next time (LightGBM, Poisson).\n"
                "3. **Price** what that crowd pays at the firing (LightGBM quantiles).\n"
                "4. **Show** it on the strategy card: cost range and capacity meter.\n"
                "5. **Route** opted-in orders as one, same price for all (fixed rules).\n"
                "6. **Learn**: check every prediction against the real fill.")
    st.divider()
    st.markdown("**Real data:** Delta's public order books and trades, recorded by us.\n\n"
                "**Simulated:** Marketplace subscribers and webhook orders (only Delta sees them).\n\n"
                "**Assumed:** crowd size (slider), the card's profit, refill after our own orders (5 s).")
tabs = st.tabs(["1 Strategy card", "2 Hidden herd", "3 Crowd forecast", "4 Herd Route", "5 Stress exit",
                "6 Calibration", "Evidence", "Live now"])

with tabs[0]:
    c1, c2, c3 = st.columns(3)
    u = c1.selectbox("Underlying", ["ETH", "BTC"])
    stc = c1.selectbox("Structure", ["strangle", "straddle"])
    side = c2.selectbox("Side", ["sell", "buy"])
    when = c2.selectbox("Fires at", ["top of the hour", "an ordinary minute"])
    subs = c3.slider("Subscribers", 1, 1000, 200)
    lots = c3.slider("Contracts per subscriber, per leg", 1, 100, 25)
    profit = st.number_input("Card's average profit per trade, % of premium (assumption, from the strategy's own card)",
                             1.0, 200.0, 40.0)
    pick = rows[(rows.u == u) & (rows.st == stc) & ((rows.minute == 0) if when.startswith("top") else (rows.minute == 30))]
    times = sorted(pick.M.unique(), reverse=True)
    labels = [f"typical: median over all {len(times)} recorded"] + [f"{pd.to_datetime(m, unit='us'):%d %b %H:%M} UTC" for m in times]
    choice = st.selectbox("Order book 60 s before the firing", labels)
    use = pick if choice.startswith("typical") else pick[pick.M == times[labels.index(choice) - 1]]
    q = subs * lots
    grid = sorted(set(np.unique(np.round(np.logspace(1, 5, 41))).astype(int)) | {q})
    cur = (pd.concat([card_curve(r, perp, models, side, grid) for r in use.to_dict("records")])
           .groupby("q")[["p10", "p50", "p90", "baseline"]].median().reset_index())
    row = use.sort_values("M").iloc[-1].to_dict()
    now = cur[cur.q == q].iloc[0]
    over = not np.isfinite(now.p50)
    ok = cur[np.isfinite(cur.p50) & (cur.p50 * 100 <= profit * 0.25)]
    capacity = int(ok.q.max()) if len(ok) else 0
    m1, m2, m3 = st.columns(3)
    stat(m1, "Crowd (contracts per leg)", f"{q:,}", f"{subs} subscribers × {lots}")
    if over:
        stat(m2, "Extra cost of the crowd", "over capacity", "the order book can't fill this crowd at all")
        stat(m3, "Crowd-adjusted profit", "n/a", "")
    else:
        stat(m2, "Extra cost of the crowd (P50)", f"{now.p50 * 100:.2f}%",
             f"of premium; P10-P90 range {max(now.p10, 0) * 100:.2f}-{max(now.p90, 0) * 100:.2f}%")
        stat(m3, "Crowd-adjusted profit", f"{profit - now.p50 * 100:.1f}%", f"of premium; the card says {profit:.0f}%")
    used = q / capacity if capacity else float("inf")
    st.progress(min(used, 1.0), text=f"Capacity used: {used:.0%}. Capacity = largest crowd whose cost stays under "
                                     f"a quarter of the profit = {capacity:,} contracts per leg")
    c = cur[np.isfinite(cur.p50)].copy()
    c[["p10", "p50", "p90", "baseline"]] = c[["p10", "p50", "p90", "baseline"]].clip(lower=0) * 100
    x = alt.X("q:Q", scale=alt.Scale(type="log"), title="crowd, contracts per leg")
    band = alt.Chart(c).mark_area(opacity=0.3, color="#4c78a8").encode(x, alt.Y("p10:Q", title="extra cost, % of premium"),
                                                                        alt.Y2("p90:Q"))
    p50 = alt.Chart(c).mark_line(color="#1f4e79", strokeWidth=2.5).encode(x, y="p50:Q")
    walk = alt.Chart(c).mark_line(color="#888", strokeDash=[4, 4]).encode(x, y="baseline:Q")
    rule = alt.Chart(pd.DataFrame({"q": [q]})).mark_rule(color="#c0392b").encode(x="q:Q")
    st.altair_chart((band + p50 + walk + rule).properties(height=320), width="stretch")
    st.caption(f"Blue band: the model's P10-P90 range. Dark line: P50. Grey dashed: plain walk of the book 60 s before "
               f"(no AI). Red line: this crowd. Next daily expiry, {len(use)} recorded firing{'s' if len(use) > 1 else ''}. "
               "Model: LightGBM quantiles on how the book changes before the firing (impact.py).")

with tabs[1]:
    h = json.load(open(os.path.join(OUT, "herds.json"), encoding="utf-8"))
    hard = h["hard"]
    st.subheader("Two strategies with different names, one trade")
    st.image(os.path.join(OUT, "herds.png"))
    a, b, c = st.columns(3)
    stat(a, "Match score on the hard test (ARI)", f"{hard['ari']:.3f}", f"1.0 = perfect; easy test {h['easy']['ari']:.3f}")
    stat(b, "True herds found", f"{hard['found']} of {hard['true_herd_legs']}", "herd legs, including the hidden herd")
    stat(c, "False herds", f"{hard['false_herds']}", f"all small: at most {hard['largest_false_herd']} orders")
    df = pd.DataFrame(hard["herds"]).sort_values("members", ascending=False)
    df["sources"] = df["sources"].apply(lambda s: ", ".join(s) or "(individual traders)")
    df["leg"] = df["leg"].map({"P": "put", "C": "call"})
    st.dataframe(df[["u", "leg", "strike", "side", "t_from", "t_to", "members", "contracts", "sources", "hidden", "structure"]]
                 .rename(columns={"u": "coin", "t_from": "from (s)", "t_to": "to (s)", "members": "orders",
                                  "hidden": "hidden herd", "structure": "structure id"}), hide_index=True)
    st.caption("Simulated flow: 1,010 orders in 10 s, including decoys on the same strikes. HDBSCAN on order "
               "fingerprints, then each cluster is cut to its time burst (herds.py).")
    rh_path = os.path.join(OUT, "real_herds.json")
    if os.path.exists(rh_path):
        rh = json.load(open(rh_path, encoding="utf-8"))
        st.divider()
        st.subheader("The same finder on Delta’s real trade tape")
        a, b, c = st.columns(3)
        stat(a, "Tops of the hour with a same-trade burst", f"{rh['share_of_tops_of_hour_with_a_burst']:.0%}",
             f"vs {rh['share_of_control_minutes_with_a_burst']:.0%} of ordinary minutes ({rh['tops_of_hour']} hours)")
        stat(b, "Straddle or strangle herds per top of the hour", f"{rh['two_leg_herds_per_top_of_hour']:.1f}",
             f"vs {rh['two_leg_herds_per_control_minute']:.2f} per ordinary minute")
        if rh.get("biggest_two_leg"):
            when, p = rh["biggest_two_leg"][0]
            stat(c, "Biggest two-leg herd", f"{sum(p['orders'])} orders",
                 f"{when} UTC: {p['call']} + {p['put']}, all {p['side']}, within {p['to_s'] - p['from_s']:.1f} s")
        if os.path.exists(os.path.join(OUT, "real_herds.png")):
            st.image(os.path.join(OUT, "real_herds.png"))
        st.caption(f"Burst: {rh['definition']}. The public tape shows the taker side but not who traded, so "
                   "these are herds by behaviour; only Delta can tie them to strategies (real_herds.py).")

with tabs[2]:
    fc = json.load(open(os.path.join(OUT, "forecast.json"), encoding="utf-8"))
    st.subheader("How many copies will go out at the next firing?")
    st.image(os.path.join(OUT, "forecast.png"))
    a, b, c = st.columns(3)
    stat(a, "Forecast error (copies, mean)", f"{fc['mae_model']}", f"vs {fc['mae_same_as_yesterday']} for 'same as yesterday'")
    stat(b, "Real herd inside P10-P90", f"{fc['coverage_p10_p90']:.0%}", "target about 80%")
    stat(c, "Trending strategy, error", f"{fc['trending_strategy']['mae_model']}",
         f"vs {fc['trending_strategy']['mae_same_as_yesterday']} for 'same as yesterday'")
    st.caption(f"Simulated subscriber histories (only Delta has the real ones). Test: {fc['test']}. The model learns "
               "the growth factor on top of yesterday's herd, so it can follow a homepage surge it never saw in training "
               "(forecast.py). Its forecast feeds the crowd size on the strategy card.")

with tabs[3]:
    r = json.load(open(os.path.join(OUT, "router.json"), encoding="utf-8"))
    t = pd.DataFrame(r["table"])
    st.subheader("Same trade, same second: who pays?")
    c1, c2, c3 = st.columns(3)
    u2 = c1.selectbox("Underlying ", ["ETH", "BTC"])
    st2 = c2.selectbox("Structure ", ["strangle", "straddle"])
    side2 = c3.selectbox("Side ", ["sell", "buy"])
    sub = t[(t.u == u2) & (t.st == st2) & (t.side == side2)].sort_values("q")
    q5 = sub[sub.q == 5000].iloc[0]
    a, b, c = st.columns(3)
    g_lo, g_hi = q5.get("naive_spread_first_to_last_p10_p90", [None, None]) if hasattr(q5, "get") else (None, None)
    s_lo, s_hi = q5.get("saving_p10_p90", [None, None]) if hasattr(q5, "get") else (None, None)
    stat(a, "Everyone at once, 5,000 contracts", f"{q5.naive_spread_first_to_last_median:.2f} pts",
         "more of the premium lost by the last members than the first"
         + (f" ({g_lo:.2f}-{g_hi:.2f} across random crowds)" if g_lo is not None else ""))
    stat(b, "Herd Route", "1 price", "every member gets the parent order's average price")
    stat(c, "Saving vs everyone at once", f"{q5.saving_median:.2f} pts",
         (f"range {s_lo:.2f}-{s_hi:.2f}; " if s_lo is not None else "")
         + f"better in {q5.share_routing_helped:.0%} of {int(q5.cases)} recorded minutes")
    long = sub.melt(id_vars="q", value_vars=["naive_avg_median", "routed_median"], var_name="how", value_name="loss")
    long["how"] = long["how"].map({"naive_avg_median": "everyone at once", "routed_median": "Herd Route"})
    long["crowd"] = long["q"].map(lambda v: f"{v:,}")
    st.altair_chart(alt.Chart(long).mark_bar().encode(
        x=alt.X("crowd:N", title="crowd, contracts per leg", sort=[f"{v:,}" for v in sorted(sub.q)]),
        xOffset="how:N", y=alt.Y("loss:Q", title="% of premium lost vs the mid 1 s before"),
        color=alt.Color("how:N", scale=alt.Scale(domain=["everyone at once", "Herd Route"], range=["#b0b0b0", "#1f4e79"]),
                        title=None)).properties(height=300), width="stretch")
    table = sub.assign(decision=np.where(sub.saving_median > 0, "route", "don't route (book deep enough)"),
                       q=sub.q.map(lambda v: f"{v:,}"),
                       share_routing_helped=sub.share_routing_helped.map(lambda v: f"{v:.0%} of replays"))
    st.dataframe(table[["q", "naive_avg_median", "naive_spread_first_to_last_median", "routed_median", "saving_median",
                        "share_routing_helped", "decision"]].rename(columns={
        "q": "crowd", "naive_avg_median": "everyone at once: avg loss", "naive_spread_first_to_last_median":
        "first-to-last gap", "routed_median": "Herd Route: loss", "saving_median": "saving",
        "share_routing_helped": "Herd Route did better in", "decision": "rule"}), hide_index=True)
    st.caption(f"Replays on real recorded books at {int(q5.cases)} recorded hours and half hours, each with "
               f"{r.get('seeds', 1)} random crowds (sizes, arrival order, start time); losses in points of premium, "
               f"medians. Assumption: liquidity our own orders take comes back after {r['refill_s']:.0f} s. "
               "Herd Route runs only when the predicted saving beats the cost of waiting (router.py).")

with tabs[4]:
    st.subheader("Everyone exits in the same minute on a crash day")
    st.warning("Built stressed book: today's recorded book with less depth and wider prices. Not a measurement.")
    u3 = st.selectbox("Underlying  ", ["ETH", "BTC"])
    depth_x = st.slider("Depth left (share of today's)", 0.05, 1.0, 0.2)
    spread_x = st.slider("Prices pushed away from mid (× today's distance)", 1.0, 5.0, 3.0)
    q3 = st.slider("Contracts per leg to close", 100, 50000, 5000, step=100)
    books = {}
    with gzip.open(os.path.join(DATA, "books.jsonl.gz"), "rt", encoding="utf-8") as f:
        for line in f:
            o = json.loads(line)
            if o["u"] == u3 and o["st"] == "strangle" and o["k"] == 0:
                books.setdefault(o["M"], {})[o["sym"]] = o
    M3 = max(books)

    def exit_cost(dx, sx):
        """Closing a short strangle = buying both legs; % of premium paid above the mid, or None if the book runs out."""
        total_mid = total_cost = 0.0
        for o in books[M3].values():
            bids, asks = o["bids"], o["asks"]
            mid = (bids[0][0] + asks[0][0]) / 2
            got = cost = 0.0
            for p, s in [(mid + (p - mid) * sx, s * dx) for p, s in asks]:
                take = min(s, q3 - got)
                got, cost = got + take, cost + take * p
                if got >= q3:
                    break
            if got < q3:
                return None
            total_mid += mid
            total_cost += cost / got - mid
        return total_cost / total_mid * 100

    calm, stressed = exit_cost(1.0, 1.0), exit_cost(depth_x, spread_x)
    a, b = st.columns(2)
    stat(a, "Exit cost on today's book", "over capacity" if calm is None else f"{calm:.1f}%", "of premium, recorded book")
    stat(b, "Exit cost on the stressed book", "over capacity" if stressed is None else f"{stressed:.1f}%",
         "of premium; 'over capacity' = the book can't absorb the whole exit")
    st.caption(f"Strangle legs {', '.join(books[M3])} at {pd.to_datetime(M3, unit='us'):%d %b %H:%M} UTC.")

with tabs[5]:
    m = json.load(open(os.path.join(OUT, "impact_metrics.json"), encoding="utf-8"))
    st.subheader(f"Impact model checked on {m['test']}")
    st.image(os.path.join(OUT, "impact_calibration.png"))
    a, b = st.columns(2)
    stat(a, "Real costs inside the P10-P90 range", f"{m['all']['coverage_p10_p90']:.0%}", "target about 80%")
    stat(b, "Error vs plain book walk", f"{(1 - m['all']['mae_model_p50'] / m['all']['mae_baseline_walk_now']):.0%} lower",
         f"{m['all']['mae_model_p50']:.3f} vs {m['all']['mae_baseline_walk_now']:.3f} points of premium (mean)")
    names = {"all": "all cases", "top_of_hour": "top of the hour", "q_5000_plus": "crowds of 5,000+",
             "eth_q_5000_plus": "ETH crowds of 5,000+"}
    st.dataframe(pd.DataFrame({names[k]: v for k, v in m.items() if isinstance(v, dict)}).T.rename(columns={
        "rows": "cases", "coverage_p10_p90": "inside P10-P90", "mae_model_p50": "model error (pts)",
        "mae_baseline_walk_now": "book-walk error (pts)"}))
    st.caption("Errors are mean absolute errors in points of premium. Short history: treat as a first check, not a "
               "general result (impact.py).")

with tabs[6]:
    st.subheader("Option trades per second around the top of each hour vs ordinary minutes")
    if os.path.exists(EVIDENCE_PNG):
        st.image(EVIDENCE_PNG)
    st.write("In the first 10 s after each hour, option trades on Delta jump about 4× (BTC and ETH, both days). "
             "Depth and spread just before are unchanged: market makers don't pull quotes. Data 21-22 Nov 2026, "
             "go/no-go test written down before recording.")


@st.cache_resource
def get_feed():
    return live.Feed()


with tabs[7]:
    st.subheader("Delta’s option trades, live")
    feed = get_feed()

    @st.fragment(run_every="1s")
    def live_panel():
        now = feed.now()
        nxt = (int(now) // 3600 + 1) * 3600
        left = max(0, nxt - now)
        last, typical = feed.burst()
        a, b, c = st.columns(3)
        stat(a, "Next herd time: top of the hour", f"{int(left // 60):02d}:{int(left % 60):02d}",
             f"{datetime.fromtimestamp(nxt, timezone.utc):%H:%M} UTC, on Delta’s clock")
        warm = time.time() - feed.started < 600
        stat(b, "Option trades in the last 10 s", f"{last}",
             "typical 10 s: measuring (needs 10 minutes)" if warm else f"a typical 10 s now: {typical:g}")
        stat(c, "Feed", "live" if feed.status.startswith("live") else "connecting", feed.status)
        s = pd.DataFrame(feed.series(180), columns=["s", "BTC options", "ETH options"])
        long = s.melt("s", var_name="coin", value_name="trades")
        lines = alt.Chart(long).mark_line(strokeWidth=2).encode(
            x=alt.X("s:Q", title="seconds (0 = now)"), y=alt.Y("trades:Q", title="option trades per second"),
            color=alt.Color("coin:N", scale=alt.Scale(range=["#1f4e79", "#c0392b"]), title=None))
        hours = pd.DataFrame({"s": [x for x in s.s if (int(now) + x) % 3600 == 0]})
        layer = lines if hours.empty else lines + alt.Chart(hours).mark_rule(strokeDash=[4, 4], color="#888").encode(x="s:Q")
        st.altair_chart(layer.properties(height=280), width="stretch")
        st.caption("Next daily expiry, strikes within 3% of spot, from Delta’s public feed (no account needed). "
                   "Grey dashed line: the top of the hour.")

    live_panel()
    st.divider()
    st.subheader("Herd Route on today’s live order books")
    st.caption("Dry run: reads Delta’s live public books every 2 s and simulates the fills. No orders are sent. "
               "With a Delta demo-account key, live_route.py --testnet sends the same child orders to Delta’s testnet.")
    c1, c2, c3, c4 = st.columns(4)
    lu = c1.selectbox("Underlying   ", ["ETH", "BTC"])
    lst = c2.selectbox("Structure   ", ["strangle", "straddle"])
    lside = c3.selectbox("Side   ", ["sell", "buy"])
    lq = c4.number_input("Crowd, contracts per leg", 100, 200000, 20000, step=1000)
    force = st.checkbox("Route even if the book is deep enough (to show the slicing)")
    if st.button("Run now (about 25 s)"):
        with st.spinner("Reading live books and slicing the parent order…"):
            res, _ = live_route.run(lu, lst, lside, int(lq), force_route=force)
        st.session_state["live_route"] = res
    res = st.session_state.get("live_route")
    if res:
        a, b, c = st.columns(3)
        stat(a, "Decision", "Herd Route" if res["decision"] == "Herd Route" else "Send at once",
             f"crowd impact {res['crowd_impact_pts']:.2f} pts vs the {res['route_threshold_pts']} pts threshold")
        stat(b, "Our loss vs mid", f"{res['our_loss_pct_of_premium']:.2f}%",
             f"everyone at once: {res['everyone_at_once_avg_loss_pct']:.2f}% average")
        stat(c, "Everyone at once: first-to-last gap", f"{res['everyone_at_once_first_to_last_gap_pts']:.2f} pts",
             f"{res['members']} members, {res['crowd_contracts_per_leg']:,} contracts per leg")
        rows = [dict(leg=k, **c) for k, v in res["children"].items() for c in v]
        if rows:
            st.dataframe(pd.DataFrame(rows).rename(columns={"t": "second", "asked": "child size", "filled": "filled",
                                                            "avg": "avg price", "limit": "price limit"}), hide_index=True)
        st.caption(f"{', '.join(res['legs'])} · {res['time_utc']} UTC · {res['mode']}")
