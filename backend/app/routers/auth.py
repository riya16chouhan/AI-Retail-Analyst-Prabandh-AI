import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import Base, SessionLocal, engine, get_db, settings
from app.models import Store, User
from app.schemas import UserLoginRequest, UserRegisterRequest

router = APIRouter(prefix="/api/auth", tags=["Authentication"])

TOKEN_SECRET = os.getenv("AUTH_SECRET", "prabandh-ai-secret-key-2026").encode("utf-8")


# PBKDF2 password hashing and HMAC token helpers
def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt, hex_digest = stored_hash.split("$", 1)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return hmac.compare_digest(dk.hex(), hex_digest)
    except Exception:
        return False


def create_token(user: User) -> str:
    payload = {"uid": user.user_id, "username": user.username, "exp": int(time.time()) + 86400 * 7}
    raw = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
    sig = hmac.new(TOKEN_SECRET, raw.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def decode_token(token: str) -> dict | None:
    try:
        raw, sig = token.split(".", 1)
        expected = hmac.new(TOKEN_SECRET, raw.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(raw.encode("utf-8")).decode("utf-8"))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except Exception:
        return None


def ensure_multitenant_schema() -> None:
    """Create missing tables and safely migrate legacy MySQL schemas to multi-tenant (user_id)."""
    Base.metadata.create_all(bind=engine)

    if engine.dialect.name == "mysql":
        db_name = settings.MYSQL_DB
        with engine.connect() as conn:
            def has_col(table: str, col: str) -> bool:
                res = conn.execute(
                    text(
                        "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS "
                        "WHERE TABLE_SCHEMA=:db AND TABLE_NAME=:tbl AND COLUMN_NAME=:col"
                    ),
                    {"db": db_name, "tbl": table, "col": col},
                ).scalar()
                return bool(res)

            if not has_col("users", "store_type"):
                conn.execute(text("ALTER TABLE users ADD COLUMN store_type VARCHAR(64) NOT NULL DEFAULT 'General Store'"))
            if not has_col("users", "default_currency"):
                conn.execute(text("ALTER TABLE users ADD COLUMN default_currency VARCHAR(8) NOT NULL DEFAULT 'USD'"))

            tenant_tables = [
                "stores", "products", "customers", "promotions", "sales_transactions",
                "inventory_snapshots", "demand_forecasts", "replenishment_orders",
                "operations_alerts", "affinity_rules", "model_metrics",
            ]
            for tbl in tenant_tables:
                if not has_col(tbl, "user_id"):
                    conn.execute(text(f"ALTER TABLE `{tbl}` ADD COLUMN user_id INT NOT NULL DEFAULT 1"))
                    conn.execute(text(f"CREATE INDEX idx_{tbl}_user ON `{tbl}` (user_id)"))

            # Replace global single-column unique indexes on stores/products/customers with per-user composite unique keys
            def has_index(table: str, idx_name: str) -> bool:
                res = conn.execute(
                    text(
                        "SELECT COUNT(*) FROM INFORMATION_SCHEMA.STATISTICS "
                        "WHERE TABLE_SCHEMA=:db AND TABLE_NAME=:tbl AND INDEX_NAME=:idx"
                    ),
                    {"db": db_name, "tbl": table, "idx": idx_name},
                ).scalar()
                return bool(res)

            if has_index("stores", "ix_stores_store_code"):
                is_uniq = conn.execute(
                    text("SELECT NON_UNIQUE FROM INFORMATION_SCHEMA.STATISTICS WHERE TABLE_SCHEMA=:db AND TABLE_NAME='stores' AND INDEX_NAME='ix_stores_store_code' LIMIT 1"),
                    {"db": db_name},
                ).scalar()
                if is_uniq == 0:
                    conn.execute(text("ALTER TABLE stores DROP INDEX ix_stores_store_code, ADD INDEX ix_stores_store_code (store_code)"))
            if not has_index("stores", "uq_user_store_code"):
                conn.execute(text("ALTER TABLE stores ADD UNIQUE INDEX uq_user_store_code (user_id, store_code)"))

            if has_index("products", "ix_products_stock_code"):
                is_uniq = conn.execute(
                    text("SELECT NON_UNIQUE FROM INFORMATION_SCHEMA.STATISTICS WHERE TABLE_SCHEMA=:db AND TABLE_NAME='products' AND INDEX_NAME='ix_products_stock_code' LIMIT 1"),
                    {"db": db_name},
                ).scalar()
                if is_uniq == 0:
                    conn.execute(text("ALTER TABLE products DROP INDEX ix_products_stock_code, ADD INDEX ix_products_stock_code (stock_code)"))
            if not has_index("products", "uq_user_stock_code"):
                conn.execute(text("ALTER TABLE products ADD UNIQUE INDEX uq_user_stock_code (user_id, stock_code)"))

            if has_index("customers", "ix_customers_external_id"):
                is_uniq = conn.execute(
                    text("SELECT NON_UNIQUE FROM INFORMATION_SCHEMA.STATISTICS WHERE TABLE_SCHEMA=:db AND TABLE_NAME='customers' AND INDEX_NAME='ix_customers_external_id' LIMIT 1"),
                    {"db": db_name},
                ).scalar()
                if is_uniq == 0:
                    conn.execute(text("ALTER TABLE customers DROP INDEX ix_customers_external_id, ADD INDEX ix_customers_external_id (external_id)"))
            if not has_index("customers", "uq_user_customer_ext"):
                conn.execute(text("ALTER TABLE customers ADD UNIQUE INDEX uq_user_customer_ext (user_id, external_id)"))

            conn.commit()

    db = SessionLocal()
    try:
        if db.query(User).count() == 0:
            demo = User(
                full_name="Prabandh Retailer",
                username="retailer",
                email="retailer@prabandhai.com",
                password_hash=hash_password("Retail@123"),
                business_name="Online Retail II Demo",
                store_type="Giftware / Retail",
                default_currency="USD",
                role="retailer",
            )
            db.add(demo)
            db.commit()
            db.refresh(demo)
            db.add(
                Store(
                    user_id=demo.user_id,
                    store_code="ST-MAIN-01",
                    name="Online Retail II Flagship",
                    region="Primary",
                    country="United Kingdom",
                    tier="A",
                    square_footage=12000,
                )
            )
            db.commit()
    finally:
        db.close()


def serialize_user(user: User) -> dict:
    return {
        "user_id": user.user_id,
        "full_name": user.full_name,
        "username": user.username,
        "email": user.email,
        "business_name": user.business_name,
        "store_type": user.store_type,
        "default_currency": user.default_currency,
        "role": user.role,
        "created_at": user.created_at.isoformat(),
    }


def get_active_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    """Resolve authenticated user from Bearer token, or default demo user_id=1 for unauthenticated API tools."""
    if authorization and authorization.startswith("Bearer "):
        payload = decode_token(authorization.split(" ", 1)[1].strip())
        if not payload:
            raise HTTPException(status_code=401, detail="Invalid or expired session token.")
        user = db.query(User).filter(User.user_id == payload.get("uid")).first()
        if not user:
            raise HTTPException(status_code=401, detail="User not found.")
        return user
    demo = db.query(User).order_by(User.user_id).first()
    if not demo:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return demo


# Account registration, login, and active-session lookup
@router.post("/register")
def register_user(req: UserRegisterRequest, db: Session = Depends(get_db)):
    username = req.username.strip().lower()
    email = req.email.strip().lower()
    if db.query(User).filter((User.username == username) | (User.email == email)).first():
        raise HTTPException(status_code=409, detail="Username or email already registered.")

    user = User(
        full_name=req.full_name.strip(),
        username=username,
        email=email,
        password_hash=hash_password(req.password),
        business_name=req.business_name.strip() or "My Retail Store",
        store_type=req.store_type.strip() or "General Store",
        default_currency=req.default_currency,
        role="retailer",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    # Create user's initial personal store automatically
    db.add(
        Store(
            user_id=user.user_id,
            store_code="ST-MAIN-01",
            name=user.business_name[:115],
            region=user.store_type,
            country=req.country.strip() or "India",
            tier="A",
            square_footage=2500,
        )
    )
    db.commit()
    return {"access_token": create_token(user), "user": serialize_user(user)}


@router.post("/login")
def login_user(req: UserLoginRequest, db: Session = Depends(get_db)):
    ident = req.identifier.strip().lower()
    user = db.query(User).filter((User.username == ident) | (User.email == ident)).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username/email or password.")
    return {"access_token": create_token(user), "user": serialize_user(user)}


@router.get("/me")
def get_me(authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Not authenticated")
    payload = decode_token(authorization.split(" ", 1)[1].strip())
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    user = db.query(User).filter(User.user_id == payload.get("uid")).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return serialize_user(user)
