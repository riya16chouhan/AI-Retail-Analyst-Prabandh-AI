# Prabandh AI Retail Analytics Platform

Retail analytics, demand forecasting, and inventory operations web application built with **FastAPI**, **MySQL 8**, **Scikit-learn**, **mlxtend (FP-Growth)**, and **React + Vite**.

## Key Features
1. **Store Overview**: Interactive KPI cards (click-to-navigate), date/category/country/SKU filters, product lookup, Monthly Sales Trend chart with visible data point markers and active filter scope badge, Sales by Category chart, **Recently Sold Products** table, store performance breakdown, and quick SKU addition.
2. **My Store Data**: Multi-tenant workspaces for any retail store (General Store, Chocolate/Bakery Shop, Medical/Pharmacy, Grocery, etc.) with CSV/Excel sales import, live sale/return entry, and per-store ML model retraining.
3. **Forecast & Restock**: 14-day SKU demand forecasting powered by EDA winsorization, 34 leakage-free lag/rolling/calendar features, `SelectFromModel` feature selection, and chronological validation selecting the best model (`RandomForestRegressor`, `ExtraTreesRegressor`, `HistGradientBoostingRegressor`, or `Ridge` + `RobustScaler`) with moving-average cold-start fallback, plus Safety Stock / Reorder Point / EOQ planning and purchase order creation.
4. **Price Suggestions**: Margin recovery and slow-mover clearance price recommendations displaying **Left Over Qty** (`stock_qty` units and estimated days of supply), editable target prices, and working `Apply` price updates persisted to MySQL.
5. **Customers & Bundles**: Customer RFM `KMeans` + `PCA` clustering comparing `StandardScaler` vs `RobustScaler`, 3-mode axis switcher (`Recency vs Monetary`, `Frequency vs Monetary`, `2D PCA`), **Cluster ID & Products Sold** breakdown, and adaptive FP-Growth product bundle recommendations.
6. **Store Assistant**: Query stockout risks, loss alerts, revenue rankings, or search store products directly from MySQL.
7. **Store Health & Alerts**: `IsolationForest` with `RobustScaler` anomaly detection, inventory shrinkage alerts, and live model evaluation metrics (`MAE`, `RMSE`, `R2`, `Silhouette Score`).

## Project Layout
- `backend/app/`: `database.py`, `models.py`, `schemas.py`, `main.py` (MySQL configuration, ORM models, Pydantic schemas, and FastAPI app entry).
- `backend/app/routers/`: `auth.py`, `overview.py`, `store_data.py`, `forecast_replenish.py`, `pricing_operations.py`, `segments_chat.py`.
- `backend/ml_pipeline/`: `preprocess.py`, `seed_mysql.py`, `train_demand.py`, `train_segmentation.py`, `train_anomaly.py`, `run_all.py`.
- `frontend/src/`: `App.jsx`, `context/AppContext.jsx`, `styles/app.css`, `pages/` (`DashboardPage.jsx`, `StoreDataPage.jsx`, `ForecastReplenishPage.jsx`, `PricingPage.jsx`, `SegmentationRecommendPage.jsx`, `ConversationalPage.jsx`, `OperationsModelsPage.jsx`, `LoginPage.jsx`).

## Running Locally
```powershell
# 1. Seed MySQL & train initial demo models (optional if already seeded)
cd D:\ai-retail-analyst\backend
.\.venv\Scripts\python.exe -u ml_pipeline\run_all.py

# 2. Start FastAPI backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. Start React frontend
$env:PATH = "D:\nodejs;" + $env:PATH
cd D:\ai-retail-analyst\frontend
npm run dev -- --host 127.0.0.1 --port 5173
```
