from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import logging
import os
from dotenv import load_dotenv
from sqlalchemy import inspect, text
from backend.database import engine, Base
from backend import models
from backend.api.v1.router import api_router

load_dotenv() 

# Issue all DDL statements to create mapped database tables if they do not exist
Base.metadata.create_all(bind=engine)

def ensure_database_schema_upgrades():
    """Automatically adds missing columns to live PostgreSQL tables without manual migrations."""
    try:
        with engine.begin() as connection:
            connection.execute(text("""
                ALTER TABLE extracted_clauses 
                ADD COLUMN IF NOT EXISTS proposed_redline TEXT;
            """))
            connection.execute(text("""
                ALTER TABLE extracted_clauses 
                ADD COLUMN IF NOT EXISTS rag_reference_used VARCHAR(255) DEFAULT 'POL-IND-2026-01';
            """))
            connection.execute(text("""
                ALTER TABLE documents
                ADD COLUMN IF NOT EXISTS review_status VARCHAR(80) NOT NULL DEFAULT 'PENDING_REVIEW';
            """))
            print("✅ Database schema verified: document review status and clause metadata columns exist.")
    except Exception as e:
        print(f"⚠️ Schema migration notice: {e}")


def ensure_user_approval_schema():
    """Migrate approval fields without changing existing users' access."""
    if engine.dialect.name == "sqlite":
        existing_columns = {
            column["name"] for column in inspect(engine).get_columns("users")
        }
        with engine.begin() as connection:
            if "approval_status" not in existing_columns:
                connection.execute(text(
                    "ALTER TABLE users ADD COLUMN approval_status VARCHAR(20) NOT NULL DEFAULT 'APPROVED'"
                ))
            if "approved_by" not in existing_columns:
                connection.execute(text(
                    "ALTER TABLE users ADD COLUMN approved_by VARCHAR(320)"
                ))
            if "approved_at" not in existing_columns:
                connection.execute(text(
                    "ALTER TABLE users ADD COLUMN approved_at TIMESTAMP"
                ))
            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_users_approval_status ON users (approval_status)"
            ))
        return

    with engine.begin() as connection:
        connection.execute(text("""
            ALTER TABLE users
            ADD COLUMN IF NOT EXISTS approval_status VARCHAR(20) NOT NULL DEFAULT 'APPROVED';
        """))
        connection.execute(text("""
            ALTER TABLE users
            ADD COLUMN IF NOT EXISTS approved_by VARCHAR(320);
        """))
        connection.execute(text("""
            ALTER TABLE users
            ADD COLUMN IF NOT EXISTS approved_at TIMESTAMP;
        """))
        connection.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_users_approval_status ON users (approval_status);
        """))


ensure_database_schema_upgrades()
ensure_user_approval_schema()

app = FastAPI(title="Tata AI Legal Intelligence API", version="1.0.0")

# -------------------------------------------------------------------------
# HEALTH CHECK (Supports Render and Cloud Run)
# -------------------------------------------------------------------------
@app.get("/")
@app.head("/")
async def health_check():
    """Unauthenticated health check for Render deployment."""
    return {"status": "healthy", "service": "tata-ai-backend", "version": "v2-async"}

# -------------------------------------------------------------------------
# CORS CONFIGURATION
# -------------------------------------------------------------------------
allowed_origins = [
    "https://tata-ai-frontend.onrender.com",
    "http://localhost:5173",
    "http://localhost:3000",
    "http://127.0.0.1:5173",
]
frontend_origin = os.getenv("FRONTEND_ORIGIN", "").rstrip("/")
if frontend_origin and frontend_origin not in allowed_origins:
    allowed_origins.append(frontend_origin)

allow_origin_regex = r"https://([a-zA-Z0-9-]+\.)*onrender\.com"

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=allow_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
    max_age=86400,
)

# Global Exception Handler to guarantee CORS headers on 500 errors
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logging.error(f"Unhandled Exception: {exc}", exc_info=True)
    origin = request.headers.get("origin", "https://tata-ai-frontend.onrender.com")
    return JSONResponse(
        status_code=500,
        content={"detail": f"Internal Server Error: {str(exc)}"},
        headers={
            "Access-Control-Allow-Origin": origin if origin in allowed_origins or "onrender.com" in origin else allowed_origins[0],
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Headers": "*",
            "Access-Control-Allow-Methods": "*",
        }
    )

# -------------------------------------------------------------------------
# CENTRALIZED API GATEWAY MOUNTING
# -------------------------------------------------------------------------
app.include_router(api_router, prefix="/api/v1")