import math
from datetime import timedelta
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db, settings
from app.models import (
    DemandForecast,
    InventorySnapshot,
    Product,
    ReplenishmentOrder,
    SalesTransaction,
    Store,
    User,
)
from app.routers.auth import get_active_user
from app.schemas import ForecastRequest, ReplenishmentSimulateRequest
from ml_pipeline.preprocess import build_future_step_row

# Demand forecasting endpoints (RandomForest + cold-start moving average)
forecast_router = APIRouter(prefix="/api/forecast", tags=["Demand Forecasting"])


def _resolve_demand_model_path(user_id: int) -> Path | None:
    """Resolve the trained RandomForest artifact for a user (with root fallback for demo user 1)."""
    per_user = settings.MODEL_DIR / f"user_{user_id}" / "demand_ml.joblib"
    if per_user.exists():
        return per_user
    if user_id == 1:
        legacy = settings.MODEL_DIR / "demand_ml.joblib"
        if legacy.exists():
            return legacy
    return None


@forecast_router.get("/pairs")
def get_forecast_pairs(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """List store-SKU pairs with precomputed demand forecasts for the signed-in user."""
    rows = (
        db.query(
            DemandForecast.store_id,
            Store.name.label("store_name"),
            DemandForecast.sku_id,
            Product.stock_code,
            Product.name.label("product_name"),
        )
        .join(Store, DemandForecast.store_id == Store.store_id)
        .join(Product, DemandForecast.sku_id == Product.sku_id)
        .filter(DemandForecast.user_id == user.user_id)
        .distinct()
        .limit(80)
        .all()
    )
    return [
        {
            "store_id": r.store_id,
            "store_name": r.store_name,
            "sku_id": r.sku_id,
            "stock_code": r.stock_code,
            "product_name": r.product_name,
        }
        for r in rows
    ]


@forecast_router.get("/series")
def get_demand_series(
    store_id: int = Query(...),
    sku_id: int = Query(...),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Return recent actual sales, 14-day forecast horizon, and XAI feature importances."""
    hist = (
        db.query(SalesTransaction.tx_date, func.sum(SalesTransaction.qty).label("qty"))
        .filter(
            SalesTransaction.user_id == user.user_id,
            SalesTransaction.store_id == store_id,
            SalesTransaction.sku_id == sku_id,
            SalesTransaction.is_cancelled == False,
        )
        .group_by(SalesTransaction.tx_date)
        .order_by(SalesTransaction.tx_date.desc())
        .limit(45)
        .all()
    )
    hist = list(reversed(hist))
    forecasts = (
        db.query(DemandForecast)
        .filter(
            DemandForecast.user_id == user.user_id,
            DemandForecast.store_id == store_id,
            DemandForecast.sku_id == sku_id,
        )
        .order_by(DemandForecast.forecast_date)
        .all()
    )
    xai = []
    ml_path = _resolve_demand_model_path(user.user_id)
    if ml_path is not None:
        xai = joblib.load(ml_path).get("feature_importance", [])[:7]
    return {
        "store_id": store_id,
        "sku_id": sku_id,
        "historical": [{"date": str(r.tx_date), "actual_qty": int(r.qty)} for r in hist],
        "forecast": [
            {
                "date": str(f.forecast_date),
                "predicted_qty": f.predicted_qty,
                "lower_bound": f.lower_bound,
                "upper_bound": f.upper_bound,
                "model_used": f.model_used,
            }
            for f in forecasts
        ],
        "feature_importance": xai,
    }


@forecast_router.get("/evaluation")
def get_model_evaluation(
    sku_id: int | None = Query(default=None),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Return RandomForestRegressor MAE/RMSE/R2 evaluation or Cold-Start baseline info."""
    ml_path = _resolve_demand_model_path(user.user_id)
    if ml_path is None:
        has_cold = (
            db.query(DemandForecast.id)
            .filter(DemandForecast.user_id == user.user_id)
            .first()
            is not None
        )
        if has_cold:
            return {
                "model_name": "MovingAvg (Cold-Start Baseline)",
                "metrics": {},
                "actual_vs_predicted": [],
                "scope": "Cold-Start Baseline (<40 daily SKU points across 8+ days; add more sales to train RandomForest)",
                "is_cold_start": True,
            }
        return {
            "model_name": "Not Trained Yet",
            "metrics": {},
            "actual_vs_predicted": [],
            "scope": "No sales uploaded yet for this store.",
            "is_cold_start": True,
        }

    bundle = joblib.load(ml_path)
    per_sku = bundle.get("per_sku_eval", {})
    series = per_sku.get(sku_id) if (sku_id and sku_id in per_sku) else bundle.get("overall_eval", [])
    return {
        "model_name": bundle.get("model_name", "RandomForestRegressor (Scikit-learn)"),
        "metrics": bundle.get("metrics", {}),
        "actual_vs_predicted": series,
        "scope": f"SKU #{sku_id}" if (sku_id and sku_id in per_sku) else "All Holdout Test SKUs (Daily Aggregate)",
        "is_cold_start": False,
    }


@forecast_router.post("/predict")
def predict_custom_horizon(
    req: ForecastRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Run iterative multi-day demand forecasting (RandomForest or MovingAvg Cold-Start)."""
    prod = (
        db.query(Product)
        .filter(Product.sku_id == req.sku_id, Product.user_id == user.user_id)
        .first()
    )
    if not prod:
        raise HTTPException(status_code=404, detail="Product not found in your store")

    store = (
        db.query(Store)
        .filter(Store.store_id == req.store_id, Store.user_id == user.user_id)
        .first()
    )
    if not store:
        raise HTTPException(status_code=404, detail="Store not found in your account")

    hist = (
        db.query(SalesTransaction.tx_date, func.sum(SalesTransaction.qty).label("qty"))
        .filter(
            SalesTransaction.user_id == user.user_id,
            SalesTransaction.store_id == req.store_id,
            SalesTransaction.sku_id == req.sku_id,
            SalesTransaction.is_cancelled == False,
        )
        .group_by(SalesTransaction.tx_date)
        .order_by(SalesTransaction.tx_date.desc())
        .limit(14)
        .all()
    )
    hist_qty = [float(r.qty) for r in reversed(hist)] or [4.0, 5.0, 4.0, 6.0, 5.0, 7.0, 5.0]
    start_date = hist[0].tx_date if hist else pd.Timestamp.today().date()

    # Fallback moving average when store history has not reached RandomForest threshold
    ml_path = _resolve_demand_model_path(user.user_id)
    if ml_path is None:
        avg_val = round(max(1.0, float(np.mean(hist_qty[-7:]))), 2)
        preds = [
            {"date": str(start_date + timedelta(days=step)), "predicted_qty": avg_val}
            for step in range(1, req.horizon_days + 1)
        ]
        return {
            "sku_id": req.sku_id,
            "store_id": req.store_id,
            "horizon_days": req.horizon_days,
            "model_used": "MovingAvg-ColdStart",
            "predictions": preds,
        }

    # Autoregressive step-by-step prediction using saved demand model bundle
    bundle = joblib.load(ml_path)
    model = bundle["model"]
    use_log = bundle.get("use_log_target", False)
    encodings = bundle.get(
        "encodings",
        {
            "sku_mean_map": bundle.get("sku_mean_map", {}),
            "global_mean": bundle.get("global_mean", 10.0),
        },
    )
    feature_cols = bundle["feature_cols"]

    preds = []
    for step in range(1, req.horizon_days + 1):
        f_date = start_date + timedelta(days=step)
        df_row = build_future_step_row(
            store_id=req.store_id,
            sku_id=req.sku_id,
            f_date=f_date,
            unit_price=prod.current_price,
            base_price=prod.base_price,
            hist_qty=hist_qty,
            tx_lines_lag1=2.0,
            encodings=encodings,
        )
        raw_pred = model.predict(df_row[feature_cols])[0]
        yhat = round(float(max(0.5, np.expm1(raw_pred) if use_log else raw_pred)), 2)
        preds.append({"date": str(f_date), "predicted_qty": yhat})
        hist_qty.append(yhat)
    return {
        "sku_id": req.sku_id,
        "store_id": req.store_id,
        "horizon_days": req.horizon_days,
        "model_used": bundle.get("model_name", "RandomForestRegressor"),
        "predictions": preds,
    }


# Inventory replenishment and purchase order endpoints
replenish_router = APIRouter(prefix="/api/replenishment", tags=["Replenishment"])


@replenish_router.get("/alerts")
def get_replenishment_alerts(
    store_id: int | None = Query(default=None),
    only_triggered: bool = Query(default=True),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Identify store-SKUs at or near Reorder Point and compute recommended order quantities."""
    q = (
        db.query(InventorySnapshot, Store, Product)
        .join(Store, InventorySnapshot.store_id == Store.store_id)
        .join(Product, InventorySnapshot.sku_id == Product.sku_id)
        .filter(InventorySnapshot.user_id == user.user_id)
    )
    if store_id:
        q = q.filter(InventorySnapshot.store_id == store_id)
    if only_triggered:
        q = q.filter(InventorySnapshot.on_hand_qty <= InventorySnapshot.reorder_point * 1.15)
    rows = q.order_by(InventorySnapshot.days_of_supply.asc()).limit(80).all()
    results = []
    for inv, st, prod in rows:
        net_pos = inv.on_hand_qty + inv.on_order_qty
        target_stock = inv.reorder_point * 2.0
        rec_qty = max(10, int(round(target_stock - net_pos))) if net_pos <= inv.reorder_point else 0
        urgency = (
            "critical"
            if inv.on_hand_qty <= inv.safety_stock
            else ("reorder" if inv.on_hand_qty <= inv.reorder_point else "watch")
        )
        results.append(
            {
                "snapshot_id": inv.id,
                "store_id": st.store_id,
                "store_name": st.name,
                "sku_id": prod.sku_id,
                "stock_code": prod.stock_code,
                "product_name": prod.name,
                "abc_class": prod.abc_class,
                "on_hand_qty": inv.on_hand_qty,
                "on_order_qty": inv.on_order_qty,
                "reorder_point": inv.reorder_point,
                "safety_stock": inv.safety_stock,
                "days_of_supply": inv.days_of_supply,
                "lead_time_days": prod.supplier_lead_time_days,
                "recommended_order_qty": rec_qty,
                "estimated_po_cost": round(rec_qty * prod.unit_cost, 2),
                "urgency": urgency,
            }
        )
    return results


@replenish_router.post("/simulate")
def simulate_replenishment(
    req: ReplenishmentSimulateRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Calculate Safety Stock, Reorder Point (ROP), and Economic Order Quantity (EOQ)."""
    inv = (
        db.query(InventorySnapshot)
        .filter(
            InventorySnapshot.user_id == user.user_id,
            InventorySnapshot.store_id == req.store_id,
            InventorySnapshot.sku_id == req.sku_id,
        )
        .first()
    )
    prod = (
        db.query(Product)
        .filter(Product.user_id == user.user_id, Product.sku_id == req.sku_id)
        .first()
    )
    if not inv or not prod:
        raise HTTPException(status_code=404, detail="Inventory record not found in your store")
    forecasts = (
        db.query(DemandForecast.predicted_qty)
        .filter(
            DemandForecast.user_id == user.user_id,
            DemandForecast.store_id == req.store_id,
            DemandForecast.sku_id == req.sku_id,
        )
        .all()
    )
    avg_daily = (
        sum(f.predicted_qty for f in forecasts) / len(forecasts)
        if forecasts
        else max(inv.on_hand_qty / max(inv.days_of_supply, 1.0), 1.5)
    )
    sigma_d = max(avg_daily * 0.4, 0.5)
    safety = round(req.service_level_z * sigma_d * math.sqrt(req.lead_time_days), 1)
    rop = round(avg_daily * req.lead_time_days + safety, 1)
    eoq = max(12, int(round(math.sqrt((2 * avg_daily * 365 * 25.0) / max(prod.unit_cost * 0.22, 0.5)))))
    return {
        "sku_id": req.sku_id,
        "store_id": req.store_id,
        "avg_daily_demand": round(avg_daily, 2),
        "safety_stock": safety,
        "reorder_point": rop,
        "eoq": eoq,
        "current_on_hand": inv.on_hand_qty,
        "should_reorder": (inv.on_hand_qty + inv.on_order_qty) <= rop,
    }


@replenish_router.post("/create-po")
def create_purchase_order(
    store_id: int = Body(...),
    sku_id: int = Body(...),
    qty: int = Body(..., gt=0),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Approve and persist a replenishment Purchase Order in MySQL and increment on_order_qty."""
    inv = (
        db.query(InventorySnapshot)
        .filter(
            InventorySnapshot.user_id == user.user_id,
            InventorySnapshot.store_id == store_id,
            InventorySnapshot.sku_id == sku_id,
        )
        .first()
    )
    prod = (
        db.query(Product)
        .filter(Product.user_id == user.user_id, Product.sku_id == sku_id)
        .first()
    )
    if not inv or not prod:
        raise HTTPException(status_code=404, detail="Store/SKU not found in your account")
    po = ReplenishmentOrder(
        user_id=user.user_id,
        store_id=store_id,
        sku_id=sku_id,
        current_stock=inv.on_hand_qty,
        reorder_point=inv.reorder_point,
        safety_stock=inv.safety_stock,
        recommended_qty=qty,
        estimated_cost=round(qty * prod.unit_cost, 2),
        status="approved",
    )
    inv.on_order_qty += qty
    db.add(po)
    db.commit()
    db.refresh(po)
    return {"po_id": po.po_id, "status": po.status, "estimated_cost": po.estimated_cost}


@replenish_router.get("/orders")
def list_purchase_orders(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Fetch recent purchase orders placed by the current retailer."""
    rows = (
        db.query(ReplenishmentOrder, Store.name, Product.stock_code, Product.name)
        .join(Store, ReplenishmentOrder.store_id == Store.store_id)
        .join(Product, ReplenishmentOrder.sku_id == Product.sku_id)
        .filter(ReplenishmentOrder.user_id == user.user_id)
        .order_by(ReplenishmentOrder.created_at.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "po_id": po.po_id,
            "store_name": st_name,
            "stock_code": code,
            "product_name": p_name,
            "current_stock": po.current_stock,
            "reorder_point": po.reorder_point,
            "recommended_qty": po.recommended_qty,
            "estimated_cost": po.estimated_cost,
            "status": po.status,
            "created_at": po.created_at.isoformat(),
        }
        for po, st_name, code, p_name in rows
    ]
