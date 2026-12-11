import gc
import io
import re
from datetime import date, datetime
from typing import Optional

import pandas as pd
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import SessionLocal, get_db
from app.models import (
    Customer,
    InventorySnapshot,
    ModelMetric,
    Product,
    SalesTransaction,
    Store,
    User,
)
from app.routers.auth import get_active_user
from app.schemas import RecordSaleRequest
from ml_pipeline.train_anomaly import train_anomaly_models
from ml_pipeline.train_demand import train_demand_models
from ml_pipeline.train_segmentation import train_segmentation_and_affinity

router = APIRouter(prefix="/api/store-data", tags=["Store Data & Personal Training"])

# Default template samples tailored to each supported store type
_SAMPLE_ROWS_BY_TYPE = {
    "Chocolate / Bakery Shop": [
        ("INV-1001", "2026-01-05", "CHOC-DARK-70", "Belgian Dark Chocolate Bar 70%", "Dark Chocolates", 12, 180.0, "CUST-101", "India", 85),
        ("INV-1001", "2026-01-05", "CHOC-TRUF-BX", "Hazelnut Truffle Box (12pc)", "Gift Boxes", 6, 450.0, "CUST-101", "India", 40),
        ("INV-1002", "2026-01-06", "CAKE-CHOC-500", "Dutch Truffle Cake 500g", "Cakes & Pastries", 4, 620.0, "CUST-102", "India", 20),
        ("INV-1003", "2026-01-07", "CHOC-MILK-BAR", "Roasted Almond Milk Bar", "Milk Chocolates", 15, 140.0, "CUST-103", "India", 110),
        ("INV-1004", "2026-01-08", "HOT-COCOA-MX", "Artisan Hot Cocoa Mix", "Beverages", 8, 260.0, "CUST-101", "India", 55),
    ],
    "Medical / Pharmacy": [
        ("RX-2001", "2026-01-05", "MED-PARA-500", "Paracetamol 500mg Strip (15 Tabs)", "Pain & Fever", 20, 32.0, "PAT-101", "India", 240),
        ("RX-2001", "2026-01-05", "MED-VITC-1000", "Vitamin C Chewable Tablets", "Vitamins & Supplements", 10, 145.0, "PAT-101", "India", 95),
        ("RX-2002", "2026-01-06", "MED-SYR-COUGH", "Herbal Cough Relief Syrup 100ml", "Cold & Cough", 8, 115.0, "PAT-102", "India", 70),
        ("RX-2003", "2026-01-07", "MED-SAN-500", "Antiseptic Hand Rub 500ml", "First Aid & Hygiene", 6, 180.0, "PAT-103", "India", 60),
        ("RX-2004", "2026-01-08", "MED-ORS-PKT", "Oral Rehydration Salts Sachet", "Digestive Care", 25, 22.0, "PAT-101", "India", 300),
    ],
    "General Store": [
        ("POS-3001", "2026-01-05", "GEN-RICE-5KG", "Basmati Rice Premium 5kg", "Staples & Grains", 8, 540.0, "WALK-101", "India", 65),
        ("POS-3001", "2026-01-05", "GEN-OIL-1L", "Cold Pressed Sunflower Oil 1L", "Cooking Oils", 10, 165.0, "WALK-101", "India", 90),
        ("POS-3002", "2026-01-06", "GEN-TEA-500", "Assam CTC Leaf Tea 500g", "Beverages", 14, 245.0, "WALK-102", "India", 75),
        ("POS-3003", "2026-01-07", "GEN-SOAP-4PK", "Herbal Bath Soap Pack of 4", "Personal Care", 12, 160.0, "WALK-103", "India", 110),
        ("POS-3004", "2026-01-08", "GEN-DET-1KG", "Matic Laundry Detergent 1kg", "Home Care", 9, 210.0, "WALK-101", "India", 80),
    ],
}

# Accepted header variations when mapping uploaded CSV or Excel columns
_COLUMN_ALIASES = {
    "invoice_no": ["invoiceno", "invoice", "billno", "orderid", "orderno"],
    "tx_date": ["txdate", "date", "invoicedate", "saledate", "orderdate", "timestamp"],
    "stock_code": ["stockcode", "sku", "skucode", "itemcode", "productid", "productcode"],
    "product_name": ["productname", "name", "description", "itemname", "product", "title"],
    "category": ["category", "dept", "department", "productcategory", "group"],
    "qty": ["qty", "quantity", "units", "unitssold", "count"],
    "unit_price": ["unitprice", "price", "rate", "sellingprice", "mrp"],
    "customer_id": ["customerid", "customer", "clientid", "buyerid", "patientid"],
    "country": ["country", "region", "city", "location"],
    "current_stock": ["currentstock", "stock", "onhand", "onhandqty", "inventory", "stockqty"],
}


def _normalize_col(col: str) -> str:
    return re.sub(r"[\s_\-]+", "", str(col).strip().lower())


def _map_columns(df: pd.DataFrame) -> dict[str, str]:
    normalized_to_orig = {_normalize_col(c): c for c in df.columns}
    mapping: dict[str, str] = {}
    for canonical, aliases in _COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in normalized_to_orig:
                mapping[canonical] = normalized_to_orig[alias]
                break
    return mapping


def _get_or_create_default_store(db: Session, user: User, store_id: Optional[int] = None) -> Store:
    """Resolve an existing store belonging to the user or create ST-MAIN-01 on first upload."""
    if store_id is not None:
        store = db.query(Store).filter(Store.store_id == store_id, Store.user_id == user.user_id).first()
        if not store:
            raise HTTPException(status_code=404, detail="Selected store does not belong to your account.")
        return store

    store = db.query(Store).filter(Store.user_id == user.user_id).order_by(Store.store_id).first()
    if store:
        return store

    store = Store(
        user_id=user.user_id,
        store_code="ST-MAIN-01",
        name=f"{user.business_name} - Main Store"[:120],
        region="Primary",
        country="India",
        tier="A",
        square_footage=1800,
    )
    db.add(store)
    db.flush()
    return store


def refresh_inventory_metrics(db: Session, user_id: int) -> None:
    """Recompute realistic days_of_supply, safety_stock, and reorder_point from each SKU's actual sales velocity."""
    date_bounds = (
        db.query(func.min(SalesTransaction.tx_date), func.max(SalesTransaction.tx_date))
        .filter(SalesTransaction.user_id == user_id, SalesTransaction.is_cancelled == False)
        .first()
    )
    if not date_bounds or not date_bounds[0] or not date_bounds[1]:
        return
    span_days = max(1, (date_bounds[1] - date_bounds[0]).days + 1)

    vel_rows = (
        db.query(
            SalesTransaction.store_id,
            SalesTransaction.sku_id,
            func.sum(SalesTransaction.qty).label("total_qty"),
        )
        .filter(SalesTransaction.user_id == user_id, SalesTransaction.is_cancelled == False)
        .group_by(SalesTransaction.store_id, SalesTransaction.sku_id)
        .all()
    )
    vel_map = {(r.store_id, r.sku_id): float(r.total_qty or 0.0) / span_days for r in vel_rows}

    snaps = db.query(InventorySnapshot).filter(InventorySnapshot.user_id == user_id).all()
    for snap in snaps:
        avg_daily = max(vel_map.get((snap.store_id, snap.sku_id), 0.1), 0.05)
        snap.safety_stock = max(2.0, round(avg_daily * 3.0, 1))
        snap.reorder_point = max(5.0, round(avg_daily * 7.0 * 1.25, 1))
        snap.days_of_supply = round(min(365.0, float(snap.on_hand_qty) / avg_daily), 1)
    db.commit()


def _run_user_training(user_id: int) -> dict:
    db = SessionLocal()
    try:
        refresh_inventory_metrics(db, user_id)
    finally:
        db.close()
    demand_res = train_demand_models(user_id=user_id)
    gc.collect()
    seg_res = train_segmentation_and_affinity(user_id=user_id)
    gc.collect()
    anom_res = train_anomaly_models(user_id=user_id)
    gc.collect()
    return {
        "demand": demand_res,
        "segmentation": seg_res,
        "anomaly": anom_res,
    }


@router.get("/summary")
def get_store_data_summary(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    stores = db.query(Store).filter(Store.user_id == user.user_id).order_by(Store.store_id).all()
    product_count = db.query(func.count(Product.sku_id)).filter(Product.user_id == user.user_id).scalar() or 0
    customer_count = db.query(func.count(Customer.customer_id)).filter(Customer.user_id == user.user_id).scalar() or 0
    tx_count = (
        db.query(func.count(SalesTransaction.id))
        .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == False)
        .scalar()
        or 0
    )
    cancelled_count = (
        db.query(func.count(SalesTransaction.id))
        .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == True)
        .scalar()
        or 0
    )
    date_bounds = (
        db.query(
            func.min(SalesTransaction.tx_date),
            func.max(SalesTransaction.tx_date),
            func.count(func.distinct(SalesTransaction.tx_date)),
        )
        .filter(SalesTransaction.user_id == user.user_id, SalesTransaction.is_cancelled == False)
        .first()
    )
    min_date, max_date, distinct_days = date_bounds if date_bounds else (None, None, 0)
    distinct_days = int(distinct_days or 0)

    metrics = db.query(ModelMetric).filter(ModelMetric.user_id == user.user_id).all()

    return {
        "user": {
            "user_id": user.user_id,
            "business_name": user.business_name,
            "store_type": user.store_type,
            "default_currency": user.default_currency,
        },
        "stores": [
            {
                "store_id": s.store_id,
                "store_code": s.store_code,
                "name": s.name,
                "country": s.country,
            }
            for s in stores
        ],
        "counts": {
            "stores": len(stores),
            "products": int(product_count),
            "customers": int(customer_count),
            "transactions": int(tx_count),
            "cancelled_transactions": int(cancelled_count),
            "distinct_days": distinct_days,
        },
        "date_range": {
            "min": min_date.isoformat() if min_date else None,
            "max": max_date.isoformat() if max_date else None,
        },
        "model_readiness": {
            "has_any_sales": tx_count > 0,
            "demand_mode": (
                "RandomForestRegressor"
                if distinct_days >= 8 and tx_count >= 40
                else ("MovingAvg-ColdStart" if tx_count > 0 else "No Data")
            ),
            "segmentation_ready": customer_count >= 6,
            "anomaly_ready": distinct_days >= 8,
            "recommended_min_days": 8,
            "recommended_min_transactions": 40,
        },
        "model_metrics": [
            {
                "module": m.module_name,
                "model": m.model_name,
                "metric": m.metric_name,
                "value": m.metric_value,
                "trained_at": m.trained_at.isoformat() if m.trained_at else None,
            }
            for m in metrics
        ],
    }


@router.get("/template")
def download_csv_template(
    store_type: Optional[str] = None,
    user: User = Depends(get_active_user),
):
    """Generate a downloadable sample CSV matching the user's store category."""
    chosen_type = store_type or user.store_type or "General Store"
    rows = _SAMPLE_ROWS_BY_TYPE.get(chosen_type, _SAMPLE_ROWS_BY_TYPE["General Store"])

    df = pd.DataFrame(
        rows,
        columns=[
            "InvoiceNo",
            "Date",
            "StockCode",
            "ProductName",
            "Category",
            "Quantity",
            "UnitPrice",
            "CustomerID",
            "Country",
            "CurrentStock",
        ],
    )
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    buf.seek(0)
    filename = f"{chosen_type.lower().replace(' ', '_').replace('/', '_')}_template.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/upload")
def upload_store_sales_file(
    file: UploadFile = File(...),
    store_id: Optional[int] = Form(default=None),
    auto_train: bool = Form(default=True),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    # Sync route runs in FastAPI threadpool so /api/health stays responsive during large uploads
    from app.routers import overview

    raw_bytes = file.file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    filename = (file.filename or "").lower()
    try:
        if filename.endswith((".xlsx", ".xls")):
            df = pd.read_excel(io.BytesIO(raw_bytes))
        else:
            df = pd.read_csv(io.BytesIO(raw_bytes))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not read file as CSV or Excel: {exc}")
    finally:
        del raw_bytes
        gc.collect()

    if df.empty:
        raise HTTPException(status_code=400, detail="Uploaded spreadsheet has 0 rows.")

    col_map = _map_columns(df)
    required = ["tx_date", "stock_code", "product_name", "qty", "unit_price"]
    missing = [req for req in required if req not in col_map]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Missing required columns: {', '.join(missing)}. "
                "Please use the downloadable CSV template or include Date, StockCode, ProductName, Quantity, and UnitPrice."
            ),
        )

    store = _get_or_create_default_store(db, user, store_id=store_id)

    # Deduplicate exact duplicate input rows
    raw_rows = len(df)
    df = df.drop_duplicates().copy()
    deduped_dropped = raw_rows - len(df)

    # Parse and validate required fields
    df["_parsed_date"] = pd.to_datetime(df[col_map["tx_date"]], errors="coerce").dt.date
    df["_qty_num"] = pd.to_numeric(df[col_map["qty"]], errors="coerce")
    df["_price_num"] = pd.to_numeric(df[col_map["unit_price"]], errors="coerce")
    df["_stock_code"] = df[col_map["stock_code"]].astype(str).str.strip().str[:32]
    df["_product_name"] = df[col_map["product_name"]].astype(str).str.strip().str[:255]

    valid_mask = (
        df["_parsed_date"].notna()
        & df["_qty_num"].notna()
        & (df["_qty_num"] != 0)
        & df["_price_num"].notna()
        & (df["_price_num"] > 0)
        & (df["_stock_code"] != "")
        & (df["_stock_code"].str.lower() != "nan")
        & (df["_product_name"] != "")
        & (df["_product_name"].str.lower() != "nan")
    )
    skipped_invalid = int((~valid_mask).sum())
    df = df[valid_mask].copy()
    if df.empty:
        raise HTTPException(
            status_code=400,
            detail="No valid sales rows remained after validating Date, Quantity (!= 0), UnitPrice (> 0), StockCode, and ProductName.",
        )

    existing_products = {
        p.stock_code: p
        for p in db.query(Product).filter(Product.user_id == user.user_id).all()
    }
    existing_customers = {
        c.external_id: c
        for c in db.query(Customer).filter(Customer.user_id == user.user_id).all()
    }
    existing_snaps = {
        s.sku_id: s
        for s in db.query(InventorySnapshot)
        .filter(InventorySnapshot.user_id == user.user_id, InventorySnapshot.store_id == store.store_id)
        .all()
    }

    created_products = 0
    created_customers = 0
    inserted_sales = 0
    cancelled_rows = 0
    tx_batch: list[SalesTransaction] = []

    has_inv_col = "invoice_no" in col_map
    has_cat_col = "category" in col_map
    has_country_col = "country" in col_map
    has_stock_col = "current_stock" in col_map
    has_cust_col = "customer_id" in col_map

    for idx, row in df.iterrows():
        stock_code = row["_stock_code"]
        prod_name = row["_product_name"]
        raw_cat = row[col_map["category"]] if has_cat_col else None
        category_val = (
            str(raw_cat).strip()[:80]
            if raw_cat is not None and pd.notna(raw_cat) and str(raw_cat).strip()
            else (user.store_type or "General")
        )
        unit_price = round(float(row["_price_num"]), 2)
        raw_qty = int(round(float(row["_qty_num"])))
        if raw_qty == 0:
            skipped_invalid += 1
            continue

        raw_inv = row[col_map["invoice_no"]] if has_inv_col else None
        invoice_raw = (
            str(raw_inv).strip()[:32]
            if raw_inv is not None and pd.notna(raw_inv) and str(raw_inv).strip()
            else f"UPL-{row['_parsed_date'].strftime('%Y%m%d')}-{idx}"
        )
        is_cancelled = raw_qty < 0 or invoice_raw.upper().startswith("C")
        abs_qty = abs(raw_qty)
        total_amount = round((-abs_qty if is_cancelled else abs_qty) * unit_price, 2)

        raw_country = row[col_map["country"]] if has_country_col else None
        country_val = (
            str(raw_country).strip()[:80]
            if raw_country is not None and pd.notna(raw_country) and str(raw_country).strip()
            else store.country
        )

        # Upsert Product
        product = existing_products.get(stock_code)
        if not product:
            product = Product(
                user_id=user.user_id,
                stock_code=stock_code,
                name=prod_name,
                category=category_val,
                sub_category=category_val,
                unit_cost=round(unit_price * 0.65, 2),
                base_price=unit_price,
                current_price=unit_price,
                elasticity=-1.2,
                lifecycle_stage="maturity",
                supplier_lead_time_days=7,
                shelf_life_days=180,
                abc_class="B",
                xyz_class="Y",
            )
            db.add(product)
            db.flush()
            existing_products[stock_code] = product
            created_products += 1

        # Upsert InventorySnapshot
        stock_override = None
        if has_stock_col and pd.notna(row[col_map["current_stock"]]):
            try:
                stock_override = max(0, int(round(float(row[col_map["current_stock"]]))))
            except (ValueError, TypeError):
                stock_override = None

        snap = existing_snaps.get(product.sku_id)
        if not snap:
            initial_stock = stock_override if stock_override is not None else max(30, abs_qty * 3)
            snap = InventorySnapshot(
                user_id=user.user_id,
                snapshot_date=row["_parsed_date"],
                store_id=store.store_id,
                sku_id=product.sku_id,
                on_hand_qty=initial_stock,
                on_order_qty=0,
                physical_count_qty=initial_stock,
                reorder_point=20.0,
                safety_stock=8.0,
                days_of_supply=14.0,
            )
            db.add(snap)
            db.flush()
            existing_snaps[product.sku_id] = snap
        elif stock_override is not None:
            snap.on_hand_qty = stock_override
            snap.physical_count_qty = stock_override
            snap.snapshot_date = max(snap.snapshot_date, row["_parsed_date"])

        # Upsert Customer if provided
        customer_id = None
        if has_cust_col and pd.notna(row[col_map["customer_id"]]):
            cust_ext = str(row[col_map["customer_id"]]).strip()[:32]
            if cust_ext and cust_ext.lower() != "nan":
                cust = existing_customers.get(cust_ext)
                if not cust:
                    cust = Customer(
                        user_id=user.user_id,
                        external_id=cust_ext,
                        country=country_val,
                        recency_days=0,
                        frequency=0,
                        monetary=0.0,
                        rfm_cluster=0,
                        segment_label="New Customer",
                        pca_x=0.0,
                        pca_y=0.0,
                    )
                    db.add(cust)
                    db.flush()
                    existing_customers[cust_ext] = cust
                    created_customers += 1
                customer_id = cust.customer_id

        tx_batch.append(
            {
                "user_id": user.user_id,
                "invoice_no": invoice_raw,
                "tx_date": row["_parsed_date"],
                "store_id": store.store_id,
                "sku_id": product.sku_id,
                "customer_id": customer_id,
                "qty": abs_qty,
                "unit_price": unit_price,
                "discount_pct": 0.0,
                "total_amount": total_amount,
                "is_cancelled": is_cancelled,
                "promo_id": None,
            }
        )
        inserted_sales += 1
        if is_cancelled:
            cancelled_rows += 1
        if len(tx_batch) >= 2500:
            db.execute(SalesTransaction.__table__.insert(), tx_batch)
            tx_batch.clear()

    if tx_batch:
        db.execute(SalesTransaction.__table__.insert(), tx_batch)
        tx_batch.clear()

    db.commit()
    uid = user.user_id
    refresh_inventory_metrics(db, uid)
    store_id_val = store.store_id
    store_name_val = store.name
    del df, tx_batch, existing_products, existing_customers, existing_snaps
    db.expunge_all()
    gc.collect()
    overview.invalidate_user_rollup(uid)

    training_result = _run_user_training(uid) if auto_train else None

    return {
        "status": "uploaded",
        "filename": file.filename,
        "store_id": store_id_val,
        "store_name": store_name_val,
        "rows_inserted": inserted_sales,
        "cancelled_or_returns": cancelled_rows,
        "products_created": created_products,
        "customers_created": created_customers,
        "duplicates_removed": deduped_dropped,
        "invalid_rows_skipped": skipped_invalid,
        "training_summary": training_result,
    }


@router.post("/record-sale")
def record_pos_sale(
    payload: RecordSaleRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
):
    """Record a single POS sale or return and update store on-hand inventory."""
    # Parse spreadsheet, remove duplicates, validate quantities/prices, and separate returns
    from app.routers import overview

    store = (
        db.query(Store)
        .filter(Store.store_id == payload.store_id, Store.user_id == user.user_id)
        .first()
    )
    if not store:
        raise HTTPException(status_code=404, detail="Store not found in your account.")

    product = (
        db.query(Product)
        .filter(Product.sku_id == payload.sku_id, Product.user_id == user.user_id)
        .first()
    )
    if not product:
        raise HTTPException(status_code=404, detail="Product not found in your catalog.")

    sale_date = payload.tx_date or date.today()
    unit_price = round(float(payload.unit_price or product.current_price), 2)
    invoice_no = (
        payload.invoice_no.strip()[:32]
        if payload.invoice_no and payload.invoice_no.strip()
        else (
            f"{'C-' if payload.is_cancelled else ''}POS-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"
        )
    )
    total_amount = round((-payload.qty if payload.is_cancelled else payload.qty) * unit_price, 2)

    customer_id = None
    if payload.customer_external_id and payload.customer_external_id.strip():
        ext_id = payload.customer_external_id.strip()[:32]
        cust = (
            db.query(Customer)
            .filter(Customer.user_id == user.user_id, Customer.external_id == ext_id)
            .first()
        )
        if not cust:
            cust = Customer(
                user_id=user.user_id,
                external_id=ext_id,
                country=store.country,
                recency_days=0,
                frequency=1,
                monetary=max(0.0, total_amount),
                rfm_cluster=0,
                segment_label="New Customer",
                pca_x=0.0,
                pca_y=0.0,
            )
            db.add(cust)
            db.flush()
        else:
            if not payload.is_cancelled:
                cust.frequency = int(cust.frequency) + 1
                cust.monetary = round(float(cust.monetary) + total_amount, 2)
                cust.recency_days = 0
        customer_id = cust.customer_id

    tx = SalesTransaction(
        user_id=user.user_id,
        invoice_no=invoice_no,
        tx_date=sale_date,
        store_id=store.store_id,
        sku_id=product.sku_id,
        customer_id=customer_id,
        qty=payload.qty,
        unit_price=unit_price,
        discount_pct=0.0,
        total_amount=total_amount,
        is_cancelled=payload.is_cancelled,
        promo_id=None,
    )
    db.add(tx)

    # Adjust inventory snapshot
    snap = (
        db.query(InventorySnapshot)
        .filter(
            InventorySnapshot.user_id == user.user_id,
            InventorySnapshot.store_id == store.store_id,
            InventorySnapshot.sku_id == product.sku_id,
        )
        .order_by(InventorySnapshot.snapshot_date.desc(), InventorySnapshot.id.desc())
        .first()
    )
    if snap:
        if payload.is_cancelled:
            snap.on_hand_qty = int(snap.on_hand_qty) + payload.qty
        else:
            snap.on_hand_qty = max(0, int(snap.on_hand_qty) - payload.qty)
        snap.physical_count_qty = snap.on_hand_qty
        snap.snapshot_date = max(snap.snapshot_date, sale_date)
    else:
        initial_qty = payload.qty if payload.is_cancelled else max(0, 50 - payload.qty)
        snap = InventorySnapshot(
            user_id=user.user_id,
            snapshot_date=sale_date,
            store_id=store.store_id,
            sku_id=product.sku_id,
            on_hand_qty=initial_qty,
            on_order_qty=0,
            physical_count_qty=initial_qty,
            reorder_point=20.0,
            safety_stock=8.0,
            days_of_supply=14.0,
        )
        db.add(snap)

    db.commit()
    db.refresh(tx)
    refresh_inventory_metrics(db, user.user_id)
    overview.invalidate_user_rollup(user.user_id)

    return {
        "status": "recorded",
        "transaction_id": tx.id,
        "invoice_no": tx.invoice_no,
        "sku_id": product.sku_id,
        "product_name": product.name,
        "qty": tx.qty,
        "unit_price": tx.unit_price,
        "total_amount": tx.total_amount,
        "is_cancelled": tx.is_cancelled,
        "updated_on_hand_qty": snap.on_hand_qty,
    }


@router.post("/train-models")
def train_user_models(
    user: User = Depends(get_active_user),
):
    results = _run_user_training(user.user_id)
    return {
        "status": "trained",
        "user_id": user.user_id,
        "business_name": user.business_name,
        "results": results,
    }
