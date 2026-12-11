from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.database import SessionLocal, settings
from app.routers import auth, forecast_replenish, overview, pricing_operations, segments_chat, store_data

# FastAPI setup and CORS configuration
app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Prabandh AI retail analytics and store inventory API.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register API routers
app.include_router(auth.router)
app.include_router(overview.router)
app.include_router(store_data.router)
app.include_router(forecast_replenish.forecast_router)
app.include_router(forecast_replenish.replenish_router)
app.include_router(pricing_operations.pricing_router)
app.include_router(pricing_operations.operations_router)
app.include_router(segments_chat.segments_router)
app.include_router(segments_chat.chat_router)


# Startup migration and demo rollup cache warmup
@app.on_event("startup")
def on_startup():
    auth.ensure_multitenant_schema()
    db = SessionLocal()
    try:
        overview.get_rollup_df(db, user_id=1)
    finally:
        db.close()


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": settings.PROJECT_NAME, "version": settings.VERSION}
