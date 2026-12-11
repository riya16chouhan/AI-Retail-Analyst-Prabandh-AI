# Prabandh AI Retail Analyst

Multi-tenant retail analytics, demand forecasting, and inventory management app built with **FastAPI**, **MySQL 8**, **Scikit-learn**, **mlxtend (FP-Growth)**, and **React + Vite**.

## Key Features
- **Store Overview**: KPIs, interactive filters, product lookup, monthly/category charts, and recently sold items.
- **My Store Data**: Isolated store workspaces with CSV/XLSX import, live sale/return entry, and per-store ML training.
- **Forecast & Restock**: 14-day SKU demand forecasting, Safety Stock / Reorder Point / EOQ planning, and PO creation.
- **Price Suggestions**: Margin and slow-mover suggestions with leftover stock qty and live price updates.
- **Customers & Bundles**: RFM `KMeans` + `PCA` customer clusters and FP-Growth basket recommendations.
- **Store Assistant & Health**: Natural-language MySQL store queries, `IsolationForest` anomaly alerts, and Light/Dark UI themes.

## Structure
- `backend/app/`: FastAPI app, MySQL models, schemas, and API routers (`auth`, `overview`, `store_data`, `forecast_replenish`, `pricing_operations`, `segments_chat`).
- `backend/ml_pipeline/`: Preprocessing, MySQL seeding, and demand, segmentation, and anomaly trainers.
- `frontend/src/`: React UI pages, shared theme/auth/currency context, and CSS styling.

## Run Locally 
1. Seed MySQL & train initial demo models (optional if already seeded)
cd D:\ai-retail-analyst\backend
.\.venv\Scripts\python.exe -u ml_pipeline\run_all.py

# 2. Start FastAPI backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. Start React frontend
$env:PATH = "D:\nodejs;" + $env:PATH
cd D:\ai-retail-analyst\frontend
npm run dev -- --host 127.0.0.1 --port 5173
