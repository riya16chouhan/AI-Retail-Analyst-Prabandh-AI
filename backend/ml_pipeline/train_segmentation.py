"""
Per-user Customer Segmentation (RFM + scaler-tuned K-Means + 2D PCA) and
FP-Growth Market Basket Rules with adaptive support and Cold-Start fallback.
"""
import gc
import json
import os
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from mlxtend.frequent_patterns import association_rules, fpgrowth
from mlxtend.preprocessing import TransactionEncoder
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import calinski_harabasz_score, silhouette_score
from sklearn.preprocessing import RobustScaler, StandardScaler

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.database import SessionLocal, settings
from app.models import AffinityRule, Customer, ModelMetric, Product, SalesTransaction


def train_segmentation_and_affinity(user_id: int = 1) -> dict:
    db = SessionLocal()
    model_dir = settings.MODEL_DIR / f"user_{user_id}"
    model_dir.mkdir(parents=True, exist_ok=True)
    try:
        rows = (
            db.query(
                SalesTransaction.invoice_no,
                SalesTransaction.tx_date,
                SalesTransaction.customer_id,
                SalesTransaction.sku_id,
                SalesTransaction.total_amount,
            )
            .filter(SalesTransaction.user_id == user_id, SalesTransaction.is_cancelled == False)
            .all()
        )
        db.query(ModelMetric).filter(
            ModelMetric.user_id == user_id,
            ModelMetric.module_name == "segmentation_affinity",
        ).delete(synchronize_session=False)
        db.query(AffinityRule).filter(AffinityRule.user_id == user_id).delete(synchronize_session=False)

        if not rows:
            db.commit()
            return {"status": "empty", "clusters": 0, "rules": 0}

        df = pd.DataFrame(rows, columns=["invoice_no", "tx_date", "customer_id", "sku_id", "total_amount"])
        del rows
        df["tx_date"] = pd.to_datetime(df["tx_date"])
        max_date = df["tx_date"].max()

        # Compute per-customer Recency, Frequency, Monetary (RFM) scores
        cust_df = df.dropna(subset=["customer_id"]).copy()
        best_k, best_score, best_ch = 0, 0.0, 0.0
        best_scaler_name = "StandardScaler"

        if not cust_df.empty:
            rfm = cust_df.groupby("customer_id", as_index=False).agg(
                recency_days=("tx_date", lambda s: int((max_date - s.max()).days)),
                frequency=("invoice_no", "nunique"),
                monetary=("total_amount", "sum"),
            )
            rfm["monetary"] = rfm["monetary"].clip(lower=1.0).round(2)

            # Winsorize extreme RFM tails, log-transform, and select best (scaler, k) by Silhouette score
            if len(rfm) >= 6:
                rfm_clean = rfm[["recency_days", "frequency", "monetary"]].copy()
                for col in ("recency_days", "frequency", "monetary"):
                    lo, hi = rfm_clean[col].quantile(0.01), rfm_clean[col].quantile(0.98)
                    rfm_clean[col] = rfm_clean[col].clip(lower=lo, upper=hi)

                rfm_log = np.log1p(rfm_clean)
                best_km, best_pca, best_scaler, best_coords = None, None, None, None

                for s_name, scaler in (("StandardScaler", StandardScaler()), ("RobustScaler", RobustScaler())):
                    X_scaled = scaler.fit_transform(rfm_log)
                    pca = PCA(n_components=2, random_state=42)
                    coords = pca.fit_transform(X_scaled)
                    for k in [k for k in (3, 4, 5) if k < len(rfm)]:
                        km = KMeans(n_clusters=k, random_state=42, n_init=20)
                        labels = km.fit_predict(coords)
                        if len(set(labels)) < 2:
                            continue
                        score = float(silhouette_score(coords, labels))
                        ch = float(calinski_harabasz_score(coords, labels))
                        if score > best_score or best_km is None:
                            best_k, best_score, best_ch = k, score, ch
                            best_km, best_pca, best_scaler, best_coords = km, pca, scaler, coords
                            best_scaler_name = s_name

                if best_km is not None and best_coords is not None:
                    rfm["cluster"] = best_km.predict(best_coords)
                    rfm["pca_x"] = best_coords[:, 0].round(3)
                    rfm["pca_y"] = best_coords[:, 1].round(3)
                    cluster_summary = rfm.groupby("cluster").agg(mean_m=("monetary", "mean")).sort_values("mean_m", ascending=False)
                    label_palette = ["Champions", "Loyal Growth", "Promising Regulars", "At-Risk / Dormant", "Occasional Bargain"]
                    cluster_to_label = {cid: label_palette[idx % len(label_palette)] for idx, cid in enumerate(cluster_summary.index)}
                    rfm["segment_label"] = rfm["cluster"].map(cluster_to_label)
                    bundle = {
                        "scaler": best_scaler,
                        "scaler_name": best_scaler_name,
                        "kmeans": best_km,
                        "pca": best_pca,
                        "cluster_to_label": cluster_to_label,
                    }
                    joblib.dump(bundle, model_dir / "segmentation_rfm.joblib")
                    if user_id == 1:
                        joblib.dump(bundle, settings.MODEL_DIR / "segmentation_rfm.joblib")
                else:
                    rfm["cluster"], rfm["pca_x"], rfm["pca_y"], rfm["segment_label"] = 0, 0.0, 0.0, "Regular Buyers"
            else:
                rfm["cluster"], rfm["pca_x"], rfm["pca_y"], rfm["segment_label"] = 0, 0.0, 0.0, "Early Store Buyers"

            rfm_map = rfm.set_index("customer_id").to_dict("index")
            for c in db.query(Customer).filter(Customer.user_id == user_id).all():
                info = rfm_map.get(c.customer_id)
                if info:
                    c.recency_days = int(info["recency_days"])
                    c.frequency = int(info["frequency"])
                    c.monetary = float(info["monetary"])
                    c.rfm_cluster = int(info["cluster"])
                    c.segment_label = str(info["segment_label"])
                    c.pca_x = float(info["pca_x"])
                    c.pca_y = float(info["pca_y"])

        # FP-Growth Market Basket Rules with adaptive support and customer-day session fallback
        is_cloud_free = bool(os.getenv("RENDER"))
        sku_cap = 60 if is_cloud_free else 100
        basket_cap = 4000 if is_cloud_free else 12000

        prod_map = {p.sku_id: (p.stock_code, p.name) for p in db.query(Product).filter(Product.user_id == user_id).all()}
        top_basket_skus = df["sku_id"].value_counts().head(sku_cap).index
        basket_df = df[df["sku_id"].isin(top_basket_skus)].copy()
        del df
        baskets = [b for b in basket_df.groupby("invoice_no")["sku_id"].apply(lambda s: list(set(s))).tolist() if len(b) >= 2][:basket_cap]

        if len(baskets) < 3 and basket_df["customer_id"].notna().any():
            # Fall back to same-day customer baskets when POS logs 1 item per bill
            day_df = basket_df.dropna(subset=["customer_id"]).copy()
            day_df["session_key"] = day_df["customer_id"].astype(str) + "_" + day_df["tx_date"].dt.strftime("%Y-%m-%d")
            baskets = [b for b in day_df.groupby("session_key")["sku_id"].apply(lambda s: list(set(s))).tolist() if len(b) >= 2][:basket_cap]
            del day_df
        del basket_df
        gc.collect()

        rules_count = 0
        n_baskets = len(baskets)
        if n_baskets >= 3:
            te = TransactionEncoder()
            basket_matrix = pd.DataFrame(te.fit(baskets).transform(baskets), columns=te.columns_, dtype=bool)
            del baskets, te
            gc.collect()

            rules_df = pd.DataFrame()
            sup_candidates = (0.015, 0.005, 0.002) if n_baskets >= 200 else (max(0.05, 2.0 / n_baskets),)
            for min_sup in sup_candidates:
                freq_items = fpgrowth(basket_matrix, min_support=min_sup, use_colnames=True)
                if freq_items.empty:
                    continue
                cand = association_rules(freq_items, metric="lift", min_threshold=1.02)
                cand = cand[(cand["antecedents"].apply(len) == 1) & (cand["consequents"].apply(len) == 1)]
                if not cand.empty:
                    rules_df = cand.sort_values(["lift", "confidence"], ascending=False).head(60)
                    break

            if not rules_df.empty:
                rule_objs = []
                for _, r in rules_df.iterrows():
                    ant_id, con_id = next(iter(r["antecedents"])), next(iter(r["consequents"]))
                    ant_code, ant_name = prod_map.get(ant_id, (str(ant_id), "Item"))
                    con_code, con_name = prod_map.get(con_id, (str(con_id), "Item"))
                    rule_objs.append(
                        {
                            "user_id": user_id,
                            "antecedent_code": ant_code,
                            "antecedent_name": ant_name[:250],
                            "consequent_code": con_code,
                            "consequent_name": con_name[:250],
                            "support": round(float(r["support"]), 4),
                            "confidence": round(float(r["confidence"]), 4),
                            "lift": round(float(r["lift"]), 3),
                        }
                    )
                if rule_objs:
                    db.execute(AffinityRule.__table__.insert(), rule_objs)
                    rules_count = len(rule_objs)

        db.add(
            ModelMetric(
                user_id=user_id,
                module_name="segmentation_affinity",
                model_name=f"KMeans (k={best_k}, {best_scaler_name}) + FP-Growth" if best_k > 0 else "Cold-Start RFM + FP-Growth",
                metric_name="Silhouette Score",
                metric_value=round(best_score, 4),
                details_json=json.dumps(
                    {
                        "clusters": best_k,
                        "scaler": best_scaler_name,
                        "calinski_harabasz": round(best_ch, 1),
                        "affinity_rules": rules_count,
                    }
                ),
            )
        )
        db.commit()
        return {"status": "trained", "k": best_k, "silhouette": round(best_score, 4), "rules": rules_count}
    finally:
        db.close()


if __name__ == "__main__":
    train_segmentation_and_affinity(user_id=1)
