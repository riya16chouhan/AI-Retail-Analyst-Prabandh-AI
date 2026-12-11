import sys
from pathlib import Path
from datetime import timedelta
import numpy as np
import pandas as pd
from sqlalchemy import text

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.database import Base, SessionLocal, engine, ensure_database_exists, settings
from app.routers.auth import ensure_multitenant_schema
from app.models import (
    Customer,
    InventorySnapshot,
    Product,
    Promotion,
    SalesTransaction,
    Store,
)
from ml_pipeline.preprocess import clean_online_retail_ii, infer_category

# Regional demo store locations mapped to Online Retail II countries
STORES_SEED = [
    {"store_code": "ST-LON-01", "name": "London Oxford Flagship", "region": "UK South", "country": "United Kingdom", "tier": "A", "square_footage": 24000},
    {"store_code": "ST-MAN-02", "name": "Manchester Trafford Hub", "region": "UK North", "country": "United Kingdom", "tier": "A", "square_footage": 18500},
    {"store_code": "ST-BIR-03", "name": "Birmingham Bullring", "region": "UK Midlands", "country": "United Kingdom", "tier": "B", "square_footage": 14000},
    {"store_code": "ST-EDI-04", "name": "Edinburgh Princes St", "region": "UK Scotland", "country": "United Kingdom", "tier": "B", "square_footage": 12500},
    {"store_code": "ST-PAR-05", "name": "Paris Rivoli Boutique", "region": "Western Europe", "country": "France", "tier": "A", "square_footage": 16000},
    {"store_code": "ST-BER-06", "name": "Berlin Mitte Metro", "region": "Central Europe", "country": "Germany", "tier": "B", "square_footage": 15000},
    {"store_code": "ST-AMS-07", "name": "Amsterdam Canal Store", "region": "Benelux", "country": "Netherlands", "tier": "C", "square_footage": 9500},
    {"store_code": "ST-DUB-08", "name": "Dublin Grafton Outlet", "region": "Ireland", "country": "EIRE", "tier": "C", "square_footage": 9000},
]


def load_raw_dataset() -> pd.DataFrame:
    data_dir = settings.DATA_DIR
    xlsx_path = data_dir / "online_retail_II.xlsx"
    if xlsx_path.exists():
        print(f"Loading Excel dataset from {xlsx_path} ...", flush=True)
        xls = pd.ExcelFile(xlsx_path, engine="openpyxl")
        frames = [pd.read_excel(xls, sheet_name=sheet) for sheet in xls.sheet_names]
        return pd.concat(frames, ignore_index=True)
    raise FileNotFoundError(f"Dataset not found in {data_dir}")


def seed_all(max_skus: int = 200) -> None:
    """Recreate schema, load Online Retail II into MySQL for demo user 1, and build stock snapshots."""
    rng = np.random.default_rng(42)
    raw_df = load_raw_dataset()
    clean_df, cancels_df = clean_online_retail_ii(raw_df)

    top_skus = (
        clean_df.groupby("stock_code")["qty"]
        .sum()
        .sort_values(ascending=False)
        .head(max_skus)
        .index.tolist()
    )
    clean_df = clean_df[clean_df["stock_code"].isin(top_skus)].copy()
    cancels_df = cancels_df[cancels_df["stock_code"].isin(top_skus)].copy()

    print(f"Cleaned transactions (top {max_skus} SKUs): {len(clean_df):,} valid, {len(cancels_df):,} cancelled", flush=True)

    ensure_database_exists()
    with engine.connect() as conn:
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for tbl in [row[0] for row in conn.execute(text("SHOW TABLES")).fetchall()]:
            conn.execute(text(f"DROP TABLE IF EXISTS `{tbl}`"))
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        conn.commit()
    Base.metadata.create_all(bind=engine)
    ensure_multitenant_schema()

    db = SessionLocal()
    try:
        store_objs = [Store(user_id=1, **s) for s in STORES_SEED]
        db.add_all(store_objs)
        db.commit()
        stores = db.query(Store).all()
        country_to_stores = {}
        for st in stores:
            country_to_stores.setdefault(st.country, []).append(st.store_id)
        uk_store_ids = country_to_stores["United Kingdom"]

        def map_store_id(country: str, invoice_no: str) -> int:
            if country in country_to_stores:
                opts = country_to_stores[country]
                return opts[hash(invoice_no) % len(opts)]
            return uk_store_ids[hash(invoice_no) % len(uk_store_ids)]

        clean_df["store_id"] = [map_store_id(c, inv) for c, inv in zip(clean_df["country"], clean_df["invoice_no"])]
        cancels_df["store_id"] = [map_store_id(c, inv) for c, inv in zip(cancels_df["country"], cancels_df["invoice_no"])]

        sku_stats = (
            clean_df.groupby("stock_code")
            .agg(
                name=("description", lambda s: s.mode().iloc[0] if not s.mode().empty else s.iloc[0]),
                base_price=("unit_price", "median"),
                total_rev=("total_amount", "sum"),
                daily_mean=("qty", "mean"),
                daily_std=("qty", "std"),
            )
            .reset_index()
        )
        sku_stats["daily_std"] = sku_stats["daily_std"].fillna(0.0)
        sku_stats["cv"] = sku_stats["daily_std"] / sku_stats["daily_mean"].replace(0, 1)

        sku_stats = sku_stats.sort_values("total_rev", ascending=False).reset_index(drop=True)
        sku_stats["cum_rev_pct"] = sku_stats["total_rev"].cumsum() / sku_stats["total_rev"].sum()
        sku_stats["abc_class"] = np.where(
            sku_stats["cum_rev_pct"] <= 0.80, "A",
            np.where(sku_stats["cum_rev_pct"] <= 0.95, "B", "C"),
        )
        sku_stats["xyz_class"] = np.where(
            sku_stats["cv"] <= 0.75, "X",
            np.where(sku_stats["cv"] <= 1.35, "Y", "Z"),
        )

        mid_date = pd.to_datetime(clean_df["tx_date"]).median().date()
        h1_qty = clean_df[clean_df["tx_date"] <= mid_date].groupby("stock_code")["qty"].sum()
        h2_qty = clean_df[clean_df["tx_date"] > mid_date].groupby("stock_code")["qty"].sum()

        product_rows = []
        for _, row in sku_stats.iterrows():
            code = row["stock_code"]
            cat, sub = infer_category(row["name"])
            base_p = round(float(row["base_price"]), 2)
            cost = round(base_p * float(rng.uniform(0.52, 0.68)), 2)
            q1 = float(h1_qty.get(code, 0))
            q2 = float(h2_qty.get(code, 0))
            if q1 == 0 and q2 > 0:
                stage = "launch"
            elif q2 > q1 * 1.15:
                stage = "growth"
            elif q2 < q1 * 0.75:
                stage = "decline"
            else:
                stage = "maturity"

            product_rows.append(
                Product(
                    user_id=1,
                    stock_code=code,
                    name=str(row["name"])[:250].title(),
                    category=cat,
                    sub_category=sub,
                    unit_cost=cost,
                    base_price=base_p,
                    current_price=base_p,
                    elasticity=round(float(rng.uniform(-2.1, -0.65)), 2),
                    lifecycle_stage=stage,
                    supplier_lead_time_days=int(rng.integers(4, 15)),
                    shelf_life_days=int(rng.choice([90, 180, 365, 730])),
                    abc_class=row["abc_class"],
                    xyz_class=row["xyz_class"],
                )
            )
        db.add_all(product_rows)
        db.commit()
        sku_map = {p.stock_code: p.sku_id for p in db.query(Product).all()}

        valid_cust_ids = clean_df["customer_id"].dropna().unique().tolist()
        cust_country = clean_df.dropna(subset=["customer_id"]).groupby("customer_id")["country"].first().to_dict()
        customer_objs = [
            Customer(user_id=1, external_id=str(cid), country=cust_country.get(cid, "United Kingdom")[:75])
            for cid in valid_cust_ids
        ]
        db.bulk_save_objects(customer_objs)
        db.commit()
        cust_map = {c.external_id: c.customer_id for c in db.query(Customer).all()}

        min_dt = pd.to_datetime(clean_df["tx_date"]).min().date()
        max_dt = pd.to_datetime(clean_df["tx_date"]).max().date()
        categories = sorted({p.category for p in db.query(Product).all()})
        promo_specs = [
            ("Winter Home Refresh", "pct_off", categories[0], 15.0, min_dt + timedelta(days=30), min_dt + timedelta(days=50)),
            ("Spring Gift Bundle", "bundle", categories[min(1, len(categories)-1)], 20.0, min_dt + timedelta(days=120), min_dt + timedelta(days=145)),
            ("Mid-Year Flash Event", "flash", categories[min(2, len(categories)-1)], 25.0, min_dt + timedelta(days=230), min_dt + timedelta(days=244)),
            ("Autumn Clearance", "pct_off", categories[min(3, len(categories)-1)], 30.0, max_dt - timedelta(days=90), max_dt - timedelta(days=65)),
            ("Holiday Peak Mega Promo", "seasonal", "All Categories", 18.0, max_dt - timedelta(days=45), max_dt - timedelta(days=10)),
        ]
        promo_objs = [
            Promotion(user_id=1, name=n, promo_type=pt, category=cat, discount_pct=disc, start_date=sd, end_date=ed)
            for n, pt, cat, disc, sd, ed in promo_specs
        ]
        db.add_all(promo_objs)
        db.commit()
        promos = db.query(Promotion).all()

        prod_cat_map = {p.stock_code: p.category for p in db.query(Product).all()}

        def match_promo(tx_d, stock_code):
            cat = prod_cat_map.get(stock_code, "")
            for pr in promos:
                if pr.start_date <= tx_d <= pr.end_date and (pr.category == "All Categories" or pr.category == cat):
                    return pr.promo_id, pr.discount_pct
            return None, 0.0

        combined_records = []
        for row in clean_df.itertuples(index=False):
            p_id, disc = match_promo(row.tx_date, row.stock_code)
            combined_records.append({
                "user_id": 1,
                "invoice_no": row.invoice_no[:30],
                "tx_date": row.tx_date,
                "store_id": int(row.store_id),
                "sku_id": sku_map[row.stock_code],
                "customer_id": cust_map.get(row.customer_id) if pd.notna(row.customer_id) else None,
                "qty": int(row.qty),
                "unit_price": float(round(row.unit_price, 2)),
                "discount_pct": float(disc),
                "total_amount": float(round(row.total_amount, 2)),
                "is_cancelled": False,
                "promo_id": p_id,
            })

        for row in cancels_df.itertuples(index=False):
            combined_records.append({
                "user_id": 1,
                "invoice_no": row.invoice_no[:30],
                "tx_date": row.invoice_date.date(),
                "store_id": int(row.store_id),
                "sku_id": sku_map[row.stock_code],
                "customer_id": None,
                "qty": int(abs(row.qty)),
                "unit_price": float(round(row.unit_price, 2)),
                "discount_pct": 0.0,
                "total_amount": float(round(abs(row.qty * row.unit_price), 2)),
                "is_cancelled": True,
                "promo_id": None,
            })

        print(f"Inserting {len(combined_records):,} transactions into MySQL...", flush=True)
        for i in range(0, len(combined_records), 15000):
            db.execute(SalesTransaction.__table__.insert(), combined_records[i : i + 15000])
            db.commit()

        # Compute initial reorder points, safety stock, and shrinkage rates per store-SKU
        recent_cutoff = max_dt - timedelta(days=30)
        recent_sales = clean_df[clean_df["tx_date"] >= recent_cutoff]
        vel_map = (recent_sales.groupby(["store_id", "stock_code"])["qty"].sum() / 30.0).to_dict()

        products_list = db.query(Product).all()
        inv_records = []
        for st in stores:
            for prod in products_list:
                avg_daily = float(vel_map.get((st.store_id, prod.stock_code), rng.uniform(0.4, 3.5)))
                lead = prod.supplier_lead_time_days
                safety = round(1.65 * max(avg_daily * 0.45, 0.5) * np.sqrt(lead), 1)
                rop = round(avg_daily * lead + safety, 1)
                factor = float(rng.choice([0.35, 0.7, 1.1, 1.8, 3.2], p=[0.18, 0.20, 0.30, 0.22, 0.10]))
                on_hand = max(0, int(round(rop * factor)))
                shrink_rate = 0.08 if st.store_code in ("ST-BIR-03", "ST-DUB-08") and rng.random() < 0.25 else rng.uniform(0.0, 0.015)
                physical = max(0, int(round(on_hand * (1.0 - shrink_rate))))
                dos = round(on_hand / max(avg_daily, 0.1), 1)
                inv_records.append({
                    "user_id": 1,
                    "snapshot_date": max_dt,
                    "store_id": st.store_id,
                    "sku_id": prod.sku_id,
                    "on_hand_qty": on_hand,
                    "on_order_qty": int(rop) if on_hand < rop * 0.5 and rng.random() < 0.35 else 0,
                    "physical_count_qty": physical,
                    "reorder_point": rop,
                    "safety_stock": safety,
                    "days_of_supply": dos,
                })

        db.execute(InventorySnapshot.__table__.insert(), inv_records)
        db.commit()
        print("MySQL database seeded successfully!", flush=True)
    finally:
        db.close()


if __name__ == "__main__":
    seed_all()
