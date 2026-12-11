import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from ml_pipeline.seed_mysql import seed_all
from ml_pipeline.train_demand import train_demand_models
from ml_pipeline.train_segmentation import train_segmentation_and_affinity
from ml_pipeline.train_anomaly import train_anomaly_models


def run_pipeline():
    """Seed the MySQL demo workspace and train all baseline ML models for user 1."""
    print("=== [1/4] Seeding MySQL with Online Retail II ===", flush=True)
    seed_all(max_skus=200)
    print("=== [2/4] Training Demand Forecasting (RandomForestRegressor) ===", flush=True)
    train_demand_models()
    print("=== [3/4] Training Segmentation & Affinity (RFM KMeans + FP-Growth) ===", flush=True)
    train_segmentation_and_affinity()
    print("=== [4/4] Training Store Anomaly Detection (IsolationForest) ===", flush=True)
    train_anomaly_models()
    print("=== ALL PIPELINES COMPLETE ===", flush=True)


if __name__ == "__main__":
    run_pipeline()
