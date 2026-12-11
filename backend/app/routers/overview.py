import csv
import gc
import io
import json
from collections import OrderedDict
from datetime import date, timedelta
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    AffinityRule,
    Customer,
    InventorySnapshot,
    ModelMetric,
    OperationsAlert,
    Product,
    ReplenishmentOrder,
    SalesTransaction,
    Store,
    User,
)
from app.routers.auth import get_active_user
from app.schemas import ProductCreateRequest

router = APIRouter(prefix="/api/overview", tags=["Overview & Metadata"])

# Compact LRU-bounded per-user daily rollup cache (caps peak RAM on 512MB cloud tier)
_ROLLUP_CACHE: OrderedDict[int, pd.DataFrame] = OrderedDict()
_MAX_ROLLUP_USERS = 2

_EMPTY_ROLLUP_COLS = [
    "tx_date",
    "store_id",
    "sku_id",
    "is_cancelled",
    "country",
    "qty",
    "revenue",
    "tx_lines",
    "stock_code",
    "product_name",
    "category",
    "ym",
]


def _set_rollup_cache(user_id: int, df: pd.DataFrame) -> None:
    if user_id in _ROLLUP_CACHE:
        _ROLLUP_CACHE.move_to_end(user_id)
    _ROLLUP_CACHE[user_id] = df
    while len(_ROLLUP_CACHE) > _MAX_ROLLUP_USERS:
        _ROLLUP_CACHE.popitem(last=False)
        gc.collect()


def invalidate_user_rollup(user_id: int) -> None:
    """Clear the cached rollup DataFrame after a user imports data or logs a sale."""
    _ROLLUP_CACHE.pop(user_id, None)
    gc.collect()


def get_rollup_df(db: Session, user_id: int = 1) -> pd.DataFrame:
    """Build or return the cached daily sales DataFrame for fast filter queries."""
    cached = _ROLLUP_CACHE.get(user_id)
    if cached is not None:
        _ROLLUP_CACHE.move_to_end(user_id)
        return cached

    rows = (
        db.query(
            SalesTransaction.tx_date,
            SalesTransaction.store_id,
            SalesTransaction.sku_id,
            SalesTransaction.is_cancelled,
            func.coalesce(Customer.country, Store.country).label("country"),
            func.sum(SalesTransaction.qty).label("qty"),
            func.sum(SalesTransaction.total_amount).label("revenue"),
            func.count(SalesTransaction.id).label("tx_lines"),
        )
        .join(Store, SalesTransaction.store_id == Store.store_id)
        .outerjoin(Customer, SalesTransaction.customer_id == Customer.customer_id)
        .filter(SalesTransaction.user_id == user_id)
        .group_by(
            SalesTransaction.tx_date,
            SalesTransaction.store_id,
            SalesTransaction.sku_id,
            SalesTransaction.is_cancelled,
            func.coalesce(Customer.country, Store.country),
        )
        .all()
    )
    if not rows:
        empty_df = pd.DataFrame(columns=_EMPTY_ROLLUP_COLS)
        _set_rollup_cache(user_id, empty_df)
        return empty_df

    df = pd.DataFrame(
        rows,
        columns=["tx_date", "store_id", "sku_id", "is_cancelled", "country", "qty", "revenue", "tx_lines"],
    )
    del rows
    prod_df = pd.DataFrame(
        db.query(Product.sku_id, Product.stock_code, Product.name, Product.category)
        .filter(Product.user_id == user_id)
        .all(),
        columns=["sku_id", "stock_code", "product_name", "category"],
    )
    df = df.merge(prod_df, on="sku_id", how="left")
    del prod_df
    df["ym"] = pd.to_datetime(df["tx_date"]).dt.strftime("%Y-%m")
    df["qty"] = df["qty"].astype("int32")
    df["revenue"] = df["revenue"].astype("float32")
    df["tx_lines"] = df["tx_lines"].astype("int32")
    _set_rollup_cache(user_id, df)
    return df


@router.get("/filters")
def get_filters(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    df = get_rollup_df(db, user_id=user.user_id)
    min_dt = str(df["tx_date"].min()) if not df.empty else ""
    max_dt = str(df["tx_date"].max()) if not df.empty else ""
    categories = sorted(df["category"].dropna().unique().tolist()) if not df.empty else sorted(
        {
            c[0]
            for c in db.query(Product.category).filter(Product.user_id == user.user_id).all()
            if c[0]
        }
    )
    countries = sorted(df["country"].dropna().unique().tolist()) if not df.empty else sorted(
        {
            s[0]
            for s in db.query(Store.country).filter(Store.user_id == user.user_id).all()
            if s[0]
        }
    )
    products = (
        db.query(Product.sku_id, Product.stock_code, Product.name, Product.category)
        .filter(Product.user_id == user.user_id)
        .order_by(Product.name)
        .all()
    )
    return {
        "min_date": min_dt,
        "max_date": max_dt,
        "categories": categories,
        "countries": countries,
        "products": [
            {"sku_id": p.sku_id, "stock_code": p.stock_code, "name": p.name, "category": p.category}
            for p in products
        ],
    }


@router.get("/kpis")
def get_executive_kpis(
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    sku_id: int | None = Query(default=None),
    category: str = Query(default=""),
    country: str = Query(default=""),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    df = get_rollup_df(db, user_id=user.user_id)
    sub = df
    if not sub.empty:
        if start_date:
            sub = sub[sub["tx_date"] >= start_date]
        if end_date:
            sub = sub[sub["tx_date"] <= end_date]
        if sku_id:
            sub = sub[sub["sku_id"] == sku_id]
        if category:
            sub = sub[sub["category"] == category]
        if country:
            sub = sub[sub["country"] == country]

    valid = sub[~sub["is_cancelled"]] if not sub.empty else sub
    total_revenue = round(float(valid["revenue"].sum()), 2) if not valid.empty else 0.0
    total_units = int(valid["qty"].sum()) if not valid.empty else 0
    total_tx = int(valid["tx_lines"].sum()) if not valid.empty else 0

    stores = db.query(Store).filter(Store.user_id == user.user_id).order_by(Store.store_id).all()
    store_count = len(stores)
    sku_count = db.query(func.count(Product.sku_id)).filter(Product.user_id == user.user_id).scalar() or 0
    stockout_risk_count = (
        db.query(func.count(InventorySnapshot.id))
        .filter(
            InventorySnapshot.user_id == user.user_id,
            InventorySnapshot.on_hand_qty <= InventorySnapshot.reorder_point,
        )
        .scalar()
        or 0
    )
    open_alerts_count = (
        db.query(func.count(OperationsAlert.alert_id))
        .filter(OperationsAlert.user_id == user.user_id, OperationsAlert.status != "resolved")
        .scalar()
        or 0
    )
    dead_stock_val = (
        db.query(func.coalesce(func.sum(InventorySnapshot.on_hand_qty * Product.unit_cost), 0.0))
        .join(Product, InventorySnapshot.sku_id == Product.sku_id)
        .filter(InventorySnapshot.user_id == user.user_id, InventorySnapshot.days_of_supply >= 45)
        .scalar()
        or 0.0
    )

    if not valid.empty:
        monthly_grp = (
            valid.groupby("ym", as_index=False)
            .agg(revenue=("revenue", "sum"), units=("qty", "sum"))
            .sort_values("ym")
        )
        monthly_trend = [
            {"month": r.ym, "revenue": round(float(r.revenue), 2), "units": int(r.units)}
            for r in monthly_grp.itertuples(index=False)
        ]

        cat_grp = (
            valid.groupby("category", as_index=False)
            .agg(revenue=("revenue", "sum"), units=("qty", "sum"))
            .sort_values("revenue", ascending=False)
        )
        category_breakdown = [
            {"category": r.category, "revenue": round(float(r.revenue), 2), "units": int(r.units)}
            for r in cat_grp.itertuples(index=False)
        ]
        st_rev = valid.groupby("store_id")["revenue"].sum().to_dict()
        st_voids = sub[sub["is_cancelled"]].groupby("store_id")["tx_lines"].sum().to_dict()
        st_tot = sub.groupby("store_id")["tx_lines"].sum().to_dict()
    else:
        monthly_trend = []
        category_breakdown = []
        st_rev = {}
        st_voids = {}
        st_tot = {}

    store_performance = sorted(
        [
            {
                "store_id": st.store_id,
                "store_code": st.store_code,
                "name": st.name,
                "tier": st.tier,
                "region": st.region,
                "revenue": round(float(st_rev.get(st.store_id, 0.0)), 2),
                "void_rate_pct": round(
                    (float(st_voids.get(st.store_id, 0)) / max(int(st_tot.get(st.store_id, 1)), 1)) * 100.0,
                    2,
                ),
            }
            for st in stores
        ],
        key=lambda x: x["revenue"],
        reverse=True,
    )

    top_prods = (
        valid.groupby(["stock_code", "product_name"], as_index=False)
        .agg(rev=("revenue", "sum"), units=("qty", "sum"))
        .sort_values("rev", ascending=False)
        .head(3)
        if not valid.empty
        else pd.DataFrame()
    )

    # Identify products whose sales volume dropped from the first half to the second half of the selected window
    declining_list = []
    if not valid.empty:
        d_min, d_max = valid["tx_date"].min(), valid["tx_date"].max()
        if d_max > d_min:
            mid_dt = d_min + timedelta(days=max(1, (d_max - d_min).days // 2))
            h1 = valid[valid["tx_date"] <= mid_dt].groupby(["stock_code", "product_name"])["qty"].sum()
            h2 = valid[valid["tx_date"] > mid_dt].groupby(["stock_code", "product_name"])["qty"].sum()
            for idx_key, h1_q in h1.items():
                h2_q = int(h2.get(idx_key, 0))
                h1_i = int(h1_q)
                if h1_i >= 10 and h2_q < h1_i:
                    declining_list.append(
                        {
                            "stock_code": idx_key[0],
                            "name": idx_key[1],
                            "h1_qty": h1_i,
                            "h2_qty": h2_q,
                            "drop_pct": round(((h1_i - h2_q) / h1_i) * 100.0, 1),
                        }
                    )
            declining_list.sort(key=lambda x: x["drop_pct"], reverse=True)
            declining_list = declining_list[:3]

    # Fetch top revenue customers and low-coverage SKUs for quick insights
    cust_q = db.query(Customer).filter(Customer.user_id == user.user_id, Customer.frequency > 0)
    if country:
        cust_q = cust_q.filter(Customer.country == country)
    top_custs = cust_q.order_by(Customer.monetary.desc()).limit(3).all()

    attn_rows = (
        db.query(Product.stock_code, Product.name, func.min(InventorySnapshot.days_of_supply).label("min_dos"))
        .join(Product, InventorySnapshot.sku_id == Product.sku_id)
        .filter(
            InventorySnapshot.user_id == user.user_id,
            InventorySnapshot.on_hand_qty <= InventorySnapshot.reorder_point,
        )
        .group_by(Product.sku_id)
        .order_by(func.min(InventorySnapshot.days_of_supply).asc())
        .limit(3)
        .all()
    )

    insights = {
        "max_revenue": (
            "Top revenue drivers: "
            + ", ".join(
                f"[{r.stock_code}] {r.product_name} (${r.rev:,.0f}, {int(r.units):,} units)"
                for r in top_prods.itertuples(index=False)
            )
            if not top_prods.empty
            else "No product sales uploaded yet. Visit My Store Data to upload your store CSV or record a sale."
        ),
        "declining_sales": (
            "Sharpest sales declines (H1 vs H2): "
            + ", ".join(
                f"[{d['stock_code']}] {d['name']} (-{d['drop_pct']}%: {d['h1_qty']} -> {d['h2_qty']} units)"
                for d in declining_list
            )
            if declining_list
            else "No significant declining SKUs detected in the selected window."
        ),
        "valuable_customers": (
            "Most valuable customers: "
            + ", ".join(
                f"#{c.external_id} ({c.segment_label}, ${c.monetary:,.0f} across {c.frequency} orders)"
                for c in top_custs
            )
            if top_custs
            else "No customer records yet for the selected filter."
        ),
        "needs_attention": (
            "Products needing immediate stock attention: "
            + ", ".join(
                f"[{a.stock_code}] {a.name} (lowest store cover: {round(float(a.min_dos), 1)} days)"
                for a in attn_rows
            )
            if attn_rows
            else "All monitored SKUs have healthy coverage."
        ),
    }

    insights_structured = {
        "max_revenue": [
            {"stock_code": r.stock_code, "name": r.product_name, "revenue": round(float(r.rev), 2), "units": int(r.units)}
            for r in top_prods.itertuples(index=False)
        ] if not top_prods.empty else [],
        "declining_sales": declining_list,
        "valuable_customers": [
            {"external_id": c.external_id, "segment": c.segment_label, "monetary": round(float(c.monetary), 2), "frequency": int(c.frequency)}
            for c in top_custs
        ],
        "needs_attention": [
            {"stock_code": a.stock_code, "name": a.name, "min_dos": round(float(a.min_dos), 1)}
            for a in attn_rows
        ],
    }

    return {
        "kpis": {
            "total_revenue": total_revenue,
            "total_units": total_units,
            "total_transactions": total_tx,
            "store_count": int(store_count),
            "sku_count": int(sku_count),
            "stockout_risk_count": int(stockout_risk_count),
            "open_alerts_count": int(open_alerts_count),
            "dead_stock_value": round(float(dead_stock_val), 2),
        },
        "monthly_trend": monthly_trend,
        "category_breakdown": category_breakdown,
        "store_performance": store_performance,
        "automated_insights": insights,
        "insights_structured": insights_structured,
    }


@router.get("/product-details")
def search_product_details(
    q: str = Query(default=""),
    sku_id: int | None = Query(default=None),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    query = db.query(Product).filter(Product.user_id == user.user_id)
    if sku_id:
        matches = query.filter(Product.sku_id == sku_id).all()
    elif q.strip():
        term = q.strip()
        if term.isdigit():
            matches = (
                query.filter(
                    (Product.sku_id == int(term))
                    | Product.stock_code.ilike(f"%{term}%")
                    | Product.name.ilike(f"%{term}%")
                )
                .limit(15)
                .all()
            )
        else:
            matches = (
                query.filter(Product.stock_code.ilike(f"%{term}%") | Product.name.ilike(f"%{term}%"))
                .limit(15)
                .all()
            )
    else:
        matches = query.order_by(Product.sku_id).limit(15).all()

    if not matches:
        return {"matches": [], "selected": None}

    # Aggregate purchase frequency, net units, returns, and revenue for the primary match
    target = matches[0]
    agg = (
        db.query(
            func.count(
                func.distinct(case((SalesTransaction.is_cancelled == False, SalesTransaction.invoice_no), else_=None))
            ).label("purchase_frequency"),
            func.coalesce(func.sum(case((SalesTransaction.is_cancelled == False, SalesTransaction.qty), else_=0)), 0).label(
                "total_qty_sold"
            ),
            func.coalesce(func.sum(case((SalesTransaction.is_cancelled == True, SalesTransaction.qty), else_=0)), 0).label(
                "cancelled_qty"
            ),
            func.coalesce(
                func.sum(case((SalesTransaction.is_cancelled == False, SalesTransaction.total_amount), else_=0.0)),
                0.0,
            ).label("revenue_generated"),
            func.min(SalesTransaction.tx_date).label("first_sale"),
            func.max(SalesTransaction.tx_date).label("last_sale"),
        )
        .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.sku_id == target.sku_id)
        .one()
    )
    avg_dos = (
        db.query(func.avg(InventorySnapshot.days_of_supply))
        .filter(InventorySnapshot.user_id == user.user_id, InventorySnapshot.sku_id == target.sku_id)
        .scalar()
        or 0.0
    )
    also_bought = (
        db.query(AffinityRule)
        .filter(AffinityRule.user_id == user.user_id, AffinityRule.antecedent_code == target.stock_code)
        .order_by(AffinityRule.lift.desc())
        .limit(4)
        .all()
    )

    freq = int(agg.purchase_frequency or 0)
    span_days = max(1, (agg.last_sale - agg.first_sale).days) if (agg.first_sale and agg.last_sale) else 365
    avg_days_between = round(span_days / max(freq, 1), 1)

    return {
        "matches": [
            {
                "sku_id": m.sku_id,
                "stock_code": m.stock_code,
                "name": m.name,
                "category": m.category,
                "current_price": m.current_price,
            }
            for m in matches
        ],
        "selected": {
            "sku_id": target.sku_id,
            "stock_code": target.stock_code,
            "name": target.name,
            "category": target.category,
            "sub_category": target.sub_category,
            "current_price": target.current_price,
            "unit_cost": target.unit_cost,
            "purchase_frequency": freq,
            "avg_days_between_orders": avg_days_between,
            "total_qty_sold": int(agg.total_qty_sold or 0),
            "cancelled_qty": int(agg.cancelled_qty or 0),
            "revenue_generated": round(float(agg.revenue_generated or 0.0), 2),
            "avg_days_of_supply": round(float(avg_dos), 1),
            "also_bought": [
                {"stock_code": r.consequent_code, "name": r.consequent_name, "lift": r.lift} for r in also_bought
            ],
        },
    }


@router.get("/stores")
def list_stores(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """List store branches owned by the signed-in user."""
    return [
        {
            "store_id": s.store_id,
            "store_code": s.store_code,
            "name": s.name,
            "region": s.region,
            "country": s.country,
            "tier": s.tier,
            "square_footage": s.square_footage,
        }
        for s in db.query(Store).filter(Store.user_id == user.user_id).order_by(Store.store_id).all()
    ]


@router.get("/products")
def list_products(
    q: str = Query(default=""),
    category: str = Query(default=""),
    limit: int = Query(default=60, le=250),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    query = db.query(Product).filter(Product.user_id == user.user_id)
    if q:
        query = query.filter(Product.name.ilike(f"%{q}%") | Product.stock_code.ilike(f"%{q}%"))
    if category:
        query = query.filter(Product.category == category)
    return [
        {
            "sku_id": p.sku_id,
            "stock_code": p.stock_code,
            "name": p.name,
            "category": p.category,
            "sub_category": p.sub_category,
            "unit_cost": p.unit_cost,
            "base_price": p.base_price,
            "current_price": p.current_price,
        }
        for p in query.order_by(Product.sku_id).limit(limit).all()
    ]


@router.post("/products")
def add_product_to_store(
    req: ProductCreateRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Add a new product to the user's catalog and initialize its store inventory snapshot in MySQL."""
    code = req.stock_code.strip().upper()
    if db.query(Product).filter(Product.user_id == user.user_id, Product.stock_code == code).first():
        raise HTTPException(status_code=409, detail=f"Product with StockCode '{code}' already exists in your store.")

    store = db.query(Store).filter(Store.user_id == user.user_id, Store.store_id == req.store_id).first()
    if not store:
        raise HTTPException(status_code=404, detail="Selected store not found in your account.")

    prod = Product(
        user_id=user.user_id,
        stock_code=code,
        name=req.name.strip(),
        category=req.category.strip(),
        sub_category=req.sub_category.strip() or "General",
        unit_cost=round(req.unit_cost, 2),
        base_price=round(req.base_price, 2),
        current_price=round(req.base_price, 2),
        elasticity=-1.2,
        lifecycle_stage="launch",
        supplier_lead_time_days=req.supplier_lead_time_days,
        shelf_life_days=180,
        abc_class="B",
        xyz_class="Y",
    )
    db.add(prod)
    db.commit()
    db.refresh(prod)

    est_dos = round(req.initial_stock_qty / max(req.reorder_point / max(req.supplier_lead_time_days, 1), 1.0), 1)
    inv = InventorySnapshot(
        user_id=user.user_id,
        snapshot_date=date.today(),
        store_id=store.store_id,
        sku_id=prod.sku_id,
        on_hand_qty=req.initial_stock_qty,
        on_order_qty=0,
        physical_count_qty=req.initial_stock_qty,
        reorder_point=req.reorder_point,
        safety_stock=req.safety_stock,
        days_of_supply=est_dos,
    )
    db.add(inv)
    db.commit()

    return {
        "sku_id": prod.sku_id,
        "stock_code": prod.stock_code,
        "name": prod.name,
        "category": prod.category,
        "store_id": store.store_id,
        "store_name": store.name,
        "initial_stock_qty": inv.on_hand_qty,
        "current_price": prod.current_price,
    }


@router.get("/recent-sales")
def get_recent_sold_products(
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    sku_id: int | None = Query(default=None),
    category: str = Query(default=""),
    country: str = Query(default=""),
    limit: int = Query(default=15, ge=1, le=50),
    include_returns: bool = Query(default=False),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Return the latest sold products (ordered newest first) matching optional filters."""
    q = (
        db.query(
            SalesTransaction.id,
            SalesTransaction.tx_date,
            SalesTransaction.invoice_no,
            SalesTransaction.qty,
            SalesTransaction.unit_price,
            SalesTransaction.total_amount,
            SalesTransaction.is_cancelled,
            Product.sku_id,
            Product.stock_code,
            Product.name.label("product_name"),
            Product.category,
            Store.name.label("store_name"),
            func.coalesce(Customer.external_id, "Walk-in").label("customer_code"),
            func.coalesce(Customer.country, Store.country).label("market"),
        )
        .join(Product, SalesTransaction.sku_id == Product.sku_id)
        .join(Store, SalesTransaction.store_id == Store.store_id)
        .outerjoin(Customer, SalesTransaction.customer_id == Customer.customer_id)
        .filter(SalesTransaction.user_id == user.user_id)
    )
    if not include_returns:
        q = q.filter(SalesTransaction.is_cancelled == False)
    if start_date:
        q = q.filter(SalesTransaction.tx_date >= start_date)
    if end_date:
        q = q.filter(SalesTransaction.tx_date <= end_date)
    if sku_id:
        q = q.filter(SalesTransaction.sku_id == sku_id)
    if category:
        q = q.filter(Product.category == category)
    if country:
        q = q.filter(func.coalesce(Customer.country, Store.country) == country)

    rows = q.order_by(SalesTransaction.tx_date.desc(), SalesTransaction.id.desc()).limit(limit).all()
    return [
        {
            "tx_id": r.id,
            "tx_date": str(r.tx_date),
            "invoice_no": r.invoice_no,
            "sku_id": r.sku_id,
            "stock_code": r.stock_code,
            "product_name": r.product_name,
            "category": r.category,
            "store_name": r.store_name,
            "customer_code": r.customer_code,
            "market": r.market,
            "qty": int(r.qty),
            "unit_price": round(float(r.unit_price), 2),
            "total_amount": round(float(r.total_amount), 2),
            "is_cancelled": bool(r.is_cancelled),
        }
        for r in rows
    ]


@router.get("/models")
def get_model_metrics(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    latest_by_mod = {}
    for m in (
        db.query(ModelMetric)
        .filter(ModelMetric.user_id == user.user_id)
        .order_by(ModelMetric.id.asc())
        .all()
    ):
        latest_by_mod[m.module_name] = m
    return [
        {
            "id": m.id,
            "module_name": m.module_name,
            "model_name": m.model_name,
            "metric_name": m.metric_name,
            "metric_value": m.metric_value,
            "details": json.loads(m.details_json) if m.details_json else {},
            "trained_at": m.trained_at.isoformat(),
        }
        for m in sorted(latest_by_mod.values(), key=lambda r: r.module_name)
    ]


@router.get("/export/replenishment")
def export_replenishment_csv(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(ReplenishmentOrder, Store.name, Product.stock_code, Product.name)
        .join(Store, ReplenishmentOrder.store_id == Store.store_id)
        .join(Product, ReplenishmentOrder.sku_id == Product.sku_id)
        .filter(ReplenishmentOrder.user_id == user.user_id)
        .order_by(ReplenishmentOrder.created_at.desc())
        .all()
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["PO_ID", "Store", "Stock_Code", "Product", "Current_Stock", "Reorder_Point", "Safety_Stock", "Order_Qty", "Est_Cost", "Status"]
    )
    for po, store_name, code, prod_name in rows:
        writer.writerow(
            [po.po_id, store_name, code, prod_name, po.current_stock, po.reorder_point, po.safety_stock, po.recommended_qty, po.estimated_cost, po.status]
        )
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=replenishment_orders.csv"},
    )


@router.get("/currency/convert")
def convert_currency(
    amount: float = Query(..., ge=0),
    from_currency: str = Query(default="INR", pattern="^(INR|USD)$"),
    to_currency: str = Query(default="USD", pattern="^(INR|USD)$"),
    usd_to_inr_rate: float = Query(default=84.5, gt=0),
):
    if from_currency == to_currency:
        converted = amount
    elif from_currency == "INR" and to_currency == "USD":
        converted = amount / usd_to_inr_rate
    else:
        converted = amount * usd_to_inr_rate
    return {
        "amount": round(amount, 2),
        "from_currency": from_currency,
        "to_currency": to_currency,
        "usd_to_inr_rate": usd_to_inr_rate,
        "converted_amount": round(converted, 2),
    }
