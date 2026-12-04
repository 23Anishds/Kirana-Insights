import argparse

import pandas as pd 
import numpy as np

from sklearn.model_selection import train_test_split, GridSearchCV
from sklearn.preprocessing import MinMaxScaler
from sklearn.neighbors import KNeighborsClassifier
from sklearn.metrics import accuracy_score, confusion_matrix

import matplotlib.pyplot as plt 
import seaborn as sns
from ml_preprocessing import run_preprocessing
from train import main as train_models
from experiments import run_experiments

CSV = "kirana_dataset.csv"

N_STORES = 30             # use all stores for the final model
 
TARGETS = ["target_units_next_day", "target_units_next_7d",
           "target_stockout_next_day", "target_stockout_next_3d"]
DROP = ["store_id", "product_id", "category", "date", "split", "profit",
        "is_salary_week"] + TARGETS
 
 
def load():
    df = pd.read_csv(CSV, parse_dates=["date"])
    if N_STORES:
        keep = sorted(df.store_id.unique())[:N_STORES]
        df = df[df.store_id.isin(keep)]
    return df.sort_values(["store_id", "product_id", "date"]).reset_index(drop=True)
 
 
def fill_missing(df):
    """Your data has 0 missing values, so this is a safety net for new/real data."""
    print("missing before:", int(df.isna().sum().sum()))
    grp = ["store_id", "product_id"]
    num = df.select_dtypes("number").columns.difference(TARGETS)    # never fill targets
    df[num] = df.groupby(grp)[num].ffill()                          # carry last known value forward
    df[num] = df[num].fillna(0)                                     # still empty (series start) -> 0
    df = df.dropna(subset=TARGETS)                                  # rows without an answer can't train
    print("missing after:", int(df.isna().sum().sum()))
    return df
 
 
def add_features(df):
    g = df.groupby(["store_id", "product_id"])["units_sold"]
 
    # trend and stability
    df["trend_ratio"] = df["roll7_mean"] / (df["roll28_mean"] + 0.01)       # >1 = speeding up
    df["cv28"] = df["roll28_std"] / (df["roll28_mean"] + 0.01)              # how erratic sales are
    df["sold_vs_avg"] = df["units_sold"] - df["roll7_mean"]
    df["ewm7"] = g.transform(lambda s: s.ewm(span=7, adjust=False).mean())  # recent days weigh more
 
    # stock pressure (key for stock-out prediction)
    df["cover_ratio"] = df["stock_end"] / (df["roll7_mean"] * 7 + 1)        # stock vs expected weekly demand
    df["low_stock"] = (df["stock_end"] <= df["roll7_mean"] * 2).astype(int)
 
    # calendar (cyclical so Sunday is next to Monday)
    df["dow_sin"] = np.sin(2 * np.pi * df["day_of_week"] / 7)
    df["dow_cos"] = np.cos(2 * np.pi * df["day_of_week"] / 7)
    df["pay_week"] = (df["day_of_month"] <= 7).astype(int)
 
    # days to / since the nearest festival period (same for all stores, so compute per date)
    fest = df.groupby("date")["is_festival_period"].max()
    day_no = fest.index.map(pd.Timestamp.toordinal).values.astype(int)
    f_no = day_no[fest.values == 1]
    if len(f_no):
        pos = np.searchsorted(f_no, day_no)                          # first festival day on/after each date
        nxt = np.where(pos < len(f_no), f_no[np.minimum(pos, len(f_no) - 1)] - day_no, 60)
        prv_pos = np.searchsorted(f_no, day_no, side="right") - 1    # last festival day on/before each date
        prv = np.where(prv_pos >= 0, day_no - f_no[np.maximum(prv_pos, 0)], 60)
        df["days_to_festival"] = df["date"].map(pd.Series(np.clip(nxt, 0, 60), index=fest.index))
        df["days_since_festival"] = df["date"].map(pd.Series(np.clip(prv, 0, 60), index=fest.index))
 
    # encode text columns
    df["cat"] = df["category"].astype("category").cat.codes
    df["pid"] = df["product_id"].str[1:].astype(int)
 
    # store / product average sales, learned from the TRAIN period only (no leakage)
    tr = df[df.split == "train"]
    df["store_avg"] = df["store_id"].map(tr.groupby("store_id")["units_sold"].mean())
    df["product_avg"] = df["pid"].map(tr.groupby("pid")["units_sold"].mean())
    df["store_avg"] = df["store_avg"].fillna(tr["units_sold"].mean())
    df["product_avg"] = df["product_avg"].fillna(tr["units_sold"].mean())
    return df
 
 
def make_sets(df, target="target_units_next_7d"):
    feats = [c for c in df.columns if c not in DROP]
    out = {}
    for s in ["train", "val", "test"]:
        part = df[df.split == s]
        out[s] = (part[feats], part[target])
    return out, feats
 
 
def main():
    parser = argparse.ArgumentParser(description="Build features, tune, and train the kirana models.")
    parser.add_argument("--trials", type=int, default=50, help="number of validation tuning trials")
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be at least 1")

    print("Starting feature engineering...", flush=True)
    df = add_features(fill_missing(load()))
    sets, feats = make_sets(df)
    print(f"{len(feats)} features:", feats)
    print({k: v[0].shape for k, v in sets.items()})
    df.to_csv("kirana_features.csv", index=False)
    print("saved kirana_features.csv")
    print("Starting preprocessing...", flush=True)
    datasets = run_preprocessing()
    print(f"Starting hyperparameter tuning ({args.trials} trials)...", flush=True)
    tuned_params = run_experiments(datasets, ["tuning"], args.trials)
    print("Tuning complete. Starting final model training...", flush=True)
    train_models(datasets, reg_params=tuned_params)
    print("Pipeline complete: feature engineering, preprocessing, tuning, and training finished.", flush=True)


if __name__ == "__main__":
    main()
 