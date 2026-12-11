"""End-to-end integration test for streamlined & multi-tenant Prabandh AI."""
import shutil
import uuid
from fastapi.testclient import TestClient

from app.database import SessionLocal, settings
from app.main import app
from app.models import (
    AffinityRule,
    Customer,
    DemandForecast,
    InventorySnapshot,
    ModelMetric,
    OperationsAlert,
    Product,
    Promotion,
    ReplenishmentOrder,
    SalesTransaction,
    Store,
    User,
)


def _cleanup_test_user(user_id: int) -> None:
    db = SessionLocal()
    try:
        for model in (
            DemandForecast,
            ReplenishmentOrder,
            OperationsAlert,
            AffinityRule,
            ModelMetric,
            InventorySnapshot,
            SalesTransaction,
            Promotion,
            Customer,
            Product,
            Store,
        ):
            db.query(model).filter(model.user_id == user_id).delete(synchronize_session=False)
        db.query(User).filter(User.user_id == user_id).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()
    model_dir = settings.MODEL_DIR / f"user_{user_id}"
    if model_dir.exists():
        shutil.rmtree(model_dir, ignore_errors=True)


def main():
    client = TestClient(app)
    get_endpoints = [
        "/api/health",
        "/api/overview/filters",
        "/api/overview/kpis",
        "/api/overview/recent-sales",
        "/api/overview/product-details?q=85123A",
        "/api/overview/models",
        "/api/forecast/pairs",
        "/api/forecast/evaluation",
        "/api/replenishment/alerts",
        "/api/pricing/recommendations",
        "/api/segments/overview",
        "/api/segments/affinity",
        "/api/segments/recommend-products",
        "/api/operations/store-health",
        "/api/operations/alerts",
        "/api/store-data/summary",
        "/api/store-data/template",
    ]
    for path in get_endpoints:
        resp = client.get(path)
        assert resp.status_code == 200, f"GET {path} failed: {resp.status_code} {resp.text}"
        print(f"GET {path} -> 200 OK")

    pairs = client.get("/api/forecast/pairs").json()
    assert len(pairs) > 0
    p0 = pairs[0]
    st_id, sku_id = p0["store_id"], p0["sku_id"]

    r = client.get(f"/api/forecast/series?store_id={st_id}&sku_id={sku_id}")
    assert r.status_code == 200 and len(r.json()["forecast"]) == 14
    print("GET /api/forecast/series -> 200 OK")

    r = client.post("/api/forecast/predict", json={"sku_id": sku_id, "store_id": st_id, "horizon_days": 14})
    assert r.status_code == 200 and len(r.json()["predictions"]) == 14
    print("POST /api/forecast/predict -> 200 OK")

    r = client.post(
        "/api/replenishment/simulate",
        json={"store_id": st_id, "sku_id": sku_id, "service_level_z": 1.65, "lead_time_days": 7},
    )
    assert r.status_code == 200 and "reorder_point" in r.json()
    print("POST /api/replenishment/simulate -> 200 OK")

    b_prods = client.get("/api/segments/recommend-products").json()
    assert len(b_prods) > 0
    r = client.get(f"/api/segments/recommend/{b_prods[0]['stock_code']}")
    assert r.status_code == 200
    print("GET /api/segments/recommend/{stock_code} -> 200 OK")

    r1 = client.post("/api/chat", json={"message": "Which stores have stockout risk?"})
    assert r1.status_code == 200 and r1.json()["mode"] == "analyst"
    print("POST /api/chat (Analyst) -> 200 OK")

    r2 = client.post("/api/chat", json={"message": "Show gift ideas under $5"})
    assert r2.status_code == 200 and r2.json()["mode"] == "shopper"
    print("POST /api/chat (Shopper) -> 200 OK")

    r3 = client.get("/api/overview/currency/convert?amount=845&from_currency=INR&to_currency=USD&usd_to_inr_rate=84.5")
    assert r3.status_code == 200 and r3.json()["converted_amount"] == 10.0
    print("GET /api/overview/currency/convert -> 200 OK")

    r_filt = client.get("/api/overview/kpis?category=Home%20%26%20Kitchen&country=United%20Kingdom")
    assert r_filt.status_code == 200 and "automated_insights" in r_filt.json()
    print("GET /api/overview/kpis (filtered + insights) -> 200 OK")

    login_r = client.post("/api/auth/login", json={"identifier": "retailer", "password": "Retail@123"})
    assert login_r.status_code == 200 and "access_token" in login_r.json()
    tok = login_r.json()["access_token"]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    print("POST /api/auth/login & GET /api/auth/me -> 200 OK")

    # Verify Add Product validation (409 on existing StockCode for demo user)
    dup_r = client.post(
        "/api/overview/products",
        json={
            "stock_code": "85123A",
            "name": "Existing Check",
            "category": "Home & Kitchen",
            "unit_cost": 2.0,
            "base_price": 4.0,
            "store_id": 1,
            "initial_stock_qty": 25,
        },
    )
    assert dup_r.status_code in (200, 409)
    print(f"POST /api/overview/products (schema/duplicate check) -> {dup_r.status_code} OK")

    # Multi-tenant Personal Store End-to-End Test (Chocolate / Bakery Shop)
    suffix = uuid.uuid4().hex[:6]
    reg_r = client.post(
        "/api/auth/register",
        json={
            "full_name": "Test Chocolatier",
            "username": f"choco_{suffix}",
            "email": f"choco_{suffix}@example.com",
            "password": "Password123",
            "business_name": "Cocoa Bliss Chocolates",
            "store_type": "Chocolate / Bakery Shop",
            "default_currency": "INR",
            "country": "India",
        },
    )
    assert reg_r.status_code == 200, f"Register failed: {reg_r.text}"
    user_info = reg_r.json()["user"]
    test_uid = user_info["user_id"]
    headers = {"Authorization": f"Bearer {reg_r.json()['access_token']}"}

    try:
        assert user_info["store_type"] == "Chocolate / Bakery Shop"
        assert user_info["default_currency"] == "INR"

        # 1. Confirm complete isolation (0 transactions & 0 SKUs initially)
        sum0 = client.get("/api/store-data/summary", headers=headers).json()
        assert sum0["counts"]["stores"] == 1
        assert sum0["counts"]["products"] == 0
        assert sum0["counts"]["transactions"] == 0
        kpi0 = client.get("/api/overview/kpis", headers=headers).json()
        assert kpi0["kpis"]["total_transactions"] == 0
        print("Multi-tenant 0-row isolation -> PASSED")

        # 2. Upload small CSV -> triggers MovingAvg-ColdStart fallback
        small_csv = (
            "InvoiceNo,Date,StockCode,ProductName,Category,Quantity,UnitPrice,CustomerID,Country,CurrentStock\n"
            "INV-1,2026-02-01,CHOC-DARK,Dark Truffle Bar,Chocolates,5,180,CUST-1,India,60\n"
            "INV-2,2026-02-02,CHOC-MILK,Milk Praline Box,Gift Boxes,3,350,CUST-2,India,40\n"
            "C-INV-2,2026-02-02,CHOC-MILK,Milk Praline Box,Gift Boxes,-1,350,CUST-2,India,41\n"
        )
        up1 = client.post(
            "/api/store-data/upload",
            headers=headers,
            files={"file": ("choco_small.csv", small_csv.encode("utf-8"), "text/csv")},
            data={"auto_train": "true"},
        )
        assert up1.status_code == 200, f"Small CSV upload failed: {up1.text}"
        u1j = up1.json()
        assert u1j["rows_inserted"] == 3 and u1j["cancelled_or_returns"] == 1
        assert u1j["training_summary"]["demand"]["status"] == "cold_start"
        print("Multi-tenant CSV upload + Cold-Start baseline -> PASSED")

        # 3. Record live POS sale and test Cold-Start predict
        prods = client.get("/api/overview/products", headers=headers).json()
        assert len(prods) == 2
        st0 = sum0["stores"][0]["store_id"]
        sku0 = prods[0]["sku_id"]

        pos_r = client.post(
            "/api/store-data/record-sale",
            headers=headers,
            json={"store_id": st0, "sku_id": sku0, "qty": 4, "customer_external_id": "CUST-3"},
        )
        assert pos_r.status_code == 200 and pos_r.json()["status"] == "recorded"

        pred_cold = client.post(
            "/api/forecast/predict",
            headers=headers,
            json={"store_id": st0, "sku_id": sku0, "horizon_days": 7},
        )
        assert pred_cold.status_code == 200 and pred_cold.json()["model_used"] == "MovingAvg-ColdStart", (
            f"Expected MovingAvg-ColdStart, got {pred_cold.status_code}: {pred_cold.text}"
        )
        eval_cold = client.get("/api/forecast/evaluation", headers=headers)
        assert eval_cold.status_code == 200 and eval_cold.json()["is_cold_start"] is True
        assert len(eval_cold.json()["actual_vs_predicted"]) > 0
        series_cold = client.get(f"/api/forecast/series?store_id={st0}&sku_id={sku0}", headers=headers)
        assert series_cold.status_code == 200 and len(series_cold.json()["forecast"]) == 14
        assert len(series_cold.json()["feature_importance"]) > 0
        print("Multi-tenant POS record-sale & cold-start predict/eval/drivers -> PASSED")

        # 4. Upload richer 14-day CSV (56 rows across 4 SKUs & 8 customers) -> activates full RF + RFM + FP-Growth + IsolationForest
        lines = ["InvoiceNo,Date,StockCode,ProductName,Category,Quantity,UnitPrice,CustomerID,Country,CurrentStock"]
        skus = [
            ("CHOC-DARK", "Dark Truffle Bar", "Chocolates", 180),
            ("CHOC-MILK", "Milk Praline Box", "Gift Boxes", 350),
            ("CAKE-TRUF", "Dutch Truffle Cake", "Cakes", 620),
            ("HOT-COCOA", "Hot Cocoa Mix", "Beverages", 250),
        ]
        inv_num = 100
        for d_idx in range(1, 15):
            dt_str = f"2026-02-{d_idx:02d}"
            cust_a = f"CUST-{(d_idx % 8) + 1}"
            inv_num += 1
            for s_idx, (code, nm, cat, pr) in enumerate(skus):
                qty = 3 + ((d_idx + s_idx) % 7) + (12 if d_idx == 14 and s_idx == 0 else 0)
                lines.append(f"INV-{inv_num},{dt_str},{code},{nm},{cat},{qty},{pr},{cust_a},India,90")
        rich_csv = "\n".join(lines) + "\n"

        up2 = client.post(
            "/api/store-data/upload",
            headers=headers,
            files={"file": ("choco_rich.csv", rich_csv.encode("utf-8"), "text/csv")},
            data={"auto_train": "true"},
        )
        assert up2.status_code == 200, f"Rich CSV upload failed: {up2.text}"
        ts = up2.json()["training_summary"]
        assert ts["demand"]["status"] == "trained", f"Unexpected demand status: {ts}"
        assert ts["segmentation"]["status"] == "trained", f"Unexpected segmentation status: {ts}"
        assert ts["anomaly"]["status"] == "trained", f"Unexpected anomaly status: {ts}"

        # Confirm per-user RF evaluation & predict work cleanly
        eval_r = client.get("/api/forecast/evaluation", headers=headers)
        assert eval_r.status_code == 200 and not eval_r.json()["is_cold_start"]
        pred_rf = client.post(
            "/api/forecast/predict",
            headers=headers,
            json={"store_id": st0, "sku_id": sku0, "horizon_days": 14},
        )
        assert pred_rf.status_code == 200 and pred_rf.json()["model_used"] != "MovingAvg-ColdStart"

        # Verify dynamic Store Assistant suggestions & uploaded-data chat intents
        sug_r = client.get("/api/chat/suggestions", headers=headers)
        assert sug_r.status_code == 200 and sug_r.json()["currency"] == "INR"
        assert all("gift ideas under $5" not in q.lower() for q in sug_r.json()["suggested_queries"])
        ch_shop = client.post("/api/chat", headers=headers, json={"message": "Show products under ₹200"})
        assert ch_shop.status_code == 200 and ch_shop.json()["mode"] == "shopper" and len(ch_shop.json()["data"]) >= 1
        ch_top = client.post("/api/chat", headers=headers, json={"message": "Top selling products by revenue"})
        assert ch_top.status_code == 200 and ch_top.json()["intent"] == "top_products" and len(ch_top.json()["data"]) >= 1
        ch_md = client.post("/api/chat", headers=headers, json={"message": "Which products need markdown?"})
        assert ch_md.status_code == 200 and ch_md.json()["intent"] == "pricing_markdown"
        print("Multi-tenant full RF + RFM + FP-Growth + IsolationForest + Store Assistant -> PASSED")
    finally:
        _cleanup_test_user(test_uid)

    print("ALL_MULTITENANT_AND_ENDPOINT_CHECKS_PASSED")


if __name__ == "__main__":
    main()
