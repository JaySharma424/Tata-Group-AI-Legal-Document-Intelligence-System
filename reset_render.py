import os

from sqlalchemy import create_engine
from backend.database import Base
from backend import models

EXTERNAL_DB_URL = os.environ.get("DATABASE_URL")
if not EXTERNAL_DB_URL:
    raise RuntimeError("Set DATABASE_URL before resetting the database.")
if os.environ.get("CONFIRM_DATABASE_RESET") != "YES":
    raise RuntimeError("Set CONFIRM_DATABASE_RESET=YES to reset the database.")

# Ensure protocol prefix matches SQLAlchemy requirements
if EXTERNAL_DB_URL.startswith("postgres://"):
    EXTERNAL_DB_URL = EXTERNAL_DB_URL.replace("postgres://", "postgresql://", 1)

print("🔌 Connecting to Render PostgreSQL database...")
engine = create_engine(EXTERNAL_DB_URL)

print("⚠️  Dropping all existing tables...")
Base.metadata.drop_all(bind=engine)

print("✨ Recreating clean database schema...")
Base.metadata.create_all(bind=engine)

print("✅ Success! Your Render PostgreSQL database has been completely reset.")