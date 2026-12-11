"""
Per-user Simplified Store Operations & Loss Prevention Anomaly Detection (IsolationForest)
with safe Cold-Start fallback for small stores.
"""
import gc
import json
import os
import sys
from pathlib import Path

import joblib
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import RobustScaler

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.database import SessionLocal, settings
from app.models import InventorySnapshot, ModelMetric, OperationsAlert, Product, SalesTransaction, Store


def train_anomaly_models(user_id: int = 1) -> dict:
    db = SessionLocal()
    model_dir = settings.MODEL_DIR / f"user_{user_id}"
    model_dir.mkdir(parents=True, exist_ok=True)
    try:
        rows = (
            db.query(SalesTransaction.store_id, SalesTransaction.tx_date, SalesTransaction.qty, SalesTransaction.total_amount, SalesTransaction.is_cancelled)
            .filter(SalesTransaction.user_id == user_id)
            .all()
        )
        db.query(OperationsAlert).filter(OperationsAlert.user_id == user_id).delete(synchronize_session=False)
        db.query(ModelMetric).filter(ModelMetric.user_id == user_id, ModelMetric.module_name == "loss_prevention").delete(synchronize_session=False)

        stores_map = {s.store_id: s.name for s in db.query(Store).filter(Store.user_id == user_id).all()}
        alerts = []
        pos_anomalies = 0
        daily_ops = None

        if rows:
            df = pd.DataFrame(rows, columns=["store_id", "tx_date", "qty", "total_amount", "is_cancelled"])
            del rows
            daily_ops = df.groupby(["store_id", "tx_date"], as_index=False).agg(
                total_lines=("qty", "count"),
                void_lines=("is_cancelled", "sum"),
                gross_revenue=("total_amount", "sum"),
            )
            del df
            daily_ops["void_rate"] = daily_ops["void_lines"] / daily_ops["total_lines"].clip(lower=1)

            # Flag unusual store-days by transaction volume and void/return rate
            if len(daily_ops) >= 8:
                feat_cols = ["total_lines", "void_lines", "void_rate"]
                scaler = RobustScaler()
                X_scaled = scaler.fit_transform(daily_ops[feat_cols].fillna(0.0))

                n_est = 60 if os.getenv("RENDER") else 100
                iso = IsolationForest(contamination=0.05 if len(daily_ops) < 100 else 0.03, n_estimators=n_est, random_state=42)
                iso_pred = iso.fit_predict(X_scaled)
                raw_scores = -iso.decision_function(X_scaled)
                norm_scores = (raw_scores - raw_scores.min()) / max(raw_scores.max() - raw_scores.min(), 1e-6)

                daily_ops["iso_anomaly"] = (iso_pred == -1)
                daily_ops["anomaly_score"] = norm_scores

                anomalous_days = daily_ops[daily_ops["iso_anomaly"]].sort_values("anomaly_score", ascending=False).head(12)
                pos_anomalies = len(anomalous_days)
                for _, r in anomalous_days.iterrows():
                    score = round(float(r["anomaly_score"]), 3)
                    sev = "high" if score >= 0.65 else "medium"
                    a_type = "void_spike" if r["void_rate"] > 0.08 else "pos_anomaly"
                    alerts.append(
                        OperationsAlert(
                            user_id=user_id,
                            store_id=int(r["store_id"]),
                            sku_id=None,
                            alert_date=r["tx_date"],
                            alert_type=a_type,
                            severity=sev,
                            anomaly_score=score,
                            description=f"{stores_map.get(int(r['store_id']), 'Store')}: Void rate {r['void_rate']*100:.1f}% ({int(r['void_lines'])} voids / {int(r['total_lines'])} lines)",
                            status="open",
                        )
                    )
                joblib.dump({"scaler": scaler, "iso": iso, "feat_cols": feat_cols}, model_dir / "anomaly_iso.joblib")
                if user_id == 1:
                    joblib.dump({"scaler": scaler, "iso": iso, "feat_cols": feat_cols}, settings.MODEL_DIR / "anomaly_iso.joblib")

        # Check physical stock count discrepancies, return spikes (early stores), and critical stock/overstock risks
        if daily_ops is not None and len(daily_ops) < 8:
            high_voids = daily_ops[(daily_ops["void_rate"] >= 0.05) | (daily_ops["void_lines"] >= 2)].head(4)
            for _, r in high_voids.iterrows():
                pos_anomalies += 1
                alerts.append(
                    OperationsAlert(
                        user_id=user_id,
                        store_id=int(r["store_id"]),
                        sku_id=None,
                        alert_date=r["tx_date"],
                        alert_type="void_spike",
                        severity="medium",
                        anomaly_score=round(min(0.95, max(0.35, float(r["void_rate"]) * 3)), 3),
                        description=f"{stores_map.get(int(r['store_id']), 'Store')}: Return/void rate {r['void_rate']*100:.1f}% ({int(r['void_lines'])} returns / {int(r['total_lines'])} lines)",
                        status="open",
                    )
                )

        inv_rows = (
            db.query(InventorySnapshot, Product.name, Product.unit_cost)
            .join(Product, InventorySnapshot.sku_id == Product.sku_id)
            .filter(InventorySnapshot.user_id == user_id)
            .all()
        )
        shrink_count = 0
        low_stock_alerts = 0
        slow_stock_alerts = 0
        for inv, p_name, cost in inv_rows:
            if inv.on_hand_qty > 5:
                shrink_pct = (inv.on_hand_qty - inv.physical_count_qty) / inv.on_hand_qty
                if shrink_pct >= 0.05:
                    shrink_count += 1
                    if shrink_count <= 12:
                        loss_val = round((inv.on_hand_qty - inv.physical_count_qty) * cost, 2)
                        alerts.append(
                            OperationsAlert(
                                user_id=user_id,
                                store_id=inv.store_id,
                                sku_id=inv.sku_id,
                                alert_date=inv.snapshot_date,
                                alert_type="shrinkage",
                                severity="high" if shrink_pct >= 0.08 else "medium",
                                anomaly_score=round(min(0.99, float(shrink_pct * 8)), 3),
                                description=f"Shrinkage {shrink_pct*100:.1f}% on {p_name[:38]} (Est. Loss ${loss_val:.2f})",
                                status="open",
                            )
                        )
            if inv.on_hand_qty <= inv.reorder_point and low_stock_alerts < 4:
                low_stock_alerts += 1
                alerts.append(
                    OperationsAlert(
                        user_id=user_id,
                        store_id=inv.store_id,
                        sku_id=inv.sku_id,
                        alert_date=inv.snapshot_date,
                        alert_type="low_stock_risk",
                        severity="high" if inv.on_hand_qty <= inv.safety_stock else "medium",
                        anomaly_score=round(max(0.45, min(0.95, 1.0 - (inv.days_of_supply / 20.0))), 3),
                        description=f"Low stock alert on {p_name[:40]}: {inv.on_hand_qty} units left ({inv.days_of_supply:.1f}d supply)",
                        status="open",
                    )
                )
            elif inv.days_of_supply >= 45.0 and slow_stock_alerts < 3:
                slow_stock_alerts += 1
                alerts.append(
                    OperationsAlert(
                        user_id=user_id,
                        store_id=inv.store_id,
                        sku_id=inv.sku_id,
                        alert_date=inv.snapshot_date,
                        alert_type="slow_moving_stock",
                        severity="low",
                        anomaly_score=round(min(0.75, inv.days_of_supply / 180.0), 3),
                        description=f"Slow-moving stock on {p_name[:40]}: {inv.on_hand_qty} units ({inv.days_of_supply:.0f}d supply)",
                        status="open",
                    )
                )

        if alerts:
            db.add_all(alerts)
        db.add(
            ModelMetric(
                user_id=user_id,
                module_name="loss_prevention",
                model_name="IsolationForest (Scikit-learn)",
                metric_name="Alerts Flagged",
                metric_value=float(len(alerts)),
                details_json=json.dumps({"pos_void_alerts": pos_anomalies, "shrinkage_alerts": min(12, shrink_count)}),
            )
        )
        db.commit()
        return {"status": "trained", "alerts": len(alerts)}
    finally:
        db.close()


if __name__ == "__main__":
    train_anomaly_models(user_id=1)
