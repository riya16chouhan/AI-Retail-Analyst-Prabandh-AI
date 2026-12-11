import re
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    AffinityRule,
    Customer,
    InventorySnapshot,
    OperationsAlert,
    Product,
    SalesTransaction,
    Store,
    User,
)
from app.routers.auth import get_active_user
from app.schemas import ChatRequest

# Customer RFM segments and FP-Growth market basket rules
segments_router = APIRouter(prefix="/api/segments", tags=["Segments & Basket Recommendations"])


@segments_router.get("/overview")
def get_segmentation_overview(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Return RFM KMeans cluster summaries, products sold per cluster, and scatter points."""
    summary = (
        db.query(
            Customer.rfm_cluster,
            Customer.segment_label,
            func.count(Customer.customer_id).label("customer_count"),
            func.avg(Customer.recency_days).label("avg_recency"),
            func.avg(Customer.frequency).label("avg_frequency"),
            func.avg(Customer.monetary).label("avg_monetary"),
        )
        .filter(Customer.user_id == user.user_id)
        .group_by(Customer.rfm_cluster, Customer.segment_label)
        .order_by(func.avg(Customer.monetary).desc())
        .all()
    )

    # Total product units sold per RFM cluster
    cluster_units_map = dict(
        db.query(Customer.rfm_cluster, func.coalesce(func.sum(SalesTransaction.qty), 0))
        .join(Customer, SalesTransaction.customer_id == Customer.customer_id)
        .filter(
            SalesTransaction.user_id == user.user_id,
            SalesTransaction.is_cancelled == False,
        )
        .group_by(Customer.rfm_cluster)
        .all()
    )

    # Top products purchased within each cluster
    cluster_prod_rows = (
        db.query(
            Customer.rfm_cluster,
            Product.stock_code,
            Product.name,
            func.coalesce(func.sum(SalesTransaction.qty), 0).label("units"),
        )
        .join(Customer, SalesTransaction.customer_id == Customer.customer_id)
        .join(Product, SalesTransaction.sku_id == Product.sku_id)
        .filter(
            SalesTransaction.user_id == user.user_id,
            SalesTransaction.is_cancelled == False,
        )
        .group_by(Customer.rfm_cluster, Product.sku_id, Product.stock_code, Product.name)
        .order_by(Customer.rfm_cluster, func.sum(SalesTransaction.qty).desc())
        .all()
    )
    cluster_top_prods: dict[int, list[dict]] = {}
    for cid, code, pname, units in cluster_prod_rows:
        lst = cluster_top_prods.setdefault(int(cid), [])
        if len(lst) < 3:
            lst.append({"stock_code": code, "name": pname, "units": int(units or 0)})

    scatter = (
        db.query(
            Customer.customer_id,
            Customer.external_id,
            Customer.rfm_cluster,
            Customer.segment_label,
            Customer.recency_days,
            Customer.frequency,
            Customer.monetary,
            Customer.pca_x,
            Customer.pca_y,
        )
        .filter(Customer.user_id == user.user_id)
        .limit(350)
        .all()
    )
    scatter_ids = [c.customer_id for c in scatter]
    cust_units_map = (
        dict(
            db.query(SalesTransaction.customer_id, func.coalesce(func.sum(SalesTransaction.qty), 0))
            .filter(
                SalesTransaction.user_id == user.user_id,
                SalesTransaction.is_cancelled == False,
                SalesTransaction.customer_id.in_(scatter_ids),
            )
            .group_by(SalesTransaction.customer_id)
            .all()
        )
        if scatter_ids
        else {}
    )

    return {
        "rfm_axes_description": "Clusters group customers using Recency (days since last order), Frequency (orders), and Monetary (total spend).",
        "clusters": [
            {
                "cluster_id": r.rfm_cluster,
                "segment_label": r.segment_label,
                "customer_count": int(r.customer_count),
                "avg_recency_days": round(float(r.avg_recency), 1),
                "avg_frequency": round(float(r.avg_frequency), 1),
                "avg_monetary": round(float(r.avg_monetary), 2),
                "total_units_sold": int(cluster_units_map.get(r.rfm_cluster, 0) or 0),
                "top_products": cluster_top_prods.get(int(r.rfm_cluster), []),
            }
            for r in summary
        ],
        "scatter_points": [
            {
                "customer_id": c.customer_id,
                "external_id": c.external_id,
                "cluster_id": c.rfm_cluster,
                "segment_label": c.segment_label,
                "recency_days": c.recency_days,
                "frequency": c.frequency,
                "monetary": c.monetary,
                "units_bought": int(cust_units_map.get(c.customer_id, 0) or 0),
                "pca_x": c.pca_x,
                "pca_y": c.pca_y,
            }
            for c in scatter
        ],
    }


@segments_router.get("/affinity")
def get_affinity_rules(
    min_lift: float = Query(default=1.2, ge=1.0),
    limit: int = Query(default=35, le=100),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Fetch top FP-Growth market basket association rules filtered by minimum lift."""
    return [
        {
            "rule_id": r.rule_id,
            "antecedent_code": r.antecedent_code,
            "antecedent_name": r.antecedent_name,
            "consequent_code": r.consequent_code,
            "consequent_name": r.consequent_name,
            "support": r.support,
            "confidence": r.confidence,
            "lift": r.lift,
        }
        for r in db.query(AffinityRule)
        .filter(AffinityRule.user_id == user.user_id, AffinityRule.lift >= min_lift)
        .order_by(AffinityRule.lift.desc())
        .limit(limit)
        .all()
    ]


@segments_router.get("/recommend-products")
def list_basket_products(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """List antecedent SKUs that have computed cross-sell basket rules."""
    rows = (
        db.query(AffinityRule.antecedent_code, AffinityRule.antecedent_name)
        .filter(AffinityRule.user_id == user.user_id)
        .distinct()
        .order_by(AffinityRule.antecedent_name)
        .all()
    )
    return [{"stock_code": r[0], "name": r[1]} for r in rows]


@segments_router.get("/recommend/{stock_code}")
def recommend_by_basket(
    stock_code: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Return top co-purchased product recommendations for a given StockCode."""
    rules = (
        db.query(AffinityRule)
        .filter(AffinityRule.user_id == user.user_id, AffinityRule.antecedent_code == stock_code)
        .order_by(AffinityRule.lift.desc())
        .limit(8)
        .all()
    )
    return [
        {
            "consequent_code": r.consequent_code,
            "consequent_name": r.consequent_name,
            "support": r.support,
            "confidence": r.confidence,
            "lift": r.lift,
        }
        for r in rules
    ]


# Store assistant endpoint supporting analyst queries and product search
chat_router = APIRouter(prefix="/api", tags=["Store Assistant"])


@chat_router.post("/chat")
def conversational_assistant(
    req: ChatRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Route queries to Retail Analyst insights (stockout/alerts/bundles/revenue) or Shopper SKU search."""
    msg = req.message.strip()
    low = msg.lower()
    analyst_keywords = [
        "stockout",
        "replenish",
        "shrinkage",
        "alert",
        "loss",
        "void",
        "revenue",
        "store",
        "pricing",
        "forecast",
        "bundle",
        "bought together",
    ]
    mode = (
        "analyst"
        if (req.mode == "auto" and any(k in low for k in analyst_keywords))
        else (req.mode if req.mode != "auto" else "shopper")
    )

    if mode == "analyst":
        # Stockout risk & low-inventory check
        if "stockout" in low or "replenish" in low or "low stock" in low:
            rows = (
                db.query(InventorySnapshot, Store.name, Product.name, Product.stock_code)
                .join(Store, InventorySnapshot.store_id == Store.store_id)
                .join(Product, InventorySnapshot.sku_id == Product.sku_id)
                .filter(
                    InventorySnapshot.user_id == user.user_id,
                    InventorySnapshot.on_hand_qty <= InventorySnapshot.reorder_point,
                )
                .order_by(InventorySnapshot.days_of_supply.asc())
                .limit(6)
                .all()
            )
            data = [
                {
                    "store": st_name,
                    "sku": code,
                    "product": p_name,
                    "on_hand": inv.on_hand_qty,
                    "reorder_point": inv.reorder_point,
                    "days_of_supply": inv.days_of_supply,
                }
                for inv, st_name, p_name, code in rows
            ]
            reply = (
                f"Found {len(data)} SKUs below Reorder Point. Top risk: {data[0]['product']} at {data[0]['store']} ({data[0]['days_of_supply']}d left)."
                if data
                else "No immediate stockout risks in your store."
            )
            return {
                "mode": "analyst",
                "intent": "stockout_risk",
                "reply": reply,
                "data": data,
                "suggested_queries": [
                    "Show active loss prevention alerts",
                    "Top performing stores by revenue",
                    "Show market basket bundles",
                ],
            }

        # Loss prevention / IsolationForest anomaly check
        if "shrinkage" in low or "loss" in low or "alert" in low or "void" in low:
            rows = (
                db.query(OperationsAlert, Store.name)
                .join(Store, OperationsAlert.store_id == Store.store_id)
                .filter(OperationsAlert.user_id == user.user_id, OperationsAlert.status != "resolved")
                .order_by(OperationsAlert.anomaly_score.desc())
                .limit(6)
                .all()
            )
            data = [
                {
                    "alert_id": a.alert_id,
                    "store": st_name,
                    "type": a.alert_type,
                    "severity": a.severity,
                    "score": a.anomaly_score,
                    "details": a.description,
                }
                for a, st_name in rows
            ]
            return {
                "mode": "analyst",
                "intent": "loss_prevention",
                "reply": f"There are {len(data)} active IsolationForest & shrinkage alerts in {user.business_name}.",
                "data": data,
                "suggested_queries": ["Which stores have stockout risk?", "Top performing stores by revenue"],
            }

        # Market basket bundle recommendations
        if "bundle" in low or "bought together" in low:
            rules = (
                db.query(AffinityRule)
                .filter(AffinityRule.user_id == user.user_id)
                .order_by(AffinityRule.lift.desc())
                .limit(6)
                .all()
            )
            data = [
                {
                    "if_buys": r.antecedent_name,
                    "also_buys": r.consequent_name,
                    "confidence": f"{r.confidence*100:.0f}%",
                    "lift": r.lift,
                }
                for r in rules
            ]
            return {
                "mode": "analyst",
                "intent": "basket_recommendations",
                "reply": f"Top {len(data)} FP-Growth product pairs for {user.business_name}:",
                "data": data,
                "suggested_queries": ["Which stores have stockout risk?", "Show active loss prevention alerts"],
            }

        # Default analyst answer: store revenue ranking
        rows = (
            db.query(Store.name, Store.tier, func.sum(SalesTransaction.total_amount).label("rev"))
            .join(SalesTransaction, Store.store_id == SalesTransaction.store_id)
            .filter(Store.user_id == user.user_id, SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == False)
            .group_by(Store.store_id)
            .order_by(func.sum(SalesTransaction.total_amount).desc())
            .all()
        )
        data = [{"store": r.name, "tier": r.tier, "revenue": round(float(r.rev), 2)} for r in rows]
        return {
            "mode": "analyst",
            "intent": "store_revenue",
            "reply": (
                f"Top store is {data[0]['store']} with ${data[0]['revenue']:,.2f} in verified revenue."
                if data
                else f"No sales data uploaded yet for {user.business_name}."
            ),
            "data": data,
            "suggested_queries": [
                "Which stores have stockout risk?",
                "Show active loss prevention alerts",
                "Show market basket bundles",
            ],
        }

    # Shopper Mode: direct per-user catalog search + optional max price filter
    price_match = re.search(r"under\s*\$?(\d+(?:\.\d+)?)", low)
    max_price = float(price_match.group(1)) if price_match else None
    kw = re.sub(r"\b(show|find|recommend|me|gift|gifts|ideas|for|under|\$?\d+(?:\.\d+)?|or|and|the|a)\b", " ", low).strip()
    tokens = [t for t in kw.split() if len(t) >= 3]

    q = db.query(Product).filter(Product.user_id == user.user_id)
    if max_price is not None:
        q = q.filter(Product.current_price <= max_price)
    if tokens:
        cond = Product.name.ilike(f"%{tokens[0]}%")
        for t in tokens[1:]:
            cond = cond | Product.name.ilike(f"%{t}%")
        matched = q.filter(cond).limit(6).all()
    else:
        matched = []

    if not matched:
        matched = q.order_by(Product.sku_id).limit(6).all()

    data = [
        {
            "sku_id": p.sku_id,
            "stock_code": p.stock_code,
            "name": p.name,
            "category": p.category,
            "price": p.current_price,
        }
        for p in matched
    ]
    return {
        "mode": "shopper",
        "intent": "product_search",
        "reply": f'Here are {len(data)} matching products in {user.business_name} for "{msg}":',
        "data": data,
        "suggested_queries": [
            "Show gift ideas under $5",
            "Find mug or lantern",
            "Find bag under $10",
            "Which stores have stockout risk?",
        ],
    }
