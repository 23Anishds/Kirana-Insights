"""Train the kirana models with LightGBM.
  1) 7-day sales forecast (+ a low/high range)      2) stock-out-in-3-days classifier
Run:  python train.py        Needs: kirana_features.csv, ml_preprocessing.py   (pip install lightgbm)
Dashboard use:  from train import predict_latest ;  table = predict_latest()
"""
import json
import os
import numpy as np
import pandas as pd
import joblib
from sklearn.metrics import average_precision_score, roc_auc_score

from ml_preprocessing import (ARTIFACTS, FEATURES_CSV, TARGET_CLF, TARGET_REG,
                              build_datasets, latest_rows, make_preprocessor)

try:
    import lightgbm as lgb
    HAVE_LGB = True
except ImportError:      # lets you test the pipeline anywhere; install lightgbm for the real thing
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
    HAVE_LGB = False
    print("!! LightGBM not installed -> using a scikit-learn fallback. Run: pip install lightgbm\n")

SEED = 42
OBJECTIVE = "poisson"          # sales are counts (0,1,2,...), so Poisson fits well; "regression" also works
Q_LOW, Q_HIGH = 0.1, 0.9       # the forecast range (80% of real values should fall inside)
BEST_PARAMS = dict(num_leaves=31, min_child_samples=200, colsample_bytree=1.0,
                   subsample=0.8, reg_lambda=1, learning_rate=0.05)


# ---------------------------------------------------------------- model helpers
def _lgb_params(objective, alpha=None, n_estimators=3000, params=None):
    p = dict(objective=objective, n_estimators=n_estimators, learning_rate=0.05, num_leaves=31,
             min_child_samples=30, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
             reg_lambda=1.0, random_state=SEED, verbose=-1)
    p.update(BEST_PARAMS)
    p.update(params or {})
    if objective == "quantile":
        p["alpha"] = alpha
    return p


def fit_regressor(Xtr, ytr, Xva, yva, objective=OBJECTIVE, alpha=None, params=None):
    """Train with early stopping on the validation set. Returns (model, best_number_of_trees)."""
    if HAVE_LGB:
        m = lgb.LGBMRegressor(**_lgb_params(objective, alpha, params=params))
        kw = dict(eval_set=[(Xva, yva)], callbacks=[lgb.early_stopping(50, verbose=False)])
        if objective != "quantile":
            kw["eval_metric"] = "l1"
        m.fit(Xtr, ytr, **kw)
        return m, int(m.best_iteration_ or m.n_estimators)
    loss = {"poisson": "poisson", "regression": "squared_error", "quantile": "quantile"}[objective]
    fallback_params = {
        "max_leaf_nodes": (params or {}).get("num_leaves", 31),
        "min_samples_leaf": (params or {}).get("min_child_samples", 20),
        "l2_regularization": (params or {}).get("reg_lambda", 0.0),
        "learning_rate": (params or {}).get("learning_rate", 0.08),
    }
    m = HistGradientBoostingRegressor(loss=loss, quantile=alpha if loss == "quantile" else None,
                                      max_iter=500, early_stopping=True, n_iter_no_change=20,
                                      random_state=SEED, **fallback_params).fit(Xtr, ytr)
    return m, int(m.n_iter_)


def refit_regressor(X, y, n_trees, objective=OBJECTIVE, alpha=None, params=None):
    if HAVE_LGB:
        return lgb.LGBMRegressor(
            **_lgb_params(objective, alpha, max(n_trees, 50), params)
        ).fit(X, y)
    loss = {"poisson": "poisson", "regression": "squared_error", "quantile": "quantile"}[objective]
    fallback_params = {
        "max_leaf_nodes": (params or {}).get("num_leaves", 31),
        "min_samples_leaf": (params or {}).get("min_child_samples", 20),
        "l2_regularization": (params or {}).get("reg_lambda", 0.0),
        "learning_rate": (params or {}).get("learning_rate", 0.08),
    }
    return HistGradientBoostingRegressor(loss=loss, quantile=alpha if loss == "quantile" else None,
                                         max_iter=max(n_trees, 50), early_stopping=False,
                                         random_state=SEED, **fallback_params).fit(X, y)


def fit_classifier(Xtr, ytr, Xva, yva):
    if HAVE_LGB:
        m = lgb.LGBMClassifier(**{**_lgb_params("binary"), "objective": "binary"})
        m.fit(Xtr, ytr, eval_set=[(Xva, yva)], eval_metric="auc",
              callbacks=[lgb.early_stopping(50, verbose=False)])
        return m, int(m.best_iteration_ or m.n_estimators)
    m = HistGradientBoostingClassifier(max_iter=500, learning_rate=0.08, early_stopping=True,
                                       n_iter_no_change=20, random_state=SEED).fit(Xtr, ytr)
    return m, int(m.n_iter_)


def refit_classifier(X, y, n_trees):
    if HAVE_LGB:
        return lgb.LGBMClassifier(**{**_lgb_params("binary", n_estimators=max(n_trees, 50)), "objective": "binary"}).fit(X, y)
    return HistGradientBoostingClassifier(max_iter=max(n_trees, 50), learning_rate=0.08,
                                          early_stopping=False, random_state=SEED).fit(X, y)


def predict_units(m, X):
    return np.clip(m.predict(X), 0, None)


def predict_prob(m, X):
    return m.predict_proba(X)[:, 1]


# ---------------------------------------------------------------- metrics
def mae(a, b): return float(np.mean(np.abs(np.asarray(a) - np.asarray(b))))
def rmse(a, b): return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))
def wape(a, b): return float(np.abs(np.asarray(a) - np.asarray(b)).sum() / max(np.asarray(a).sum(), 1e-9))


def best_threshold(y, p):
    """Pick the probability cut-off that gives the best F1 on the validation set."""
    best_t, best_f = 0.5, -1
    for t in np.arange(0.05, 0.95, 0.01):
        pred = p >= t
        tp = (pred & (y == 1)).sum(); fp = (pred & (y == 0)).sum(); fn = (~pred & (y == 1)).sum()
        f = 2 * tp / max(2 * tp + fp + fn, 1)
        if f > best_f:
            best_t, best_f = float(t), f
    return round(best_t, 2)


def prf(y, pred):
    y = np.asarray(y); pred = np.asarray(pred)
    tp = ((pred == 1) & (y == 1)).sum(); fp = ((pred == 1) & (y == 0)).sum(); fn = ((pred == 0) & (y == 1)).sum()
    p = tp / max(tp + fp, 1); r = tp / max(tp + fn, 1)
    return float(p), float(r), float(2 * p * r / max(p + r, 1e-9))


def feature_importance(m, X, y, features):
    if HAVE_LGB:
        imp = m.booster_.feature_importance(importance_type="gain")
    else:
        from sklearn.inspection import permutation_importance
        idx = np.random.RandomState(0).choice(len(X), min(3000, len(X)), replace=False)
        imp = permutation_importance(m, X.iloc[idx], y.iloc[idx], n_repeats=3, random_state=0).importances_mean
    out = pd.DataFrame({"feature": features, "importance": imp}).sort_values("importance", ascending=False)
    out["importance"] = out["importance"] / out["importance"].sum()
    return out


# ---------------------------------------------------------------- main training run
def main(ds=None, reg_params=None):
    os.makedirs(ARTIFACTS, exist_ok=True)
    if ds is None:
        ds = build_datasets()
    feats = ds["features"]
    pre = make_preprocessor("tree", feats).fit(ds["X"]["train"])          # fit on TRAIN only
    X = {s: pre.transform(ds["X"][s]) for s in ["train", "val", "test"]}
    yr, yc = ds["y_reg"], ds["y_clf"]
    metrics = {
        "lightgbm": HAVE_LGB,
        "objective": OBJECTIVE,
        "n_stores": int(ds["meta"]["train"]["store_id"].nunique()),
        "reg_params": BEST_PARAMS.copy() if HAVE_LGB else (reg_params or {}),
    }

    # ---- 1. 7-day sales forecast -------------------------------------------------
    if reg_params:
        print(f"Using tuned regression parameters: {reg_params}")
    reg, n_reg = fit_regressor(X["train"], yr["train"], X["val"], yr["val"], params=reg_params)
    rows = []
    for s in ["val", "test"]:
        y = yr[s]; raw = ds["X"][s]
        cands = {"Baseline: last 7-day avg x 7": raw["roll7_mean"] * 7,
                 "Baseline: last 28-day avg x 7": raw["roll28_mean"] * 7,
                 "LightGBM model": predict_units(reg, X[s])}
        for name, p in cands.items():
            rows.append(dict(split=s, method=name, MAE=mae(y, p), RMSE=rmse(y, p), WAPE=wape(y, p)))
    reg_table = pd.DataFrame(rows).round(3)
    print("\n=== 7-DAY SALES FORECAST (lower is better) ===")
    print(reg_table.to_string(index=False))
    metrics["forecast"] = reg_table.to_dict("records")

    # forecast range (quantile models)
    lo_m, n_lo = fit_regressor(
        X["train"], yr["train"], X["val"], yr["val"], "quantile", Q_LOW, reg_params
    )
    hi_m, n_hi = fit_regressor(
        X["train"], yr["train"], X["val"], yr["val"], "quantile", Q_HIGH, reg_params
    )
    pt = predict_units(reg, X["test"])
    lo = np.minimum(predict_units(lo_m, X["test"]), pt); hi = np.maximum(predict_units(hi_m, X["test"]), pt)
    cover = float(((yr["test"] >= lo) & (yr["test"] <= hi)).mean())
    print(f"\nForecast range {int(Q_LOW*100)}-{int(Q_HIGH*100)}%: real value inside the range {cover:.1%} of the time (target about 80%)")
    metrics["range_coverage_test"] = round(cover, 3)

    # per product: where does the model help or hurt?
    meta = ds["meta"]["test"].copy()
    meta["y"], meta["model"], meta["base"] = yr["test"].values, pt, (ds["X"]["test"]["roll7_mean"] * 7).values
    meta["err_model"], meta["err_base"] = (meta.y - meta.model).abs(), (meta.y - meta.base).abs()
    per = (meta.groupby(["category", "product_id"])[["err_model", "err_base"]].mean().reset_index()
               .rename(columns={"err_model": "MAE_model", "err_base": "MAE_baseline"}))
    per["improvement_%"] = ((per.MAE_baseline - per.MAE_model) / per.MAE_baseline * 100).round(1)
    per.round(3).to_csv(f"{ARTIFACTS}/per_product_error.csv", index=False)
    print(f"Model beats the baseline on {(per['improvement_%'] > 0).sum()} of {len(per)} products (details: artifacts/per_product_error.csv)")

    # ---- 2. stock-out in the next 3 days -----------------------------------------
    clf, n_clf = fit_classifier(X["train"], yc["train"], X["val"], yc["val"])
    thr = best_threshold(yc["val"].values, predict_prob(clf, X["val"]))
    pc = predict_prob(clf, X["test"]); yt = yc["test"].values
    rule = (ds["X"]["test"]["days_of_cover"] < 2).astype(int).values
    p1, r1, f1 = prf(yt, (pc >= thr).astype(int)); p0, r0, f0 = prf(yt, rule)
    clf_table = pd.DataFrame([
        dict(method="Rule: days_of_cover < 2", AUC=roc_auc_score(yt, -ds["X"]["test"]["days_of_cover"]),
             precision=p0, recall=r0, F1=f0),
        dict(method=f"LightGBM (threshold {thr})", AUC=roc_auc_score(yt, pc), precision=p1, recall=r1, F1=f1)]).round(3)
    print("\n=== STOCK-OUT IN NEXT 3 DAYS (test) ===")
    print(clf_table.to_string(index=False))
    print(f"PR-AUC {average_precision_score(yt, pc):.3f} (random guessing = {yt.mean():.3f})")
    metrics["stockout"] = clf_table.to_dict("records"); metrics["stockout_threshold"] = thr

    # ---- 3. what did the model learn? ---------------------------------------------
    imp = feature_importance(reg, X["val"], yr["val"], feats)
    imp.to_csv(f"{ARTIFACTS}/feature_importance.csv", index=False)
    print("\nTop 10 features for the forecast:"); print(imp.head(10).round(3).to_string(index=False))
    try:
        import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
        top = imp.head(15).iloc[::-1]
        plt.figure(figsize=(7, 5)); plt.barh(top.feature, top.importance); plt.title("What drives the 7-day forecast")
        plt.tight_layout(); plt.savefig(f"{ARTIFACTS}/feature_importance.png", dpi=130); plt.close()
    except Exception:
        pass

    # ---- 4. final models: retrain on train + val, then save ------------------------
    Xall = pd.concat([ds["X"]["train"], ds["X"]["val"]], ignore_index=True)
    pre_final = make_preprocessor("tree", feats).fit(Xall)
    XA = pre_final.transform(Xall)
    yra = pd.concat([yr["train"], yr["val"]], ignore_index=True)
    yca = pd.concat([yc["train"], yc["val"]], ignore_index=True)
    joblib.dump({"reg": refit_regressor(XA, yra, n_reg, params=reg_params),
                 "low": refit_regressor(XA, yra, n_lo, "quantile", Q_LOW, reg_params),
                 "high": refit_regressor(XA, yra, n_hi, "quantile", Q_HIGH, reg_params),
                 "clf": refit_classifier(XA, yca, n_clf),
                 "pre": pre_final, "features": feats, "threshold": thr}, f"{ARTIFACTS}/models.joblib")
    json.dump(metrics, open(f"{ARTIFACTS}/metrics.json", "w"), indent=2, default=float)
    print(f"\nSaved: {ARTIFACTS}/models.joblib, metrics.json, per_product_error.csv, feature_importance.csv/.png")

    table = predict_latest()
    table.to_csv(f"{ARTIFACTS}/latest_predictions.csv", index=False)
    print("\n=== TODAY'S ADVICE (highest stock-out risk) ===")
    print(table.sort_values("stockout_prob", ascending=False).head(8).to_string(index=False))


# ---------------------------------------------------------------- used by the dashboard
def predict_latest(df=None, store_id=None):
    """Advice for every store-product from its most recent row. Returns a DataFrame."""
    bundle = joblib.load(f"{ARTIFACTS}/models.joblib")
    if df is None:
        df = pd.read_csv(FEATURES_CSV, parse_dates=["date"])
    last = latest_rows(df)
    if store_id:
        last = last[last.store_id == store_id]
    X = bundle["pre"].transform(last[bundle["features"]])
    pt = predict_units(bundle["reg"], X)
    lo = np.minimum(predict_units(bundle["low"], X), pt)
    hi = np.maximum(predict_units(bundle["high"], X), pt)
    prob = predict_prob(bundle["clf"], X)
    out = last[["store_id", "product_id", "category", "date", "stock_end"]].copy()
    out["pred_units_7d"], out["low_7d"], out["high_7d"] = pt.round(1), lo.round(1), hi.round(1)
    out["stockout_prob"] = prob.round(3)
    out["stockout_alert"] = (prob >= bundle["threshold"]).astype(int)
    out["reorder_qty"] = np.ceil(np.maximum(hi - out["stock_end"].values, 0)).astype(int)   # cover the high estimate
    return out.reset_index(drop=True)


if __name__ == "__main__":
    main()
