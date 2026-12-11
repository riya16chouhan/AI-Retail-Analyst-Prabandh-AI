from datetime import date, datetime
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.database import Base


# Account and store entities (scoped per user_id)
class User(Base):
    """Registered retailer account owning an isolated store workspace and ML models."""

    __tablename__ = "users"

    user_id = Column(Integer, primary_key=True, autoincrement=True)
    full_name = Column(String(120), nullable=False)
    username = Column(String(64), unique=True, nullable=False, index=True)
    email = Column(String(160), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    business_name = Column(String(160), nullable=False, default="Prabandh Retail")
    store_type = Column(String(64), nullable=False, default="General Store")
    default_currency = Column(String(8), nullable=False, default="INR")
    role = Column(String(32), nullable=False, default="retailer")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Store(Base):
    """Physical or regional store branch scoped per user account."""

    __tablename__ = "stores"

    store_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    store_code = Column(String(32), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    region = Column(String(80), nullable=False)
    country = Column(String(80), nullable=False)
    tier = Column(String(4), nullable=False, default="A")
    square_footage = Column(Integer, nullable=False, default=2500)

    __table_args__ = (UniqueConstraint("user_id", "store_code", name="uq_user_store_code"),)


# Product catalog, customer profiles, and promotions
class Product(Base):
    """Store SKU catalog with unit cost, pricing, and replenishment metadata."""

    __tablename__ = "products"

    sku_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    stock_code = Column(String(32), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    category = Column(String(80), nullable=False, index=True)
    sub_category = Column(String(80), nullable=False)
    unit_cost = Column(Float, nullable=False)
    base_price = Column(Float, nullable=False)
    current_price = Column(Float, nullable=False)
    elasticity = Column(Float, nullable=False, default=-1.2)
    lifecycle_stage = Column(String(24), nullable=False, default="maturity")
    supplier_lead_time_days = Column(Integer, nullable=False, default=7)
    shelf_life_days = Column(Integer, nullable=False, default=180)
    abc_class = Column(String(2), nullable=False, default="B")
    xyz_class = Column(String(2), nullable=False, default="Y")

    __table_args__ = (UniqueConstraint("user_id", "stock_code", name="uq_user_stock_code"),)


class Customer(Base):
    """Customer profile storing computed RFM values, KMeans cluster, and 2D PCA coordinates."""

    __tablename__ = "customers"

    customer_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    external_id = Column(String(32), nullable=False, index=True)
    country = Column(String(80), nullable=False, default="India")
    recency_days = Column(Integer, nullable=False, default=30)
    frequency = Column(Integer, nullable=False, default=1)
    monetary = Column(Float, nullable=False, default=0.0)
    rfm_cluster = Column(Integer, nullable=False, default=0)
    segment_label = Column(String(64), nullable=False, default="Regular Buyers")
    pca_x = Column(Float, nullable=False, default=0.0)
    pca_y = Column(Float, nullable=False, default=0.0)

    __table_args__ = (UniqueConstraint("user_id", "external_id", name="uq_user_customer_ext"),)


class Promotion(Base):
    """Historical or seasonal promotional event linked to sales lines."""

    __tablename__ = "promotions"

    promo_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    name = Column(String(120), nullable=False)
    promo_type = Column(String(32), nullable=False)
    category = Column(String(80), nullable=False)
    discount_pct = Column(Float, nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    uplift_pct = Column(Float, nullable=False, default=0.0)
    roi = Column(Float, nullable=False, default=0.0)
    cannibalization_pct = Column(Float, nullable=False, default=0.0)


# Sales transactions and store stock snapshots
class SalesTransaction(Base):
    """POS invoice line item (valid sales and separated returns/cancellations)."""

    __tablename__ = "sales_transactions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    invoice_no = Column(String(32), nullable=False, index=True)
    tx_date = Column(Date, nullable=False, index=True)
    store_id = Column(Integer, ForeignKey("stores.store_id"), nullable=False, index=True)
    sku_id = Column(Integer, ForeignKey("products.sku_id"), nullable=False, index=True)
    customer_id = Column(Integer, ForeignKey("customers.customer_id"), nullable=True, index=True)
    qty = Column(Integer, nullable=False)
    unit_price = Column(Float, nullable=False)
    discount_pct = Column(Float, nullable=False, default=0.0)
    total_amount = Column(Float, nullable=False)
    is_cancelled = Column(Boolean, nullable=False, default=False)
    promo_id = Column(Integer, ForeignKey("promotions.promo_id"), nullable=True)

    store = relationship("Store")
    product = relationship("Product")

    __table_args__ = (
        Index("idx_sales_store_sku_date", "store_id", "sku_id", "tx_date"),
        Index("idx_sales_user_date", "user_id", "tx_date"),
    )


class InventorySnapshot(Base):
    """Current stock on hand, safety stock, reorder point, and days of supply per store-SKU."""

    __tablename__ = "inventory_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    snapshot_date = Column(Date, nullable=False, index=True)
    store_id = Column(Integer, ForeignKey("stores.store_id"), nullable=False, index=True)
    sku_id = Column(Integer, ForeignKey("products.sku_id"), nullable=False, index=True)
    on_hand_qty = Column(Integer, nullable=False)
    on_order_qty = Column(Integer, nullable=False, default=0)
    physical_count_qty = Column(Integer, nullable=False)
    reorder_point = Column(Float, nullable=False, default=20.0)
    safety_stock = Column(Float, nullable=False, default=8.0)
    days_of_supply = Column(Float, nullable=False, default=14.0)

    store = relationship("Store")
    product = relationship("Product")


# Forecasts, purchase orders, alerts, basket rules, and model metrics
class DemandForecast(Base):
    """14-day future unit demand forecast generated by RandomForest or MovingAvg-ColdStart."""

    __tablename__ = "demand_forecasts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    sku_id = Column(Integer, ForeignKey("products.sku_id"), nullable=False, index=True)
    store_id = Column(Integer, ForeignKey("stores.store_id"), nullable=False, index=True)
    forecast_date = Column(Date, nullable=False, index=True)
    predicted_qty = Column(Float, nullable=False)
    lower_bound = Column(Float, nullable=False)
    upper_bound = Column(Float, nullable=False)
    model_used = Column(String(64), nullable=False)


class ReplenishmentOrder(Base):
    """Purchase orders raised from automated replenishment or manual approval."""

    __tablename__ = "replenishment_orders"

    po_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    store_id = Column(Integer, ForeignKey("stores.store_id"), nullable=False)
    sku_id = Column(Integer, ForeignKey("products.sku_id"), nullable=False)
    current_stock = Column(Integer, nullable=False)
    reorder_point = Column(Float, nullable=False)
    safety_stock = Column(Float, nullable=False)
    recommended_qty = Column(Integer, nullable=False)
    estimated_cost = Column(Float, nullable=False)
    status = Column(String(24), nullable=False, default="draft")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    store = relationship("Store")
    product = relationship("Product")


class OperationsAlert(Base):
    """Loss prevention alerts (IsolationForest POS void anomalies and inventory shrinkage)."""

    __tablename__ = "operations_alerts"

    alert_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    store_id = Column(Integer, ForeignKey("stores.store_id"), nullable=False, index=True)
    sku_id = Column(Integer, ForeignKey("products.sku_id"), nullable=True)
    alert_date = Column(Date, nullable=False, default=date.today)
    alert_type = Column(String(40), nullable=False)
    severity = Column(String(16), nullable=False)
    anomaly_score = Column(Float, nullable=False)
    description = Column(Text, nullable=False)
    status = Column(String(24), nullable=False, default="open")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    store = relationship("Store")
    product = relationship("Product")


class AffinityRule(Base):
    """FP-Growth market basket association rule linking antecedent to consequent SKUs."""

    __tablename__ = "affinity_rules"

    rule_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    antecedent_code = Column(String(32), nullable=False, index=True)
    antecedent_name = Column(String(255), nullable=False)
    consequent_code = Column(String(32), nullable=False, index=True)
    consequent_name = Column(String(255), nullable=False)
    support = Column(Float, nullable=False)
    confidence = Column(Float, nullable=False)
    lift = Column(Float, nullable=False)


class ModelMetric(Base):
    """Per-user evaluation scores (R2, RMSE, MAE, Silhouette) for trained ML models."""

    __tablename__ = "model_metrics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, default=1, index=True)
    module_name = Column(String(64), nullable=False)
    model_name = Column(String(64), nullable=False)
    metric_name = Column(String(64), nullable=False)
    metric_value = Column(Float, nullable=False)
    details_json = Column(Text, nullable=True)
    trained_at = Column(DateTime, nullable=False, default=datetime.utcnow)
