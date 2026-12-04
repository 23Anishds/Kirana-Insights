"""Experiments for the 7-day forecast: ablation, loss functions, tuning, model comparison, error analysis.
Run everything:        python experiments.py
Run some:              python experiments.py --only ablation objectives
Quick tuning test:     python experiments.py --only tuning --trials 8
Outputs (CSV/PNG) go to artifacts/experiments/.  Choose settings on VAL; TEST is only for the final report.
"""
import argparse
from datetime import datetime
import json
import os
import time
import warnings
import numpy as np
import pandas as pd

from ml_preprocessing import ARTIFACTS, build_datasets, make_preprocessor

warnings.filterwarnings("ignore", message=".*eval_set.*deprecated.*")
warnings.filterwarnings("ignore", category=FutureWarning)

try:
    import lightgbm as lgb
    HAVE_LGB = True
except ImportError:
    from sklearn.ensemble import HistGradientBoostingRegressor
    HAVE_LGB = False
    print("!! LightGBM not installed -> scikit-learn fallback (Tweedie is skipped). Run: pip install lightgbm\n")

SEED = 42
OUT = f"{ARTIFACTS}/experiments"
os.makedirs(OUT, exist_ok=True)


# ------------------------------------------------------------------ helpers
def mae(a, b): return float(np.mean(np.abs(np.asarray(a) - np.asarray(b))))
def rmse(a, b): return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))
def wape(a, b): return float(np.abs(np.asarray(a) - np.asarray(b)).sum() / max(np.asarray(a).sum(), 1e-9))
def score(y, p): return dict(MAE=mae(y, p), RMSE=rmse(y, p), WAPE=wape(y, p))


def fit_gbm(Xtr, ytr, Xva, yva, objective="poisson", params=None):
    """LightGBM with early stopping on validation MAE. objective can be 'tweedie_1.5'.
    Returns (model, n_trees, seconds) or None if the objective isn't available."""
    params = dict(params or {})
    t0 = time.time()
    if HAVE_LGB:
        p = dict(objective=objective, metric="l1", n_estimators=3000, learning_rate=0.05, num_leaves=31,
                 min_child_samples=200, subsample=0.8, subsample_freq=1, colsample_bytree=1.0,
                 reg_lambda=1.0, random_state=SEED, verbose=-1)
        if objective.startswith("tweedie_"):
            p["objective"], p["tweedie_variance_power"] = "tweedie", float(objective.split("_")[1])
        p.update(params)
        m = lgb.LGBMRegressor(**p)
        m.fit(Xtr, ytr, eval_set=[(Xva, yva)], callbacks=[lgb.early_stopping(50, verbose=False)])
        return m, int(m.best_iteration_ or p["n_estimators"]), time.time() - t0
    loss = {"regression": "squared_error", "regression_l1": "absolute_error", "poisson": "poisson"}.get(objective)
    if loss is None:
        return None
    mapping = {"num_leaves": "max_leaf_nodes", "min_child_samples": "min_samples_leaf",
               "reg_lambda": "l2_regularization", "learning_rate": "learning_rate"}
    kw = {mapping[k]: v for k, v in params.items() if k in mapping}
    kw.setdefault("learning_rate", 0.05)
    kw.setdefault("min_samples_leaf", 200)
    m = HistGradientBoostingRegressor(loss=loss, max_iter=500, early_stopping=True, n_iter_no_change=20,
                                      random_state=SEED, **kw).fit(Xtr, ytr)
    return m, int(m.n_iter_), time.time() - t0


def pred(m, X):
    return np.clip(m.predict(X), 0, None)


def prepare(ds, feats, kind="tree"):
    """Fit the preprocessor on TRAIN only for this feature subset; return transformed train/val/test."""
    pre = make_preprocessor(kind, feats).fit(ds["X"]["train"][feats])
    return {s: pre.transform(ds["X"][s][feats]) for s in ["train", "val", "test"]}


def save(df, name):
    df.round(4).to_csv(f"{OUT}/{name}.csv", index=False)
    print(f"   (saved {OUT}/{name}.csv)")


def append_tuning_trials(df):
    path = f"{OUT}/tuning_trials.csv"
    if os.path.exists(path):
        history = pd.read_csv(path)
        if "run_id" not in history:
            history["run_id"] = "previous"
        if "run_timestamp" not in history:
            history["run_timestamp"] = ""
        if "trial" not in history:
            history["trial"] = np.arange(1, len(history) + 1)
        df = pd.concat([history, df], ignore_index=True, sort=False)
    df.round(4).to_csv(path, index=False)
    print(f"   (appended run to {path})")


# ------------------------------------------------------------------ 1. ablation
GROUPS = {
    "level (product_avg, store_avg)": ["product_avg", "store_avg"],
    "long-run averages (roll28_*, cv28, trend)": ["roll28_mean", "roll28_std", "cv28", "trend_ratio"],
    "recent sales (lags, roll7, ewm7, today)": ["lag_1", "lag_7", "lag_14", "roll7_mean", "ewm7", "units_sold", "sold_vs_avg"],
    "calendar (weekday, month, ...)": ["day_of_week", "is_weekend", "month", "day_of_month", "dow_sin", "dow_cos", "pay_week"],
    "festival": ["is_festival_period", "days_to_festival", "days_since_festival"],
    "stock (levels, cover, restock, counts)": ["stock_start", "stock_end", "days_of_cover", "cover_ratio", "low_stock",
                                              "stockout_flag", "inferred_restock_qty", "days_since_last_sale",
                                              "days_since_last_count", "last_shrinkage"],
    "store traffic (bills, peak hour)": ["store_bills_lag1", "store_bills_roll7", "store_peak_hour_28d"],
    "product identity (pid, cat, margin)": ["pid", "cat", "margin_pct"],
}


def ablation(ds):
    print("\n=== 1. ABLATION: drop one feature group at a time (does the model really use it?) ===")
    feats = ds["features"]
    runs = [("ALL features", feats)]
    runs += [(f"minus {g}", [f for f in feats if f not in cols]) for g, cols in GROUPS.items()]
    runs += [("minus level AND long-run averages",
              [f for f in feats if f not in GROUPS["level (product_avg, store_avg)"] + GROUPS["long-run averages (roll28_*, cv28, trend)"]])]
    rows = []
    for name, fs in runs:
        X = prepare(ds, fs)
        m, n, sec = fit_gbm(X["train"], ds["y_reg"]["train"], X["val"], ds["y_reg"]["val"])
        rows.append(dict(setup=name, n_features=len(fs), val_MAE=mae(ds["y_reg"]["val"], pred(m, X["val"])),
                         test_MAE=mae(ds["y_reg"]["test"], pred(m, X["test"]))))
        print(f"   {name:<55s} val MAE {rows[-1]['val_MAE']:.3f}")
    df = pd.DataFrame(rows)
    df["val_change_vs_all"] = df["val_MAE"] - df.loc[0, "val_MAE"]
    print(df.round(3).to_string(index=False))
    print("   Reading it: a BIG positive change = the group matters; ~0 = the model doesn't need it.")
    save(df, "ablation")


# ------------------------------------------------------------------ 2. loss functions
def objectives(ds):
    print("\n=== 2. LOSS FUNCTIONS (sales are counts with many zeros) ===")
    X = prepare(ds, ds["features"])
    rows = []
    for obj in ["regression", "regression_l1", "poisson", "tweedie_1.2", "tweedie_1.5", "tweedie_1.8"]:
        res = fit_gbm(X["train"], ds["y_reg"]["train"], X["val"], ds["y_reg"]["val"], obj)
        if res is None:
            print(f"   {obj:<14s} skipped (needs LightGBM)")
            continue
        m, n, sec = res
        rows.append(dict(objective=obj, trees=n, val_MAE=mae(ds["y_reg"]["val"], pred(m, X["val"])),
                         test_MAE=mae(ds["y_reg"]["test"], pred(m, X["test"])), seconds=sec))
    df = pd.DataFrame(rows)
    print(df.round(3).to_string(index=False))
    print(f"   Best on VAL: {df.loc[df.val_MAE.idxmin(), 'objective']}  -> set OBJECTIVE in train.py to this")
    save(df, "objectives")


# ------------------------------------------------------------------ 3. tuning
def tuning(ds, trials):
    if trials < 1:
        raise ValueError("trials must be at least 1")
    print(f"\n=== 3. HYPERPARAMETER SEARCH ({trials} random trials, chosen on VAL) ===")
    X = prepare(ds, ds["features"])
    ytr, yva = ds["y_reg"]["train"], ds["y_reg"]["val"]
    space = dict(num_leaves=[15, 31, 63, 127], min_child_samples=[20, 50, 100, 200],
                 colsample_bytree=[0.5, 0.7, 0.9, 1.0], subsample=[0.7, 0.8, 1.0],
                 reg_lambda=[0, 1, 5, 10], learning_rate=[0.03, 0.05, 0.1])
    rng = np.random.RandomState(SEED)
    rows, best = [], None
    for i in range(trials):
        p = {k: v[rng.randint(len(v))] for k, v in space.items()}
        print(f"   Starting trial {i + 1:>2}/{trials}...", flush=True)
        m, n, sec = fit_gbm(X["train"], ytr, X["val"], yva, "poisson", p)
        v = mae(yva, pred(m, X["val"]))
        rows.append({"trial": i + 1, **p, "trees": n, "val_MAE": v})
        if best is None or v < best[0]:
            best = (v, p, m)
        print(f"   trial {i + 1:>2}/{trials}  val MAE {v:.3f}  {p}")
    dflt = fit_gbm(X["train"], ytr, X["val"], yva, "poisson")[0]
    default_val_mae = mae(yva, pred(dflt, X["val"]))
    df = pd.DataFrame(rows).sort_values("val_MAE")
    run_timestamp = datetime.now().astimezone()
    df.insert(0, "run_timestamp", run_timestamp.isoformat(timespec="seconds"))
    df.insert(0, "run_id", run_timestamp.strftime("%Y%m%d_%H%M%S_%f"))
    df.insert(2, "n_stores", int(ds["meta"]["train"]["store_id"].nunique()))
    append_tuning_trials(df)
    selected_params = best[1] if best[0] < default_val_mae else None
    print(f"   Default params : val {default_val_mae:.3f}")
    print(f"   Best candidate : val {best[0]:.3f}")
    print("   Candidate params:", best[1])
    if selected_params is None:
        print("   Keeping defaults: tuning did not improve validation MAE.")
    else:
        print("   Applying tuned parameters:", selected_params)
    json.dump(selected_params or {}, open(f"{OUT}/best_params.json", "w"), indent=2)
    print(f"   (saved {OUT}/best_params.json)")
    return selected_params


# ------------------------------------------------------------------ 4. model comparison
def models(ds):
    print("\n=== 4. MODEL COMPARISON ===")
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.linear_model import Ridge
    ytr, yva, yte = ds["y_reg"]["train"], ds["y_reg"]["val"], ds["y_reg"]["test"]
    feats = ds["features"]
    Xt, Xl = prepare(ds, feats, "tree"), prepare(ds, feats, "linear")
    rows = []

    def add(name, fit_fn, X):
        t0 = time.time()
        m = fit_fn()
        rows.append(dict(model=name, **{f"val_{k}": v for k, v in score(yva, pred(m, X["val"])).items()},
                         **{f"test_{k}": v for k, v in score(yte, pred(m, X["test"])).items()},
                         seconds=time.time() - t0))
        print(f"   {name:<28s} val MAE {rows[-1]['val_MAE']:.3f} | test MAE {rows[-1]['test_MAE']:.3f}")

    for nm, col in [("Baseline: last 7-day avg x 7", "roll7_mean"), ("Baseline: last 28-day avg x 7", "roll28_mean")]:
        rows.append(dict(model=nm, **{f"val_{k}": v for k, v in score(yva, ds["X"]["val"][col] * 7).items()},
                         **{f"test_{k}": v for k, v in score(yte, ds["X"]["test"][col] * 7).items()}, seconds=0))
    add("Ridge (linear)", lambda: Ridge(alpha=1.0).fit(Xl["train"], ytr), Xl)
    add("Random Forest", lambda: RandomForestRegressor(n_estimators=100, max_depth=12, min_samples_leaf=50,
                                                       max_features=0.5, n_jobs=-1, random_state=SEED).fit(Xt["train"], ytr), Xt)
    try:
        import xgboost as xgb
        add("XGBoost (poisson)", lambda: xgb.XGBRegressor(objective="count:poisson", n_estimators=2000, learning_rate=0.05,
                                                          max_depth=6, subsample=0.8, colsample_bytree=0.8,
                                                          early_stopping_rounds=50, eval_metric="mae", random_state=SEED)
            .fit(Xt["train"], ytr, eval_set=[(Xt["val"], yva)], verbose=False), Xt)
    except ImportError:
        print("   XGBoost not installed (optional: pip install xgboost)")
    except Exception as e:
        print("   XGBoost skipped:", e)
    name = "LightGBM (poisson)" if HAVE_LGB else "HistGradientBoosting (fallback)"
    add(name, lambda: fit_gbm(Xt["train"], ytr, Xt["val"], yva, "poisson")[0], Xt)
    df = pd.DataFrame(rows)
    print(df.round(3)[["model", "val_MAE", "test_MAE", "test_RMSE", "test_WAPE", "seconds"]].to_string(index=False))
    save(df, "model_comparison")


# ------------------------------------------------------------------ 5. error analysis
def errors(ds):
    print("\n=== 5. ERROR ANALYSIS (test set): where is the model weak? ===")
    X = prepare(ds, ds["features"])
    m = fit_gbm(X["train"], ds["y_reg"]["train"], X["val"], ds["y_reg"]["val"], "poisson")[0]
    raw, meta = ds["X"]["test"].reset_index(drop=True), ds["meta"]["test"].reset_index(drop=True)
    d = pd.DataFrame({"y": ds["y_reg"]["test"].values, "pred": pred(m, X["test"]),
                      "base": (raw["roll28_mean"] * 7).values, "store": meta.store_id, "product": meta.product_id,
                      "category": meta.category, "weekday": raw.day_of_week,
                      "festival": raw.is_festival_period.map({0: "no", 1: "yes"}),
                      "stock_bucket": pd.cut(raw.stock_end, [-1, 0, 5, 15, 1e9], labels=["0", "1-5", "6-15", "16+"]),
                      "demand_bucket": pd.cut(ds["y_reg"]["test"].values, [-1, 2, 5, 9, 1e9], labels=["0-2", "3-5", "6-9", "10+"])})
    d["err"], d["err_base"], d["bias"] = (d.y - d.pred).abs(), (d.y - d.base).abs(), d.pred - d.y
    allrows = []
    for col in ["weekday", "festival", "stock_bucket", "demand_bucket", "category", "store", "product"]:
        g = d.groupby(col, observed=True).agg(rows=("y", "size"), MAE_model=("err", "mean"), MAE_baseline=("err_base", "mean"),
                                              bias=("bias", "mean"), avg_actual=("y", "mean")).reset_index().rename(columns={col: "slice"})
        g.insert(0, "by", col)
        g["improvement_%"] = (g.MAE_baseline - g.MAE_model) / g.MAE_baseline * 100
        allrows.append(g)
        if col in ["weekday", "festival", "stock_bucket", "demand_bucket"]:
            print(f"\n   by {col}:"); print(g.drop(columns="by").round(2).to_string(index=False))
    full = pd.concat(allrows)
    save(full, "error_analysis")
    worst = full[full["rows"] >= 200].sort_values("improvement_%").head(5)
    print("\n   Weakest slices (smallest gain over the baseline):")
    print(worst[["by", "slice", "rows", "MAE_model", "MAE_baseline", "improvement_%"]].round(2).to_string(index=False))
    print("   bias > 0 means the model over-predicts, < 0 means it under-predicts.")
    print("   Note: 'demand_bucket' groups rows by the ACTUAL result, so low buckets look over-predicted and high ones")
    print("   under-predicted. That is regression to the mean, not a bug - don't read it as model failure.")
    try:
        import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 2, figsize=(11, 4))
        q = d.groupby(pd.qcut(d.pred, 10, duplicates="drop"), observed=True)[["pred", "y"]].mean()
        ax[0].plot(q.pred, q.y, "o-"); ax[0].plot([0, q.pred.max()], [0, q.pred.max()], "--", color="gray")
        ax[0].set_xlabel("predicted 7-day units"); ax[0].set_ylabel("actual 7-day units"); ax[0].set_title("Calibration (closer to dashed line = better)")
        ax[1].hist(d.y - d.pred, bins=60); ax[1].set_title("Errors (actual - predicted)")
        plt.tight_layout(); plt.savefig(f"{OUT}/error_plots.png", dpi=130); plt.close()
        print(f"   (saved {OUT}/error_plots.png)")
    except Exception as e:
        print("   plot skipped:", e)


def run_experiments(ds, sections=None, trials=50):
    todo = sections or ["ablation", "objectives", "tuning", "models", "errors"]
    handlers = {
        "ablation": lambda: ablation(ds),
        "objectives": lambda: objectives(ds),
        "tuning": lambda: tuning(ds, trials),
        "models": lambda: models(ds),
        "errors": lambda: errors(ds),
    }
    unknown = set(todo) - set(handlers)
    if unknown:
        raise ValueError(f"Unknown experiment section(s): {', '.join(sorted(unknown))}")
    if trials < 1:
        raise ValueError("trials must be at least 1")
    tuned_params = None
    for section in todo:
        result = handlers[section]()
        if section == "tuning":
            tuned_params = result
    print(f"\nDone. All tables are in {OUT}/")
    return tuned_params


# ------------------------------------------------------------------ run
if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="+", choices=["ablation", "objectives", "tuning", "models", "errors"])
    ap.add_argument("--trials", type=int, default=50)
    a = ap.parse_args()
    ds = build_datasets()
    run_experiments(ds, a.only, a.trials)
