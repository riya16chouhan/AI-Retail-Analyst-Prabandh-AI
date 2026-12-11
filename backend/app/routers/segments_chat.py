import re
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    AffinityRule,
    Customer,
    DemandForecast,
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


# Store assistant endpoint supporting analyst queries, live catalog search, and dynamic suggestions
chat_router = APIRouter(prefix="/api", tags=["Store Assistant"])

_SEMANTIC_SYNONYMS = {
    "medicine": ["tablet", "syrup", "capsule", "cream", "drop", "spray", "pill", "relief", "vitamin"],
    "meds": ["tablet", "syrup", "capsule", "cream", "drop", "spray", "pill", "relief"],
    "tablet": ["tab", "tablets", "pill", "pills", "capsule"],
    "pill": ["tablet", "tablets", "pills", "capsule"],
    "pain": ["pain", "relief", "ache", "fever", "paracetamol", "ibuprofen", "gel"],
    "fever": ["pain", "relief", "paracetamol", "syrup", "tablet"],
    "cold": ["cough", "nasal", "syrup", "allergy", "spray", "respiratory"],
    "cough": ["cough", "syrup", "respiratory", "throat"],
    "allergy": ["allergy", "nasal", "spray", "pills", "antihistamine"],
    "wound": ["antiseptic", "bandage", "first aid", "cream"],
    "firstaid": ["antiseptic", "bandage", "first aid", "cream"],
    "stomach": ["digestive", "antacid", "enzyme", "ors"],
    "digestion": ["digestive", "antacid", "enzyme"],
    "vitamin": ["vitamin", "calcium", "supplement", "supplements", "immunity"],
    "supplement": ["vitamin", "calcium", "supplements"],
    "eye": ["eye", "drops"],
    "saree": ["saree", "silk", "cotton", "chiffon", "georgette", "satin"],
    "ethnic": ["saree", "silk", "cotton", "kurta", "dupatta"],
    "chocolate": ["chocolate", "truffle", "cocoa", "praline", "cake", "bar"],
    "sweet": ["chocolate", "truffle", "cake", "cookie", "bakery"],
    "grocery": ["rice", "oil", "tea", "soap", "detergent", "milk", "bread"],
}


def _currency_symbol(user: User) -> str:
    return "₹" if (user.default_currency or "").upper() == "INR" else "$"


def _format_amt(user: User, value: float) -> str:
    sym = _currency_symbol(user)
    return f"{sym}{float(value or 0):,.2f}"


def _build_store_suggestions(db: Session, user: User) -> dict:
    """Build dynamic suggested queries grounded in the user's actual uploaded store catalog & data."""
    sym = _currency_symbol(user)
    cat_rows = (
        db.query(Product.category, func.count(Product.sku_id).label("cnt"))
        .filter(Product.user_id == user.user_id)
        .group_by(Product.category)
        .order_by(func.count(Product.sku_id).desc())
        .limit(4)
        .all()
    )
    categories = [r[0] for r in cat_rows if r[0]]

    sample_products = (
        db.query(Product.name, Product.current_price, Product.category)
        .filter(Product.user_id == user.user_id)
        .order_by(Product.current_price.asc())
        .limit(12)
        .all()
    )
    tx_count = (
        db.query(func.count(SalesTransaction.id))
        .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == False)
        .scalar()
        or 0
    )
    has_rules = db.query(AffinityRule.rule_id).filter(AffinityRule.user_id == user.user_id).first() is not None
    has_alerts = (
        db.query(OperationsAlert.alert_id)
        .filter(OperationsAlert.user_id == user.user_id, OperationsAlert.status != "resolved")
        .first()
        is not None
    )
    has_forecasts = db.query(DemandForecast.id).filter(DemandForecast.user_id == user.user_id).first() is not None
    has_customers = db.query(Customer.customer_id).filter(Customer.user_id == user.user_id).first() is not None

    suggestions: list[str] = []
    if sample_products:
        prices = sorted(float(p[1]) for p in sample_products if p[1] and p[1] > 0)
        mid_price = prices[len(prices) // 2] if prices else (100.0 if sym == "₹" else 10.0)
        nice_cap = max(5, int(round(mid_price / 10.0) * 10)) if mid_price >= 20 else max(5, int(round(mid_price)))
        suggestions.append(f"Show products under {sym}{nice_cap}")

        if len(categories) >= 2:
            suggestions.append(f"Find {categories[0]} or {categories[1]} items")
        elif len(categories) == 1:
            suggestions.append(f"Find {categories[0]} products")
        else:
            first_word = sample_products[0][0].split()[0]
            suggestions.append(f"Find {first_word} products")

    if tx_count > 0:
        suggestions.extend([
            "Top selling products by revenue",
            "Which products need restock?",
            "Which products need markdown?",
            "Show category revenue breakdown",
        ])
        if has_customers:
            suggestions.append("Show top customers")
        if has_forecasts:
            suggestions.append("Show 14-day demand forecast")
        if has_rules:
            suggestions.append("Show market basket bundles")
        if has_alerts:
            suggestions.append("Show active loss prevention alerts")
        else:
            suggestions.append("Show recent sales")
    else:
        suggestions.extend([
            "Which products need restock?",
            "Top performing stores by revenue",
            "Show all products in my store",
        ])

    # Deduplicate while preserving order and cap to 6 clean chips
    seen = set()
    unique_suggestions = []
    for s in suggestions:
        if s not in seen:
            seen.add(s)
            unique_suggestions.append(s)

    cat_preview = ", ".join(categories[:3]) if categories else (user.store_type or "your store")
    welcome = (
        f"Ask me anything about {user.business_name} ({user.store_type}): search {cat_preview} items, check prices, stockout risks, top sellers, customers, or bundles."
        if sample_products
        else f"Ask me anything about {user.business_name} ({user.store_type}). Upload your store CSV or add products in Store Overview so I can search your catalog and answer analytics questions."
    )
    return {
        "business_name": user.business_name,
        "store_type": user.store_type,
        "currency": user.default_currency or "USD",
        "categories": categories,
        "welcome_message": welcome,
        "suggested_queries": unique_suggestions[:6],
    }


@chat_router.get("/chat/suggestions")
def get_chat_suggestions(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Return dynamic Store Assistant welcome prompt and sample queries from the user's live data."""
    return _build_store_suggestions(db, user)


@chat_router.post("/chat")
def conversational_assistant(
    req: ChatRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Route queries to Retail Analyst insights (live DB + ML tables) or semantic Shopper catalog search."""
    msg = req.message.strip()
    low = msg.lower()
    sym = _currency_symbol(user)
    dynamic_chips = _build_store_suggestions(db, user)["suggested_queries"]

    price_constraint = bool(
        re.search(r"\b(under|below|less\s+than|cheaper\s+than|within|upto|up\s+to|above|over|more\s+than|between)\b", low)
    )
    analyst_keywords = [
        "stockout", "restock", "reorder", "replenish", "low stock", "out of stock",
        "shrinkage", "alert", "loss", "void", "return", "cancelled", "refund",
        "revenue", "sales", "selling", "sold", "top product", "best sell", "popular",
        "declin", "slow", "worst", "markdown", "pricing", "discount", "margin", "overstock",
        "forecast", "predict", "demand", "customer", "vip", "segment", "cluster", "buyer",
        "bundle", "bought together", "cross sell", "recent", "latest", "categor",
        "store", "performance", "summary", "overview",
    ]
    shopper_verbs = ("find ", "search ", "show gift", "buy ", "suggest item", "cheapest", "most expensive")

    if req.mode != "auto":
        mode = req.mode
    elif price_constraint or low.startswith(shopper_verbs) or ("items" in low and "low stock" not in low and "slow" not in low):
        mode = "shopper"
    elif any(k in low for k in analyst_keywords):
        mode = "analyst"
    else:
        mode = "shopper"

    if mode == "analyst":
        # 1. Stockout risk & low-inventory check
        if any(k in low for k in ("stockout", "restock", "reorder", "replenish", "low stock", "out of stock")):
            rows = (
                db.query(InventorySnapshot, Store.name, Product.name, Product.stock_code)
                .join(Store, InventorySnapshot.store_id == Store.store_id)
                .join(Product, InventorySnapshot.sku_id == Product.sku_id)
                .filter(
                    InventorySnapshot.user_id == user.user_id,
                    InventorySnapshot.on_hand_qty <= InventorySnapshot.reorder_point,
                )
                .order_by(InventorySnapshot.days_of_supply.asc())
                .limit(8)
                .all()
            )
            if not rows:
                rows = (
                    db.query(InventorySnapshot, Store.name, Product.name, Product.stock_code)
                    .join(Store, InventorySnapshot.store_id == Store.store_id)
                    .join(Product, InventorySnapshot.sku_id == Product.sku_id)
                    .filter(InventorySnapshot.user_id == user.user_id)
                    .order_by(InventorySnapshot.days_of_supply.asc())
                    .limit(6)
                    .all()
                )
                note_prefix = "All items are above Reorder Point. Lowest stock coverage SKUs:"
            else:
                note_prefix = None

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
                note_prefix
                if (note_prefix and data)
                else (
                    f"Found {len(data)} SKUs at or below Reorder Point. Top priority: {data[0]['product']} ({data[0]['on_hand']} left, {data[0]['days_of_supply']}d supply)."
                    if data
                    else f"No inventory items recorded yet for {user.business_name}."
                )
            )
            return {
                "mode": "analyst",
                "intent": "stockout_risk",
                "reply": reply,
                "data": data,
                "suggested_queries": dynamic_chips[:4],
            }

        # 2. Markdown / Pricing / Slow-moving inventory check
        if any(k in low for k in ("markdown", "pricing", "discount", "margin", "overstock")):
            rows = (
                db.query(Product, InventorySnapshot.on_hand_qty, InventorySnapshot.days_of_supply)
                .outerjoin(
                    InventorySnapshot,
                    (InventorySnapshot.sku_id == Product.sku_id) & (InventorySnapshot.user_id == user.user_id),
                )
                .filter(Product.user_id == user.user_id)
                .all()
            )
            candidates = []
            for p, on_hand, dos in rows:
                margin_pct = round(((p.current_price - p.unit_cost) / max(p.current_price, 0.01)) * 100, 1)
                dos_val = float(dos or 0.0)
                if dos_val > 45 or margin_pct < 20:
                    advice = "Clearance markdown (-12%)" if dos_val > 45 else "Margin uplift (+8%)"
                    suggested = round(p.current_price * (0.88 if dos_val > 45 else 1.08), 2)
                    candidates.append(
                        {
                            "sku": p.stock_code,
                            "product": p.name,
                            "current_price": p.current_price,
                            "suggested_price": suggested,
                            "margin_pct": f"{margin_pct}%",
                            "left_over_qty": int(on_hand or 0),
                            "advice": advice,
                        }
                    )
            if not candidates and rows:
                for p, on_hand, dos in sorted(rows, key=lambda x: float(x[2] or 0), reverse=True)[:6]:
                    margin_pct = round(((p.current_price - p.unit_cost) / max(p.current_price, 0.01)) * 100, 1)
                    candidates.append(
                        {
                            "sku": p.stock_code,
                            "product": p.name,
                            "current_price": p.current_price,
                            "margin_pct": f"{margin_pct}%",
                            "left_over_qty": int(on_hand or 0),
                            "days_of_supply": round(float(dos or 0), 1),
                        }
                    )
            return {
                "mode": "analyst",
                "intent": "pricing_markdown",
                "reply": (
                    f"Found {len(candidates)} products in {user.business_name} for pricing review."
                    if candidates
                    else f"No products available yet in {user.business_name}."
                ),
                "data": candidates[:8],
                "suggested_queries": dynamic_chips[:4],
            }

        # 3. Loss prevention / IsolationForest anomaly check
        if any(k in low for k in ("shrinkage", "loss", "alert")):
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
                "reply": (
                    f"There are {len(data)} active loss prevention & shrinkage alerts in {user.business_name}."
                    if data
                    else f"No open loss prevention alerts in {user.business_name} (run Train / Refresh AI Models once 8+ days of data are uploaded)."
                ),
                "data": data,
                "suggested_queries": dynamic_chips[:4],
            }

        # 4. Returns & cancelled invoices
        if any(k in low for k in ("return", "cancel", "refund", "void")):
            rows = (
                db.query(
                    Product.stock_code,
                    Product.name,
                    func.sum(SalesTransaction.qty).label("returned_units"),
                    func.count(SalesTransaction.id).label("return_count"),
                )
                .join(Product, SalesTransaction.sku_id == Product.sku_id)
                .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == True)
                .group_by(Product.sku_id, Product.stock_code, Product.name)
                .order_by(func.sum(SalesTransaction.qty).desc())
                .limit(8)
                .all()
            )
            data = [
                {
                    "sku": r.stock_code,
                    "product": r.name,
                    "returned_units": int(r.returned_units or 0),
                    "return_orders": int(r.return_count or 0),
                }
                for r in rows
            ]
            return {
                "mode": "analyst",
                "intent": "returns_analysis",
                "reply": (
                    f"Found {len(data)} products with recorded returns/cancellations in {user.business_name}."
                    if data
                    else f"Great news — no returned or cancelled orders recorded yet in {user.business_name}."
                ),
                "data": data,
                "suggested_queries": dynamic_chips[:4],
            }

        # 5. Market basket bundle recommendations (FP-Growth + live co-occurrence fallback)
        if any(k in low for k in ("bundle", "bought together", "cross sell")):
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
            if not data:
                # Co-occurring invoice pairs fallback when FP-Growth has not been trained yet
                txs = (
                    db.query(SalesTransaction.invoice_no, Product.name)
                    .join(Product, SalesTransaction.sku_id == Product.sku_id)
                    .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == False)
                    .limit(1500)
                    .all()
                )
                baskets: dict[str, list[str]] = {}
                for inv, pname in txs:
                    baskets.setdefault(inv, [])
                    if pname not in baskets[inv]:
                        baskets[inv].append(pname)
                pair_counts: dict[tuple[str, str], int] = {}
                for items in baskets.values():
                    items_sorted = sorted(items)
                    for i in range(len(items_sorted)):
                        for j in range(i + 1, len(items_sorted)):
                            pair_counts[(items_sorted[i], items_sorted[j])] = pair_counts.get((items_sorted[i], items_sorted[j]), 0) + 1
                top_pairs = sorted(pair_counts.items(), key=lambda x: x[1], reverse=True)[:6]
                data = [{"if_buys": a, "also_buys": b, "shared_orders": cnt} for (a, b), cnt in top_pairs]

            return {
                "mode": "analyst",
                "intent": "basket_recommendations",
                "reply": (
                    f"Top {len(data)} product pairs frequently bought together in {user.business_name}:"
                    if data
                    else f"No multi-item orders found yet for basket bundles in {user.business_name}."
                ),
                "data": data,
                "suggested_queries": dynamic_chips[:4],
            }

        # 6. Demand forecast summary (live DemandForecast table or moving-average fallback)
        if any(k in low for k in ("forecast", "predict", "demand")):
            rows = (
                db.query(
                    Product.stock_code,
                    Product.name,
                    func.sum(DemandForecast.predicted_qty).label("next_14d_units"),
                    func.max(DemandForecast.model_used).label("model"),
                )
                .join(Product, DemandForecast.sku_id == Product.sku_id)
                .filter(DemandForecast.user_id == user.user_id)
                .group_by(Product.sku_id, Product.stock_code, Product.name)
                .order_by(func.sum(DemandForecast.predicted_qty).desc())
                .limit(8)
                .all()
            )
            data = [
                {
                    "sku": r.stock_code,
                    "product": r.name,
                    "forecast_14d_units": round(float(r.next_14d_units or 0), 1),
                    "model": r.model,
                }
                for r in rows
            ]
            return {
                "mode": "analyst",
                "intent": "demand_forecast",
                "reply": (
                    f"14-day demand forecast summary for top {len(data)} SKUs in {user.business_name}:"
                    if data
                    else f"No saved forecast rows yet — click Train / Refresh My AI Models in My Store Data or check Forecast & Restock for MovingAvg estimates."
                ),
                "data": data,
                "suggested_queries": dynamic_chips[:4],
            }

        # 7. Customer segments / VIP buyers
        if any(k in low for k in ("customer", "vip", "segment", "cluster", "buyer")):
            custs = (
                db.query(Customer)
                .filter(Customer.user_id == user.user_id)
                .order_by(Customer.monetary.desc(), Customer.frequency.desc())
                .limit(8)
                .all()
            )
            data = [
                {
                    "customer": c.external_id,
                    "segment": c.segment_label,
                    "orders": c.frequency,
                    "total_spend": round(float(c.monetary or 0), 2),
                    "recency_days": c.recency_days,
                }
                for c in custs
            ]
            return {
                "mode": "analyst",
                "intent": "customer_segments",
                "reply": (
                    f"Top {len(data)} customers by spend in {user.business_name}:"
                    if data
                    else f"No tracked customer IDs yet in {user.business_name}."
                ),
                "data": data,
                "suggested_queries": dynamic_chips[:4],
            }

        # 8. Recent sales transactions
        if any(k in low for k in ("recent", "latest")):
            rows = (
                db.query(
                    SalesTransaction.tx_date,
                    SalesTransaction.invoice_no,
                    Product.stock_code,
                    Product.name,
                    SalesTransaction.qty,
                    SalesTransaction.total_amount,
                )
                .join(Product, SalesTransaction.sku_id == Product.sku_id)
                .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == False)
                .order_by(SalesTransaction.tx_date.desc(), SalesTransaction.id.desc())
                .limit(8)
                .all()
            )
            data = [
                {
                    "date": str(r.tx_date),
                    "invoice": r.invoice_no,
                    "sku": r.stock_code,
                    "product": r.name,
                    "qty": r.qty,
                    "amount": round(float(r.total_amount), 2),
                }
                for r in rows
            ]
            return {
                "mode": "analyst",
                "intent": "recent_sales",
                "reply": (
                    f"Latest {len(data)} recorded sales in {user.business_name}:"
                    if data
                    else f"No sales recorded yet in {user.business_name}."
                ),
                "data": data,
                "suggested_queries": dynamic_chips[:4],
            }

        # 9. Category revenue breakdown
        if "categor" in low:
            rows = (
                db.query(
                    Product.category,
                    func.sum(SalesTransaction.qty).label("units"),
                    func.sum(SalesTransaction.total_amount).label("revenue"),
                )
                .join(Product, SalesTransaction.sku_id == Product.sku_id)
                .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == False)
                .group_by(Product.category)
                .order_by(func.sum(SalesTransaction.total_amount).desc())
                .limit(10)
                .all()
            )
            data = [
                {"category": r.category, "units_sold": int(r.units or 0), "revenue": round(float(r.revenue or 0), 2)}
                for r in rows
            ]
            return {
                "mode": "analyst",
                "intent": "category_breakdown",
                "reply": (
                    f"Top category in {user.business_name} is {data[0]['category']} ({_format_amt(user, data[0]['revenue'])} across {data[0]['units_sold']:,} units)."
                    if data
                    else f"No category sales recorded yet in {user.business_name}."
                ),
                "data": data,
                "suggested_queries": dynamic_chips[:4],
            }

        # 10. Top selling / Slow-moving products
        if any(k in low for k in ("top product", "best sell", "most sold", "top sell", "popular", "declin", "slow", "worst", "product", "selling", "sold")):
            asc = any(k in low for k in ("declin", "slow", "worst", "least"))
            order_col = func.sum(SalesTransaction.qty).asc() if asc else func.sum(SalesTransaction.total_amount).desc()
            rows = (
                db.query(
                    Product.stock_code,
                    Product.name,
                    Product.category,
                    func.sum(SalesTransaction.qty).label("units"),
                    func.sum(SalesTransaction.total_amount).label("revenue"),
                )
                .join(Product, SalesTransaction.sku_id == Product.sku_id)
                .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == False)
                .group_by(Product.sku_id, Product.stock_code, Product.name, Product.category)
                .order_by(order_col)
                .limit(8)
                .all()
            )
            data = [
                {
                    "sku": r.stock_code,
                    "product": r.name,
                    "category": r.category,
                    "units_sold": int(r.units or 0),
                    "revenue": round(float(r.revenue or 0), 2),
                }
                for r in rows
            ]
            label = "slowest-selling" if asc else "top-selling"
            reply = (
                f"Here are the {len(data)} {label} products in {user.business_name} (top item: {data[0]['product']} with {_format_amt(user, data[0]['revenue'])})."
                if data
                else f"No sales transactions uploaded yet for {user.business_name}."
            )
            return {
                "mode": "analyst",
                "intent": "slow_products" if asc else "top_products",
                "reply": reply,
                "data": data,
                "suggested_queries": dynamic_chips[:4],
            }

        # 11. Default analyst summary: store revenue ranking
        rows = (
            db.query(Store.name, Store.tier, func.sum(SalesTransaction.total_amount).label("rev"), func.sum(SalesTransaction.qty).label("units"))
            .join(SalesTransaction, Store.store_id == SalesTransaction.store_id)
            .filter(Store.user_id == user.user_id, SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == False)
            .group_by(Store.store_id)
            .order_by(func.sum(SalesTransaction.total_amount).desc())
            .all()
        )
        data = [{"store": r.name, "tier": r.tier, "units_sold": int(r.units or 0), "revenue": round(float(r.rev), 2)} for r in rows]
        return {
            "mode": "analyst",
            "intent": "store_revenue",
            "reply": (
                f"Top store is {data[0]['store']} with {_format_amt(user, data[0]['revenue'])} in verified revenue ({data[0]['units_sold']:,} units sold)."
                if data
                else f"No sales data uploaded yet for {user.business_name}."
            ),
            "data": data,
            "suggested_queries": dynamic_chips[:4],
        }

    # Shopper & Semantic Catalog Search Mode across uploaded Name, Category, Sub-Category, and StockCode
    between_match = re.search(r"between\s*[₹$]?(\d+(?:\.\d+)?)\s*(?:and|to|-)\s*[₹$]?(\d+(?:\.\d+)?)", low)
    under_match = re.search(r"(?:under|below|less\s+than|cheaper\s+than|within|upto|up\s+to|max)\s*(?:rs\.?|inr|usd|[₹$])?\s*(\d+(?:\.\d+)?)", low)
    above_match = re.search(r"(?:above|over|more\s+than|greater\s+than|min)\s*(?:rs\.?|inr|usd|[₹$])?\s*(\d+(?:\.\d+)?)", low)

    min_price = float(between_match.group(1)) if between_match else (float(above_match.group(1)) if above_match else None)
    max_price = float(between_match.group(2)) if between_match else (float(under_match.group(1)) if under_match else None)

    cleaned = re.sub(
        r"\b(show|find|search|recommend|suggest|give|get|list|me|for|my|all|products|product|items|item|ideas|gift|gifts|under|below|less|than|cheaper|within|upto|up|to|above|over|more|greater|between|and|or|the|a|an|in|of|with|by|price|rs|inr|usd)\b",
        " ",
        low,
    )
    cleaned = re.sub(r"[₹$,]?\d+(?:\.\d+)?", " ", cleaned)
    raw_tokens = [re.sub(r"[^a-z0-9]", "", t) for t in cleaned.split()]
    tokens = [t for t in raw_tokens if len(t) >= 2]

    # Expand domain synonyms so natural queries match uploaded store items cleanly
    expanded_tokens: list[str] = []
    for t in tokens:
        expanded_tokens.append(t)
        for syn in _SEMANTIC_SYNONYMS.get(t, []):
            if syn not in expanded_tokens:
                expanded_tokens.append(syn)
        if t.endswith("s") and len(t) > 3 and t[:-1] not in expanded_tokens:
            expanded_tokens.append(t[:-1])

    q = (
        db.query(Product, InventorySnapshot.on_hand_qty)
        .outerjoin(
            InventorySnapshot,
            (InventorySnapshot.sku_id == Product.sku_id) & (InventorySnapshot.user_id == user.user_id),
        )
        .filter(Product.user_id == user.user_id)
    )
    if min_price is not None:
        q = q.filter(Product.current_price >= min_price)
    if max_price is not None:
        q = q.filter(Product.current_price <= max_price)

    rows = q.all()
    if expanded_tokens:
        scored = []
        for p, on_hand in rows:
            haystack = f"{p.name} {p.category} {p.sub_category} {p.stock_code}".lower()
            exact_hits = sum(2 for t in tokens if t in haystack)
            syn_hits = sum(1 for t in expanded_tokens if t in haystack)
            score = exact_hits + syn_hits
            if score > 0:
                scored.append((score, p, on_hand))
        scored.sort(key=lambda item: (-item[0], item[1].current_price))
        matched = [(p, on_hand) for _, p, on_hand in scored[:8]]
    else:
        matched = []

    fallback_used = False
    if not matched:
        fallback_used = True
        sort_desc = any(k in low for k in ("expensive", "highest", "premium", "costly"))
        ordered = sorted(rows, key=lambda item: item[0].current_price, reverse=sort_desc)
        matched = ordered[:8]

    data = [
        {
            "sku_id": p.sku_id,
            "stock_code": p.stock_code,
            "name": p.name,
            "category": p.category,
            f"price ({user.default_currency or 'USD'})": p.current_price,
            "stock_qty": int(on_hand or 0),
        }
        for p, on_hand in matched
    ]
    if not rows:
        reply = f"No products found yet in {user.business_name}. Upload a CSV or add products in Store Overview first."
    elif fallback_used and tokens:
        reply = f'No exact match for "{msg}", showing {len(data)} available products in {user.business_name}:'
    else:
        reply = f'Found {len(data)} matching products in {user.business_name} for "{msg}":'

    return {
        "mode": "shopper",
        "intent": "product_search",
        "reply": reply,
        "data": data,
        "suggested_queries": dynamic_chips[:4],
    }
