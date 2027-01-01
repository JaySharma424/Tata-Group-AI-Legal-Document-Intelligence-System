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
    """Apply idempotent column additions on PostgreSQL and SQLite."""
    migrations = {
        "extracted_clauses": {
            "proposed_redline": "TEXT",
            "rag_reference_used": "VARCHAR(255) DEFAULT 'POL-IND-2026-01'",
        },
        "documents": {
            "review_status": "VARCHAR(80) NOT NULL DEFAULT 'PENDING_REVIEW'",
        },
    }
    try:
        with engine.begin() as connection:
            for table_name, columns in migrations.items():
                existing = {
                    column["name"]
                    for column in inspect(connection).get_columns(table_name)
                }
                for column_name, column_ddl in columns.items():
                    if column_name not in existing:
                        connection.execute(text(
                            f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_ddl}"
                        ))
            # RAGAS values are NULL until a real evaluation has been run.
            if "documents" in inspect(connection).get_table_names():
                connection.execute(text("""
                    UPDATE documents
                    SET ragas_faithfulness = NULL,
                        ragas_answer_relevancy = NULL,
                        ragas_context_precision = NULL,
                        ragas_context_recall = NULL
                    WHERE COALESCE(ragas_faithfulness, 0) = 0
                      AND COALESCE(ragas_answer_relevancy, 0) = 0
                      AND COALESCE(ragas_context_precision, 0) = 0
                      AND COALESCE(ragas_context_recall, 0) = 0
                """))
        print("Database schema verified.")
    except Exception as exc:
        logging.exception("Database schema upgrade failed (%s).", type(exc).__name__)
        raise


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

# Never expose exception text, SQL details or provider responses to clients.
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logging.exception("Unhandled request exception (%s).", type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal Server Error"},
    )

# -------------------------------------------------------------------------
# CENTRALIZED API GATEWAY MOUNTING
# -------------------------------------------------------------------------
app.include_router(api_router, prefix="/api/v1")