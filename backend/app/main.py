"""Disha API. Run from the backend folder:  uvicorn app.main:app --reload

Swagger UI is at /api/docs, ReDoc at /api/redoc, the OpenAPI document at /api/openapi.json
(under /api so they also work on Vercel, which only sends /api/... to the backend).
"""
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import text

from .bootstrap import initialize
from .config import get_settings
from .database import engine
from .routers import admin, auth, chat, staff, student


@asynccontextmanager
async def lifespan(_: FastAPI):
    # On Vercel (VERCEL=1) api/index.py does this once per cold start and catches
    # errors; a failing lifespan would take the whole function down.
    if not os.environ.get("VERCEL"):
        initialize()
    yield


TAGS = [
    {"name": "Auth", "description": "Sign in and the signed-in user. Use **Authorize** with an email and password to try the other endpoints."},
    {"name": "Reference", "description": "Course catalogue, program rules, staff directory and course content."},
    {"name": "Student", "description": "The signed-in student's own record, risk and study plan."},
    {"name": "Meetings", "description": "Upcoming meetings."},
    {"name": "Registrations", "description": "Course registration checks against prerequisites."},
    {"name": "Notifications", "description": "In-app notifications."},
    {"name": "Staff", "description": "At-risk students, assignments, interventions and case outcomes."},
    {"name": "Rules", "description": "Risk and milestone rules, with a preview before applying."},
    {"name": "Imports", "description": "CSV uploads: check, confirm, recalculate."},
    {"name": "Admin", "description": "Academic knowledge documents, users, audit log, settings and system jobs."},
    {"name": "Chat", "description": "Ask Disha."},
    {"name": "System", "description": "Health check."},
]

app = FastAPI(
    title="Disha API",
    version="1.0.0",
    description="Backend for **Disha**, the Student Risk Identification and Intervention Platform (IITM BS, Team 026).",
    openapi_tags=TAGS,
    lifespan=lifespan,
    docs_url="/api/docs", redoc_url="/api/redoc", openapi_url="/api/openapi.json",
)
app.add_middleware(
    CORSMiddleware, allow_origins=get_settings().cors_list, allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"], expose_headers=["ETag"],
)
# JSON compresses about 6:1; the staff dashboard drops from ~100 KB to ~15 KB.
app.add_middleware(GZipMiddleware, minimum_size=1024)
for r in (auth, student, staff, admin, chat):
    app.include_router(r.router)


@app.get("/docs", include_in_schema=False)
def old_docs_link():
    return RedirectResponse("/api/docs")


@app.get("/api/health", tags=["System"], summary="Is the API up and can it reach the database?")
def health():
    """Also reports the database round trip. Every query costs one, so a page that runs
    25 queries is 25 round trips: if db_round_trip_ms is high (say over 20 ms), the
    Vercel function and the Neon database are in different regions. Set "regions" in
    vercel.json to the Vercel region closest to the Neon project's region."""
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))  # opens the connection if needed
            trips = []
            for _ in range(3):
                t = time.perf_counter()
                conn.execute(text("select 1"))
                trips.append((time.perf_counter() - t) * 1000)
    except Exception as exc:  # report it instead of crashing the (serverless) process
        return JSONResponse({"status": "error", "database": "unreachable", "error": type(exc).__name__,
                             "host": engine.url.host}, status_code=503)
    return {"status": "ok", "database": engine.url.host, "db_round_trip_ms": round(min(trips), 1),
            "function_region": os.environ.get("VERCEL_REGION", "local")}
