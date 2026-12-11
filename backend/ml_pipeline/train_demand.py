"""
Per-user Unit-Level Demand Prediction with EDA-driven preprocessing,
SelectFromModel feature selection, RobustScaler normalization, multi-model
chronological validation, and MovingAvg Cold-Start fallback.
"""
import gc
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesRegressor, HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.feature_selection import SelectFromModel
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import RobustScaler

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.database import SessionLocal, settings
from app.models import DemandForecast, ModelMetric, Product, SalesTransaction
from ml_pipeline.preprocess import add_calendar_features, build_future_step_row


def get_user_model_dir(user_id: int) -> Path:
    d = settings.MODEL_DIR / f"user_{user_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def build_daily_panel(db, user_id: int) -> pd.DataFrame:
    """Aggregate valid daily SKU sales and engineer leakage-free lag and calendar features."""
    rows = (
        db.query(
            SalesTransaction.store_id,
            SalesTransaction.sku_id,
            SalesTransaction.tx_date,
            SalesTransaction.qty,
            SalesTransaction.unit_price,
        )
        .filter(SalesTransaction.user_id == user_id, SalesTransaction.is_cancelled == False)
        .all()
    )
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows, columns=["store_id", "sku_id", "date", "qty", "unit_price"])
    df["date"] = pd.to_datetime(df["date"])

    prod_meta = {
        p.sku_id: p.base_price
        for p in db.query(Product.sku_id, Product.base_price).filter(Product.user_id == user_id).all()
    }

    daily = (
        df.groupby(["store_id", "sku_id", "date"], as_index=False)
        .agg(qty=("qty", "sum"), unit_price=("unit_price", "mean"), tx_lines=("qty", "count"))
        .sort_values(["store_id", "sku_id", "date"])
    )

    pair_limit = 40 if os.getenv("RENDER") else 80
    pair_counts = daily.groupby(["store_id", "sku_id"]).size().reset_index(name="n")
    min_obs = 18 if len(daily) > 500 else 3
    active_pairs = pair_counts[pair_counts["n"] >= min_obs].sort_values("n", ascending=False).head(pair_limit)
    if active_pairs.empty:
        active_pairs = pair_counts.sort_values("n", ascending=False).head(pair_limit)
    daily = daily.merge(active_pairs[["store_id", "sku_id"]], on=["store_id", "sku_id"], how="inner")
    del rows, df, pair_counts, active_pairs
    gc.collect()

    # Apply gentle 95th-percentile outlier capping only when demand is strongly skewed
    if len(daily) >= 20 and float(daily["qty"].skew()) > 2.0:
        p95_map = daily.groupby("sku_id")["qty"].quantile(0.95).clip(lower=12.0).to_dict()
        daily["qty"] = [min(float(q), float(p95_map.get(s, 100.0))) for q, s in zip(daily["qty"], daily["sku_id"])]

    daily = add_calendar_features(daily, "date")
    daily["base_price"] = daily["sku_id"].map(prod_meta).fillna(daily["unit_price"])
    daily["price_ratio"] = (daily["unit_price"] / daily["base_price"].clip(lower=0.1)).clip(0.3, 3.0)
    daily["log_unit_price"] = np.log1p(daily["unit_price"].clip(lower=0.0))

    # Lag, rolling mean/std, momentum, and velocity features shifted by 1 step
    grp = daily.groupby(["store_id", "sku_id"])
    daily["days_since_prev"] = grp["date"].diff().dt.days.fillna(3.0).clip(1.0, 30.0)
    daily["lag_1"] = grp["qty"].shift(1)
    daily["lag_2"] = grp["qty"].shift(2)
    daily["lag_3"] = grp["qty"].shift(3)
    daily["lag_7"] = grp["qty"].shift(7)
    daily["lag_14"] = grp["qty"].shift(14)
    daily["rolling_mean_7"] = grp["qty"].transform(lambda s: s.shift(1).rolling(7, min_periods=1).mean())
    daily["rolling_mean_14"] = grp["qty"].transform(lambda s: s.shift(1).rolling(14, min_periods=1).mean())
    daily["rolling_mean_30"] = grp["qty"].transform(lambda s: s.shift(1).rolling(30, min_periods=1).mean())
    daily["rolling_std_7"] = grp["qty"].transform(lambda s: s.shift(1).rolling(7, min_periods=2).std()).fillna(0.0)
    daily["rolling_median_7"] = grp["qty"].transform(lambda s: s.shift(1).rolling(7, min_periods=1).median())
    daily["ewm_7"] = grp["qty"].transform(lambda s: s.shift(1).ewm(span=7, min_periods=1).mean())
    daily["ewm_14"] = grp["qty"].transform(lambda s: s.shift(1).ewm(span=14, min_periods=1).mean())
    daily["expanding_pair_mean"] = grp["qty"].transform(lambda s: s.shift(1).expanding(min_periods=1).mean())
    daily["tx_lines_lag1"] = grp["tx_lines"].shift(1).fillna(1.0)
    daily["qty_velocity"] = daily["lag_1"] / daily["days_since_prev"].clip(lower=1.0)
    daily["trend_7_30"] = daily["rolling_mean_7"] - daily["rolling_mean_30"]

    for col in (
        "lag_1", "lag_2", "lag_3", "lag_7", "lag_14",
        "rolling_mean_7", "rolling_mean_14", "rolling_mean_30",
        "rolling_median_7", "ewm_7", "ewm_14", "expanding_pair_mean",
        "qty_velocity", "trend_7_30",
    ):
        daily[col] = daily[col].fillna(daily["expanding_pair_mean"]).fillna(daily["qty"].median())
    return daily


def _attach_train_encodings(train_df: pd.DataFrame, target_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Compute historical SKU/store/weekday averages from the train split only (prevents test leakage)."""
    global_mean = float(train_df["qty"].mean())
    sku_mean_map = train_df.groupby("sku_id")["qty"].mean().to_dict()
    store_mean_map = train_df.groupby("store_id")["qty"].mean().to_dict()
    pair_mean_map = train_df.groupby(["store_id", "sku_id"])["qty"].mean().to_dict()
    dow_mean_map = train_df.groupby("day_of_week")["qty"].mean().to_dict()
    sku_dow_mean_map = train_df.groupby(["sku_id", "day_of_week"])["qty"].mean().to_dict()

    for part in (train_df, target_df):
        part["sku_train_mean"] = part["sku_id"].map(sku_mean_map).fillna(global_mean)
        part["store_train_mean"] = part["store_id"].map(store_mean_map).fillna(global_mean)
        part["pair_train_mean"] = [
            pair_mean_map.get((st, sk), sku_mean_map.get(sk, global_mean))
            for st, sk in zip(part["store_id"], part["sku_id"])
        ]
        part["dow_train_mean"] = part["day_of_week"].map(dow_mean_map).fillna(global_mean)
        part["sku_dow_train_mean"] = [
            sku_dow_mean_map.get((sk, dw), sm)
            for sk, dw, sm in zip(part["sku_id"], part["day_of_week"], part["sku_train_mean"])
        ]

    encodings = {
        "global_mean": global_mean,
        "sku_mean_map": sku_mean_map,
        "store_mean_map": store_mean_map,
        "pair_mean_map": pair_mean_map,
        "dow_mean_map": dow_mean_map,
        "sku_dow_mean_map": sku_dow_mean_map,
    }
    return train_df, target_df, encodings


def _candidate_models() -> list[tuple[str, object]]:
    is_cloud_free = bool(os.getenv("RENDER"))
    jobs = 1 if is_cloud_free else 4
    trees = 45 if is_cloud_free else 180
    depth = 8 if is_cloud_free else 12
    return [
        (
            "RandomForestRegressor",
            RandomForestRegressor(
                n_estimators=trees, max_depth=depth, min_samples_leaf=5, max_features=0.7, n_jobs=jobs, random_state=42
            ),
        ),
        (
            "ExtraTreesRegressor",
            ExtraTreesRegressor(
                n_estimators=trees, max_depth=min(depth, 10), min_samples_leaf=8, max_features=0.75, n_jobs=jobs, random_state=42
            ),
        ),
        (
            "HistGradientBoostingRegressor",
            HistGradientBoostingRegressor(
                max_iter=90 if is_cloud_free else 200,
                max_depth=5,
                learning_rate=0.05,
                min_samples_leaf=20,
                l2_regularization=2.0,
                random_state=42,
            ),
        ),
        (
            "Ridge (RobustScaler)",
            make_pipeline(RobustScaler(), Ridge(alpha=5.0)),
        ),
    ]


def train_demand_models(user_id: int = 1) -> dict:
    db = SessionLocal()
    model_dir = get_user_model_dir(user_id)
    try:
        panel = build_daily_panel(db, user_id)
        db.query(ModelMetric).filter(
            ModelMetric.user_id == user_id,
            ModelMetric.module_name == "demand_forecasting",
        ).delete(synchronize_session=False)
        db.query(DemandForecast).filter(DemandForecast.user_id == user_id).delete(synchronize_session=False)

        if panel.empty:
            db.commit()
            return {"status": "empty", "message": "No sales transactions uploaded yet."}

        # Cold-start moving average when store history has < 40 points or < 8 days
        if len(panel) < 40 or panel["date"].nunique() < 8:
            max_date = panel["date"].max().date()
            forecast_rows = []
            for (st_id, sku_id), grp_df in panel.groupby(["store_id", "sku_id"]):
                avg_q = round(max(1.0, float(grp_df["qty"].tail(7).mean())), 2)
                spread = max(1.0, round(avg_q * 0.25, 2))
                for step in range(1, 15):
                    forecast_rows.append(
                        {
                            "user_id": user_id,
                            "sku_id": int(sku_id),
                            "store_id": int(st_id),
                            "forecast_date": max_date + timedelta(days=step),
                            "predicted_qty": avg_q,
                            "lower_bound": round(max(0.0, avg_q - spread), 2),
                            "upper_bound": round(avg_q + spread, 2),
                            "model_used": "MovingAvg-ColdStart",
                        }
                    )
            if forecast_rows:
                db.execute(DemandForecast.__table__.insert(), forecast_rows)
            db.add(
                ModelMetric(
                    user_id=user_id,
                    module_name="demand_forecasting",
                    model_name="MovingAvg (Cold-Start Baseline)",
                    metric_name="Daily Points",
                    metric_value=float(len(panel)),
                    details_json=json.dumps({"note": "Upload/record >= 40 daily SKU points to activate full ML model selection"}),
                )
            )
            db.commit()
            return {"status": "cold_start", "rows": len(panel), "forecasts": len(forecast_rows)}

        candidate_cols = [
            "unit_price", "log_unit_price", "price_ratio", "days_since_prev",
            "day_of_week", "is_weekend", "dow_sin", "dow_cos", "month_sin", "month_cos",
            "week_of_year", "is_month_start", "is_month_end",
            "lag_1", "lag_2", "lag_3", "lag_7", "lag_14",
            "rolling_mean_7", "rolling_mean_14", "rolling_mean_30",
            "rolling_std_7", "rolling_median_7", "ewm_7", "ewm_14",
            "expanding_pair_mean", "tx_lines_lag1", "qty_velocity", "trend_7_30",
            "sku_train_mean", "store_train_mean", "pair_train_mean", "dow_train_mean", "sku_dow_train_mean",
        ]

        # Strict chronological 80/20 split (train/val vs unseen future test)
        cutoff = panel["date"].quantile(0.80)
        train_df = panel[panel["date"] <= cutoff].copy()
        test_df = panel[panel["date"] > cutoff].copy()
        if test_df.empty or train_df.empty:
            split_idx = max(1, int(len(panel) * 0.8))
            train_df = panel.iloc[:split_idx].copy()
            test_df = panel.iloc[split_idx:].copy()

        train_df, test_df, encodings = _attach_train_encodings(train_df, test_df)

        # Feature selection using SelectFromModel on the training split only
        y_train_raw = train_df["qty"].values
        y_test_raw = test_df["qty"].values
        thresh = "0.35*mean" if float(train_df["qty"].skew()) > 1.5 else "0.2*mean"

        is_cloud_free = bool(os.getenv("RENDER"))
        selector_jobs = 1 if is_cloud_free else 4
        selector_trees = 35 if is_cloud_free else 80
        selector_rf = RandomForestRegressor(n_estimators=selector_trees, max_depth=8, min_samples_leaf=4, n_jobs=selector_jobs, random_state=42)
        selector_rf.fit(train_df[candidate_cols], y_train_raw)
        sfm = SelectFromModel(selector_rf, threshold=thresh, prefit=True)
        feature_cols = [c for c, keep in zip(candidate_cols, sfm.get_support()) if keep]
        if len(feature_cols) < 5:
            ranked = sorted(zip(candidate_cols, selector_rf.feature_importances_), key=lambda x: x[1], reverse=True)
            feature_cols = [c for c, _ in ranked[:8]]
        sel_map = dict(zip(candidate_cols, selector_rf.feature_importances_))
        del selector_rf, sfm
        gc.collect()

        # Compare candidate models on an internal 80/20 chronological validation split of train_df
        val_cut = train_df["date"].quantile(0.80)
        sub_tr = train_df[train_df["date"] <= val_cut]
        sub_va = train_df[train_df["date"] > val_cut]
        if sub_tr.empty or sub_va.empty:
            sp = max(1, int(len(train_df) * 0.8))
            sub_tr, sub_va = train_df.iloc[:sp], train_df.iloc[sp:]

        best_name = "RandomForestRegressor"
        best_val_rmse = float("inf")
        val_comparison = []
        for name, mdl in _candidate_models():
            mdl.fit(sub_tr[feature_cols], sub_tr["qty"].values)
            va_pred = np.clip(mdl.predict(sub_va[feature_cols]), 0.0, None)
            va_rmse = float(np.sqrt(mean_squared_error(sub_va["qty"].values, va_pred)))
            va_r2 = float(r2_score(sub_va["qty"].values, va_pred)) if len(sub_va) > 1 else 0.0
            val_comparison.append({"model": name, "val_rmse": round(va_rmse, 2), "val_r2": round(va_r2, 4)})
            if va_rmse < best_val_rmse:
                best_val_rmse = va_rmse
                best_name = name
            del mdl, va_pred
        del sub_tr, sub_va
        gc.collect()

        # Refit winning model on the full training split and evaluate on unseen holdout test_df
        winning_model = dict(_candidate_models())[best_name]
        winning_model.fit(train_df[feature_cols], y_train_raw)

        preds = np.clip(winning_model.predict(test_df[feature_cols]), 0.0, None)
        mae = float(mean_absolute_error(y_test_raw, preds))
        rmse = float(np.sqrt(mean_squared_error(y_test_raw, preds)))
        r2 = float(r2_score(y_test_raw, preds)) if len(y_test_raw) > 1 else 0.0

        # Extract feature importances (from winning tree ensemble, or selector RF fallback for HistGBR/Ridge)
        if hasattr(winning_model, "feature_importances_"):
            importances = winning_model.feature_importances_
        else:
            importances = np.array([sel_map[c] for c in feature_cols], dtype=float)
            importances = importances / max(float(importances.sum()), 1e-9)

        feat_imp = sorted(
            [{"feature": col, "importance": round(float(imp), 4)} for col, imp in zip(feature_cols, importances)],
            key=lambda x: x["importance"],
            reverse=True,
        )

        test_eval_df = test_df[["sku_id", "date", "qty"]].copy()
        test_eval_df["predicted_qty"] = np.round(preds, 2)
        daily_eval = (
            test_eval_df.groupby("date", as_index=False)
            .agg(actual_qty=("qty", "sum"), predicted_qty=("predicted_qty", "sum"))
            .sort_values("date")
        )
        overall_eval = [
            {"date": d.strftime("%Y-%m-%d"), "actual_qty": round(float(a), 1), "predicted_qty": round(float(p), 1)}
            for d, a, p in zip(daily_eval["date"], daily_eval["actual_qty"], daily_eval["predicted_qty"])
        ]
        per_sku_eval = {}
        for sid, g in test_eval_df.groupby("sku_id"):
            g_agg = g.groupby("date", as_index=False).agg(actual_qty=("qty", "sum"), predicted_qty=("predicted_qty", "sum")).sort_values("date")
            per_sku_eval[int(sid)] = [
                {"date": d.strftime("%Y-%m-%d"), "actual_qty": round(float(a), 1), "predicted_qty": round(float(p), 1)}
                for d, a, p in zip(g_agg["date"], g_agg["actual_qty"], g_agg["predicted_qty"])
            ]

        artifact = {
            "model": winning_model,
            "model_name": f"{best_name} (Scikit-learn)",
            "use_log_target": False,
            "encodings": encodings,
            "sku_mean_map": encodings["sku_mean_map"],
            "global_mean": encodings["global_mean"],
            "feature_cols": feature_cols,
            "feature_importance": feat_imp,
            "metrics": {
                "MAE": round(mae, 2),
                "RMSE": round(rmse, 2),
                "R2": round(r2, 4),
                "test_samples": int(len(test_df)),
                "selected_features": len(feature_cols),
                "total_candidates": len(candidate_cols),
            },
            "model_comparison": val_comparison,
            "overall_eval": overall_eval,
            "per_sku_eval": per_sku_eval,
        }
        joblib.dump(artifact, model_dir / "demand_ml.joblib", compress=3)
        if user_id == 1:
            joblib.dump(artifact, settings.MODEL_DIR / "demand_ml.joblib", compress=3)
        del artifact, train_df, test_df, test_eval_df, daily_eval
        gc.collect()

        db.add(
            ModelMetric(
                user_id=user_id,
                module_name="demand_forecasting",
                model_name=f"{best_name} (Scikit-learn)",
                metric_name="R2 Score",
                metric_value=round(r2, 4),
                details_json=json.dumps(
                    {
                        "RMSE": round(rmse, 2),
                        "MAE": round(mae, 2),
                        "R2": round(r2, 4),
                        "test_samples": int(test_df.shape[0]) if "test_df" in locals() else 0,
                        "selected_features": len(feature_cols),
                        "top_features": feat_imp[:7],
                    }
                ),
            )
        )

        # Generate 14-day future horizon per active store-SKU pair
        max_date = panel["date"].max().date()
        forecast_rows = []
        for (st_id, sku_id), grp_df in panel.groupby(["store_id", "sku_id"]):
            tail = grp_df.tail(30).copy()
            hist_qty = list(tail["qty"].values.astype(float))
            last_price = float(tail["unit_price"].iloc[-1])
            base_p = float(tail["base_price"].iloc[-1])
            tx_lag = float(tail["tx_lines"].iloc[-1])
            for step in range(1, 15):
                f_date = max_date + timedelta(days=step)
                row_feat = build_future_step_row(
                    store_id=int(st_id),
                    sku_id=int(sku_id),
                    f_date=f_date,
                    unit_price=last_price,
                    base_price=base_p,
                    hist_qty=hist_qty,
                    tx_lines_lag1=tx_lag,
                    encodings=encodings,
                )
                pred = round(max(0.5, float(winning_model.predict(row_feat[feature_cols])[0])), 2)
                spread = max(1.0, round(mae * 1.25, 2))
                forecast_rows.append(
                    {
                        "user_id": user_id,
                        "sku_id": int(sku_id),
                        "store_id": int(st_id),
                        "forecast_date": f_date,
                        "predicted_qty": pred,
                        "lower_bound": round(max(0.0, pred - spread), 2),
                        "upper_bound": round(pred + spread, 2),
                        "model_used": best_name,
                    }
                )
                hist_qty.append(pred)

        db.execute(DemandForecast.__table__.insert(), forecast_rows)
        del winning_model, panel, forecast_rows
        gc.collect()
        db.commit()
        return {"status": "trained", "model": best_name, "r2": round(r2, 4), "rmse": round(rmse, 2), "mae": round(mae, 2)}
    finally:
        db.close()


if __name__ == "__main__":
    train_demand_models(user_id=1)
