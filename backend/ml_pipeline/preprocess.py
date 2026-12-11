from typing import Tuple
import numpy as np
import pandas as pd

# Service codes, postage charges, and test items to exclude from retail analytics
NON_PRODUCT_CODES = {
    "POST", "D", "DOT", "M", "BANK CHARGES", "AMAZONFEE",
    "ADJUST", "ADJUST2", "C2", "S", "B", "CRUK", "PADS", "TEST001", "TEST002",
}

# Keyword rules for mapping Online Retail II descriptions into broad categories
CATEGORY_RULES = [
    ("Lighting & Decor", ["LIGHT", "LAMP", "LANTERN", "CANDLE", "HOLDER", "TEALIGHT", "SIGN", "FRAME", "CLOCK", "MIRROR"]),
    ("Home & Kitchen", ["MUG", "CUP", "BOWL", "PLATE", "CAKE", "TIN", "JAR", "BOTTLE", "TEA", "COFFEE", "KITCHEN", "APRONS", "TOWEL", "CUSHION"]),
    ("Bags & Travel", ["BAG", "TOTE", "POUCH", "PURSE", "WALLET", "LUNCH", "BACKPACK", "SUITCASE", "LUGGAGE"]),
    ("Gifts & Party", ["HEART", "GIFT", "PARTY", "BUNTING", "BALLOON", "WRAP", "RIBBON", "CARD", "BIRTHDAY", "WEDDING"]),
    ("Stationery & Craft", ["PEN", "NOTEBOOK", "STICKER", "TAPE", "BOOK", "CRAFT", "SCISSOR", "PENCIL", "ERASER", "STAMP"]),
    ("Seasonal & Garden", ["CHRISTMAS", "XMAS", "EASTER", "HALLOWEEN", "GARDEN", "PLANT", "POT", "BIRD", "FLOWER", "SNOW"]),
    ("Fashion & Kids", ["DOLL", "TOY", "SOCK", "SCARF", "JEWELLERY", "NECKLACE", "BRACELET", "RING", "HAIR", "KIDS", "BABY"]),
]


def infer_category(description: str) -> Tuple[str, str]:
    text = str(description or "").upper()
    for category, keywords in CATEGORY_RULES:
        for kw in keywords:
            if kw in text:
                return category, kw.title()
    return "General Merchandise", "Everyday"


def clean_online_retail_ii(raw_df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Clean raw Online Retail II records and separate returns/cancellations from valid sales."""
    df = raw_df.copy()
    col_map = {
        "Invoice": "invoice_no",
        "InvoiceNo": "invoice_no",
        "StockCode": "stock_code",
        "Description": "description",
        "Quantity": "qty",
        "InvoiceDate": "invoice_date",
        "Price": "unit_price",
        "UnitPrice": "unit_price",
        "Customer ID": "customer_id",
        "CustomerID": "customer_id",
        "Country": "country",
    }
    df = df.rename(columns={k: v for k, v in col_map.items() if k in df.columns})
    df = df.drop_duplicates()

    df["invoice_no"] = df["invoice_no"].astype(str).str.strip()
    df["stock_code"] = df["stock_code"].astype(str).str.strip().str.upper()
    df["description"] = df["description"].fillna("").astype(str).str.strip()
    df["invoice_date"] = pd.to_datetime(df["invoice_date"], errors="coerce")
    df["qty"] = pd.to_numeric(df["qty"], errors="coerce")
    df["unit_price"] = pd.to_numeric(df["unit_price"], errors="coerce")
    df["country"] = df["country"].fillna("United Kingdom").astype(str).str.strip()

    df = df.dropna(subset=["invoice_date", "stock_code", "qty", "unit_price"])
    df = df[~df["stock_code"].isin(NON_PRODUCT_CODES)]
    df = df[df["stock_code"].str.match(r"^[A-Z0-9]{4,12}$", na=False)]
    df = df[df["unit_price"] > 0.05]
    df = df[df["description"].str.len() > 2]

    # Separate negative quantities and 'C' invoices as cancellations/returns
    is_cancel = df["invoice_no"].str.startswith("C") | (df["qty"] < 0)
    cancellations_df = df[is_cancel].copy()
    clean_sales_df = df[~is_cancel & (df["qty"] > 0) & (df["qty"] <= 2000)].copy()

    clean_sales_df["customer_id"] = (
        clean_sales_df["customer_id"]
        .dropna()
        .astype(float)
        .astype(int)
        .astype(str)
    )
    clean_sales_df["customer_id"] = clean_sales_df["customer_id"].reindex(clean_sales_df.index)
    clean_sales_df["tx_date"] = clean_sales_df["invoice_date"].dt.date
    clean_sales_df["total_amount"] = (clean_sales_df["qty"] * clean_sales_df["unit_price"]).round(2)

    upper_price = clean_sales_df["unit_price"].quantile(0.995)
    clean_sales_df = clean_sales_df[clean_sales_df["unit_price"] <= upper_price].copy()

    return clean_sales_df, cancellations_df


def add_calendar_features(df: pd.DataFrame, date_col: str = "date") -> pd.DataFrame:
    """Add cyclical weekday/month encodings, week-of-year, and month-boundary indicators."""
    out = df.copy()
    dt = pd.to_datetime(out[date_col])
    out["day_of_week"] = dt.dt.dayofweek
    out["month"] = dt.dt.month
    out["day_of_month"] = dt.dt.day
    out["week_of_year"] = dt.dt.isocalendar().week.astype(int)
    out["is_weekend"] = (out["day_of_week"] >= 5).astype(int)
    out["is_month_start"] = dt.dt.is_month_start.astype(int)
    out["is_month_end"] = dt.dt.is_month_end.astype(int)
    out["dow_sin"] = np.sin(2 * np.pi * out["day_of_week"] / 7.0)
    out["dow_cos"] = np.cos(2 * np.pi * out["day_of_week"] / 7.0)
    out["month_sin"] = np.sin(2 * np.pi * out["month"] / 12.0)
    out["month_cos"] = np.cos(2 * np.pi * out["month"] / 12.0)
    return out


def build_future_step_row(
    store_id: int,
    sku_id: int,
    f_date,
    unit_price: float,
    base_price: float,
    hist_qty: list[float],
    tx_lines_lag1: float,
    encodings: dict,
) -> pd.DataFrame:
    """Build a single future prediction row matching the trained demand feature schema."""
    ts = pd.Timestamp(f_date)
    dow = int(ts.dayofweek)
    global_mean = float(encodings.get("global_mean", 10.0))
    sku_mean_map = encodings.get("sku_mean_map", {})
    store_mean_map = encodings.get("store_mean_map", {})
    pair_mean_map = encodings.get("pair_mean_map", {})
    dow_mean_map = encodings.get("dow_mean_map", {})
    sku_dow_mean_map = encodings.get("sku_dow_mean_map", {})

    sku_tm = float(sku_mean_map.get(sku_id, global_mean))
    pair_exp_mean = float(np.mean(hist_qty))
    recent7 = hist_qty[-7:]
    recent14 = hist_qty[-14:]
    recent30 = hist_qty[-30:]

    rm7 = float(np.mean(recent7))
    rm30 = float(np.mean(recent30))
    lag1 = float(hist_qty[-1])

    row = pd.DataFrame(
        [
            {
                "store_id": store_id,
                "sku_id": sku_id,
                "unit_price": float(unit_price),
                "log_unit_price": float(np.log1p(max(0.0, float(unit_price)))),
                "price_ratio": float(unit_price / max(base_price, 0.1)),
                "days_since_prev": 1.0,
                "date": ts,
                "lag_1": lag1,
                "lag_2": float(hist_qty[-2]) if len(hist_qty) >= 2 else lag1,
                "lag_3": float(hist_qty[-3]) if len(hist_qty) >= 3 else lag1,
                "lag_7": float(hist_qty[-7]) if len(hist_qty) >= 7 else pair_exp_mean,
                "lag_14": float(hist_qty[-14]) if len(hist_qty) >= 14 else pair_exp_mean,
                "rolling_mean_7": rm7,
                "rolling_mean_14": float(np.mean(recent14)),
                "rolling_mean_30": rm30,
                "rolling_std_7": float(np.std(recent7, ddof=1)) if len(recent7) >= 2 else 0.0,
                "rolling_median_7": float(np.median(recent7)),
                "ewm_7": float(pd.Series(recent14).ewm(span=7).mean().iloc[-1]),
                "ewm_14": float(pd.Series(recent30).ewm(span=14).mean().iloc[-1]),
                "expanding_pair_mean": pair_exp_mean,
                "tx_lines_lag1": float(tx_lines_lag1),
                "qty_velocity": lag1,
                "trend_7_30": rm7 - rm30,
                "sku_train_mean": sku_tm,
                "store_train_mean": float(store_mean_map.get(store_id, global_mean)),
                "pair_train_mean": float(pair_mean_map.get((store_id, sku_id), sku_tm)),
                "dow_train_mean": float(dow_mean_map.get(dow, global_mean)),
                "sku_dow_train_mean": float(sku_dow_mean_map.get((sku_id, dow), sku_tm)),
            }
        ]
    )
    return add_calendar_features(row, "date")
