"""Features, targets and preprocessing for the kirana models.
Run main.py to build features, preprocess the data, and train the models.
Other files import from here:  from ml_preprocessing import build_datasets, make_preprocessor
"""
import json
import os
import numpy as np
import pandas as pd
import joblib
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

FEATURES_CSV = "kirana_features.csv"      # made by feature_engineering.py
ARTIFACTS = "artifacts"

# ---- targets (the answers we predict) ----
TARGET_REG = "target_units_next_7d"       # how many units will sell in the next 7 days
TARGET_CLF = "target_stockout_next_3d"    # will this product hit zero stock in the next 3 days (0/1)
ALL_TARGETS = ["target_units_next_day", "target_units_next_7d",
               "target_stockout_next_day", "target_stockout_next_3d"]

# ---- columns that are NOT model inputs ----
NOT_FEATURES = ["store_id", "product_id", "category", "date", "split", "profit", "is_salary_week"] + ALL_TARGETS

# ---- column types ----
CATEGORICAL = ["cat", "pid"]                                                    # codes, not quantities
BINARY = ["is_weekend", "is_festival_period", "stockout_flag", "low_stock", "pay_week"]
HEAVY_TAIL = ["days_of_cover", "cover_ratio", "sold_vs_avg", "cv28", "trend_ratio",
              "roll28_std", "stock_start", "stock_end", "inferred_restock_qty"]  # a few extreme values


class TailClipper(BaseEstimator, TransformerMixin):
    """Caps extreme values at the 99.9th percentile of the TRAIN data (so one huge value can't distort a model)."""
    def __init__(self, columns=None, q=0.999):
        self.columns, self.q = columns, q

    def fit(self, X, y=None):
        cols = [c for c in (self.columns or []) if c in X.columns]
        self.upper_ = X[cols].quantile(self.q).to_dict()
        return self

    def transform(self, X):
        X = X.copy()
        for c, u in self.upper_.items():
            X[c] = X[c].clip(upper=u)
        return X


def get_feature_list(df):
    return [c for c in df.columns if c not in NOT_FEATURES]


def make_preprocessor(kind, features):
    """kind='tree'   -> LightGBM / gradient boosting / random forest (only clips extremes; no scaling needed)
       kind='linear' -> Ridge / logistic regression (clip + scale numbers + one-hot the category codes)"""
    clip = TailClipper(columns=[c for c in HEAVY_TAIL if c in features])
    if kind == "tree":
        return Pipeline([("clip", clip)])
    numeric = [c for c in features if c not in CATEGORICAL + BINARY]
    ct = ColumnTransformer([
        ("num", StandardScaler(), numeric),
        ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL),
        ("bin", "passthrough", [c for c in BINARY if c in features]),
    ])
    return Pipeline([("clip", clip), ("ct", ct)])


def validate(ds):
    feats = ds["features"]
    assert not set(feats) & set(ALL_TARGETS), "A target column leaked into the features!"
    for s in ["train", "val", "test"]:
        X = ds["X"][s]
        assert not X.isna().any().any(), f"NaN found in {s}"
        assert np.isfinite(X.select_dtypes("number").values).all(), f"inf found in {s}"
    d = ds["meta"]
    assert d["train"].date.max() < d["val"].date.min() <= d["val"].date.max() < d["test"].date.min(), \
        "Splits must be in time order: train < val < test"
    print("validation passed: no target leakage, no NaN/inf, splits are in time order")


def build_datasets(path=FEATURES_CSV):
    df = pd.read_csv(path, parse_dates=["date"])
    feats = get_feature_list(df)
    ds = {"features": feats, "X": {}, "y_reg": {}, "y_clf": {}, "meta": {}}
    for s in ["train", "val", "test"]:
        part = df[df.split == s]
        ds["X"][s] = part[feats].reset_index(drop=True)
        ds["y_reg"][s] = part[TARGET_REG].reset_index(drop=True)
        ds["y_clf"][s] = part[TARGET_CLF].reset_index(drop=True)
        ds["meta"][s] = part[["store_id", "product_id", "category", "date"]].reset_index(drop=True)
    pos = ds["y_clf"]["train"].mean()
    ds["clf_pos_weight"] = float((1 - pos) / pos)          # ~10: stock-outs are rare, so weight them up
    validate(ds)
    return ds


def latest_rows(df):
    """For the dashboard: the most recent row of every store-product, used to predict 'from today'."""
    return df.sort_values("date").groupby(["store_id", "product_id"], as_index=False).tail(1)


def save_artifacts(ds, pre_tree, pre_linear):
    os.makedirs(ARTIFACTS, exist_ok=True)
    json.dump({"features": ds["features"], "categorical": CATEGORICAL, "binary": BINARY,
               "target_reg": TARGET_REG, "target_clf": TARGET_CLF}, open(f"{ARTIFACTS}/feature_config.json", "w"), indent=2)
    joblib.dump(pre_tree, f"{ARTIFACTS}/preprocessor_tree.joblib")
    joblib.dump(pre_linear, f"{ARTIFACTS}/preprocessor_linear.joblib")


def run_preprocessing(features_path=FEATURES_CSV):
    ds = build_datasets(features_path)
    feats = ds["features"]
    pre_tree = make_preprocessor("tree", feats).fit(ds["X"]["train"])          # fit on TRAIN only
    pre_linear = make_preprocessor("linear", feats).fit(ds["X"]["train"])
    save_artifacts(ds, pre_tree, pre_linear)

    print(f"\n{len(feats)} features | rows: " + ", ".join(f"{s}={len(ds['X'][s]):,}" for s in ['train', 'val', 'test']))
    print(f"targets: regression={TARGET_REG} | classification={TARGET_CLF}")
    print(f"stock-out rate (train): {ds['y_clf']['train'].mean():.3f} -> pos_weight {ds['clf_pos_weight']:.1f}")
    print("saved: artifacts/feature_config.json, preprocessor_tree.joblib, preprocessor_linear.joblib")

    # quick sanity check: a simple linear model through the linear preprocessor
    from sklearn.linear_model import Ridge
    Xtr, Xva = pre_linear.transform(ds["X"]["train"]), pre_linear.transform(ds["X"]["val"])
    m = Ridge(alpha=1.0).fit(Xtr, ds["y_reg"]["train"])
    mae = np.mean(np.abs(ds["y_reg"]["val"] - np.clip(m.predict(Xva), 0, None)))
    base = np.mean(np.abs(ds["y_reg"]["val"] - ds["X"]["val"]["roll7_mean"] * 7))
    print(f"sanity check (val MAE, 7-day units): baseline {base:.3f} | Ridge {mae:.3f}")
    return ds


if __name__ == "__main__":
    run_preprocessing()
