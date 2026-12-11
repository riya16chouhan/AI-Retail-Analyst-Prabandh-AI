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

### 1. Prerequisites
- **Python 3.10+**, **Node.js 18+**, and a running **MySQL 8.0** server.

### 2. Clone & Configure Backend
```powershell
git clone https://github.com/riya16chouhan/AI-Retail-Analyst-Prabandh-AI.git
cd AI-Retail-Analyst-Prabandh-AI\backend

# Copy environment template and update MySQL credentials in .env
copy .env.example .env

# Create virtual environment and install Python packages
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
Edit `backend\.env` with your local MySQL details (`MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DB=ai_retail_analyst`).

### 3. Optional: Seed Demo Data & Train ML Models
If you place `online_retail_II.xlsx` inside `data/`, run the pipeline to populate demo MySQL records and train baseline models:
```powershell
cd backend
.\.venv\Scripts\python.exe -u ml_pipeline\run_all.py
```
*(You can also skip seeding and register a new store account in the UI to upload your own CSV/XLSX sales data under **My Store Data**.)*

### 4. Start the Backend Server
```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
- API Health Check: `http://127.0.0.1:8000/api/health`
- API Docs (Swagger): `http://127.0.0.1:8000/docs`

### 5. Install & Start the Frontend (New Terminal)
```powershell
cd frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```
Open **`http://127.0.0.1:5173/`** in your browser. Use **Create Account** to create an isolated store workspace (or click **Demo Fill** if seeded: `retailer` / `Retail@123`).

### 6. Deploy in Production with Node.js
Build the React bundle and serve `dist/` + `/api` proxy through the included Node.js server ([frontend/server.js](frontend/server.js)) while FastAPI (`port 8000`) is running:
```powershell
cd frontend
npm run build
$env:PORT = "4173"
$env:API_TARGET = "http://127.0.0.1:8000"
npm start
```
Production app URL: **`http://127.0.0.1:4173/`** (configurable via `HOST`, `PORT`, and `API_TARGET` environment variables).

### 7. Deploy to Cloud Host (Render)
This repo includes a [`render.yaml`](render.yaml) Blueprint that provisions:
- `prabandh-ai-db`: Render Managed PostgreSQL (`free` plan)
- `prabandh-ai-backend`: Python FastAPI + ML service (`rootDir: backend`)
- `prabandh-ai-frontend`: Node.js production server (`rootDir: frontend`, serving `dist/` + proxying `/api` to the backend)

1. In Render Dashboard, choose **New -> Blueprint** and connect `riya16chouhan/AI-Retail-Analyst-Prabandh-AI`.
2. Click **Apply** to deploy all three resources and open the generated `https://prabandh-ai-frontend.onrender.com` URL.
