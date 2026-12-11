from datetime import date
from typing import Any, List, Optional
from pydantic import BaseModel, Field


# --- Authentication & Personal Store Onboarding Schemas ---
class UserRegisterRequest(BaseModel):
    """Payload for registering a new retailer workspace with store category and currency."""

    full_name: str = Field(..., min_length=2, max_length=120)
    username: str = Field(..., min_length=3, max_length=64)
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=6, max_length=128)
    business_name: str = Field(default="My Retail Store", max_length=160)
    store_type: str = Field(default="General Store", max_length=64)
    default_currency: str = Field(default="INR", pattern="^(INR|USD)$")
    country: str = Field(default="India", max_length=80)


class UserLoginRequest(BaseModel):
    """Payload for signing in with either username or email."""

    identifier: str = Field(..., min_length=2, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)


# --- Forecasting, Replenishment & Operations Schemas ---
class ForecastRequest(BaseModel):
    """Request parameters for custom horizon unit-level demand forecasting."""

    sku_id: int
    store_id: int
    horizon_days: int = Field(default=14, ge=1, le=30)


class ReplenishmentSimulateRequest(BaseModel):
    """What-if simulation inputs for Safety Stock, Reorder Point, and EOQ."""

    sku_id: int
    store_id: int
    service_level_z: float = Field(default=1.65, ge=1.0, le=3.0)
    lead_time_days: int = Field(default=7, ge=1, le=60)


class AlertStatusUpdate(BaseModel):
    """Status toggle payload for resolving or reopening an operations alert."""

    status: str = Field(..., pattern="^(open|resolved)$")


# --- Store Catalog & POS Transaction Schemas ---
class ProductCreateRequest(BaseModel):
    """Payload for adding a new SKU and initializing its store stock level."""

    stock_code: str = Field(..., min_length=2, max_length=32)
    name: str = Field(..., min_length=2, max_length=255)
    category: str = Field(..., min_length=2, max_length=80)
    sub_category: str = Field(default="General", max_length=80)
    unit_cost: float = Field(..., gt=0)
    base_price: float = Field(..., gt=0)
    store_id: int = Field(..., ge=1)
    initial_stock_qty: int = Field(default=50, ge=0, le=100000)
    reorder_point: float = Field(default=20.0, ge=0)
    safety_stock: float = Field(default=8.0, ge=0)
    supplier_lead_time_days: int = Field(default=7, ge=1, le=90)


class RecordSaleRequest(BaseModel):
    """Live POS sale or return/cancellation entry for updating sales and inventory."""

    store_id: int = Field(..., ge=1)
    sku_id: int = Field(..., ge=1)
    qty: int = Field(..., ge=1, le=100000)
    unit_price: Optional[float] = Field(default=None, gt=0)
    customer_external_id: Optional[str] = Field(default=None, max_length=32)
    is_cancelled: bool = Field(default=False)
    tx_date: Optional[date] = None
    invoice_no: Optional[str] = Field(default=None, max_length=32)


# --- Conversational Assistant Schemas ---
class ChatRequest(BaseModel):
    """Chat message and optional forced assistant mode ('auto', 'shopper', or 'analyst')."""

    message: str = Field(..., min_length=1, max_length=500)
    mode: str = Field(default="auto")


class ChatResponse(BaseModel):
    """Structured response payload returned by the conversational endpoint."""

    mode: str
    intent: str
    reply: str
    data: Optional[Any] = None
    suggested_queries: List[str] = []
