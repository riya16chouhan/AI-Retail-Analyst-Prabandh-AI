from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    InventorySnapshot,
    OperationsAlert,
    Product,
    SalesTransaction,
    Store,
    User,
)
from app.routers.auth import get_active_user
from app.schemas import AlertStatusUpdate

# Margin and slow-mover clearance pricing endpoints
pricing_router = APIRouter(prefix="/api/pricing", tags=["Smart Pricing"])


@pricing_router.get("/recommendations")
def get_pricing_recommendations(
    limit: int = Query(default=40, le=150),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Compute actionable margin, clearance, and high-demand pricing suggestions for the user's SKUs."""
    products = (
        db.query(Product)
        .filter(Product.user_id == user.user_id)
        .order_by(Product.sku_id)
        .all()
    )
    inv_stats = {
        row[0]: (float(row[1] or 20.0), int(row[2] or 0))
        for row in db.query(
            InventorySnapshot.sku_id,
            func.avg(InventorySnapshot.days_of_supply),
            func.coalesce(func.sum(InventorySnapshot.on_hand_qty), 0),
        )
        .filter(InventorySnapshot.user_id == user.user_id)
        .group_by(InventorySnapshot.sku_id)
        .all()
    }
    qty_map = dict(
        db.query(SalesTransaction.sku_id, func.coalesce(func.sum(SalesTransaction.qty), 0))
        .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == False)
        .group_by(SalesTransaction.sku_id)
        .all()
    )

    items = []
    for p in products:
        avg_dos, stock_qty = inv_stats.get(p.sku_id, (20.0, 0))
        total_sold = int(qty_map.get(p.sku_id, 0) or 0)
        target_margin_price = round(p.unit_cost / 0.65, 2)  # ~35% gross margin target

        if avg_dos >= 45:
            suggested = round(max(p.unit_cost * 1.15, p.base_price * 0.88), 2)
            note = "Slow-moving clearance (-12%)"
        elif p.current_price < p.unit_cost * 1.32:
            suggested = round(max(target_margin_price, p.current_price * 1.08), 2)
            note = "Margin recovery (target 35%)"
        elif avg_dos <= 12 and total_sold >= 20:
            suggested = round(p.base_price * 1.05, 2)
            note = "High demand uplift (+5%)"
        else:
            suggested = p.base_price
            note = "Maintain healthy margin"

        curr_margin = round(((p.current_price - p.unit_cost) / max(p.current_price, 0.01)) * 100, 1)
        sug_margin = round(((suggested - p.unit_cost) / max(suggested, 0.01)) * 100, 1)
        is_actionable = abs(suggested - p.current_price) >= 0.01
        items.append(
            {
                "sku_id": p.sku_id,
                "stock_code": p.stock_code,
                "name": p.name,
                "category": p.category,
                "unit_cost": p.unit_cost,
                "current_price": p.current_price,
                "suggested_price": suggested,
                "current_margin_pct": curr_margin,
                "suggested_margin_pct": sug_margin,
                "avg_days_of_supply": round(avg_dos, 1),
                "stock_qty": int(stock_qty),
                "note": note,
                "actionable": is_actionable,
            }
        )

    # Surface items needing price updates first
    items.sort(key=lambda x: (not x["actionable"], -abs(x["suggested_price"] - x["current_price"]), x["sku_id"]))
    return items[:limit]


@pricing_router.post("/apply/{sku_id}")
def apply_price(
    sku_id: int,
    new_price: float = Body(..., embed=True, gt=0),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Apply an updated selling price to a SKU owned by the current retailer."""
    prod = (
        db.query(Product)
        .filter(Product.user_id == user.user_id, Product.sku_id == sku_id)
        .first()
    )
    if not prod:
        raise HTTPException(status_code=404, detail="Product not found in your store")
    prod.current_price = round(new_price, 2)
    db.commit()
    return {"sku_id": prod.sku_id, "current_price": prod.current_price}


# Store health and anomaly/shrinkage alert endpoints
operations_router = APIRouter(prefix="/api/operations", tags=["Store Operations"])


@operations_router.get("/alerts")
def list_operations_alerts(
    store_id: int | None = Query(default=None),
    alert_type: str = Query(default=""),
    status: str = Query(default=""),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """List IsolationForest POS void spikes and inventory shrinkage alerts for the user's stores."""
    q = (
        db.query(OperationsAlert, Store.name)
        .join(Store, OperationsAlert.store_id == Store.store_id)
        .filter(OperationsAlert.user_id == user.user_id)
    )
    if store_id:
        q = q.filter(OperationsAlert.store_id == store_id)
    if alert_type:
        q = q.filter(OperationsAlert.alert_type == alert_type)
    if status:
        q = q.filter(OperationsAlert.status == status)
    rows = q.order_by(OperationsAlert.anomaly_score.desc(), OperationsAlert.alert_id.desc()).limit(60).all()
    return [
        {
            "alert_id": a.alert_id,
            "store_id": a.store_id,
            "store_name": st_name,
            "sku_id": a.sku_id,
            "alert_date": str(a.alert_date),
            "alert_type": a.alert_type,
            "severity": a.severity,
            "anomaly_score": a.anomaly_score,
            "description": a.description,
            "status": a.status,
        }
        for a, st_name in rows
    ]


@operations_router.patch("/alerts/{alert_id}")
def update_alert_status(
    alert_id: int,
    body: AlertStatusUpdate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Mark an operational anomaly alert as open or resolved."""
    alert = (
        db.query(OperationsAlert)
        .filter(OperationsAlert.alert_id == alert_id, OperationsAlert.user_id == user.user_id)
        .first()
    )
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found in your store")
    alert.status = body.status
    db.commit()
    return {"alert_id": alert.alert_id, "status": alert.status}


@operations_router.get("/store-health")
def get_store_health(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Compute a composite store operational health score from void rate, shrinkage loss, and open alerts."""
    stores = db.query(Store).filter(Store.user_id == user.user_id).order_by(Store.store_id).all()
    tx_stats = {
        r.store_id: r
        for r in db.query(
            SalesTransaction.store_id,
            func.count(SalesTransaction.id).label("total_tx"),
            func.sum(case((SalesTransaction.is_cancelled == True, 1), else_=0)).label("voids"),
        )
        .filter(SalesTransaction.user_id == user.user_id)
        .group_by(SalesTransaction.store_id)
        .all()
    }
    shrink_stats = {
        r.store_id: r
        for r in db.query(
            InventorySnapshot.store_id,
            func.sum(InventorySnapshot.on_hand_qty - InventorySnapshot.physical_count_qty).label("shrink_units"),
            func.sum((InventorySnapshot.on_hand_qty - InventorySnapshot.physical_count_qty) * Product.unit_cost).label(
                "shrink_value"
            ),
        )
        .join(Product, InventorySnapshot.sku_id == Product.sku_id)
        .filter(InventorySnapshot.user_id == user.user_id)
        .group_by(InventorySnapshot.store_id)
        .all()
    }
    alert_counts = dict(
        db.query(OperationsAlert.store_id, func.count(OperationsAlert.alert_id))
        .filter(OperationsAlert.user_id == user.user_id, OperationsAlert.status != "resolved")
        .group_by(OperationsAlert.store_id)
        .all()
    )
    health = []
    for st in stores:
        tx, sh = tx_stats.get(st.store_id), shrink_stats.get(st.store_id)
        void_rate = round((float(tx.voids or 0) / max(int(tx.total_tx or 1), 1)) * 100.0, 2) if tx else 0.0
        shrink_val = round(float(sh.shrink_value or 0.0), 2) if sh else 0.0
        open_alerts = int(alert_counts.get(st.store_id, 0))
        score = max(45, round(100 - void_rate * 2.5 - open_alerts * 3.0 - min(20, shrink_val / 150.0)))
        health.append(
            {
                "store_id": st.store_id,
                "store_code": st.store_code,
                "store_name": st.name,
                "tier": st.tier,
                "void_rate_pct": void_rate,
                "shrink_units": int(sh.shrink_units or 0) if sh else 0,
                "shrink_loss_value": shrink_val,
                "open_alerts": open_alerts,
                "health_score": score,
            }
        )
    return sorted(health, key=lambda x: x["health_score"])
