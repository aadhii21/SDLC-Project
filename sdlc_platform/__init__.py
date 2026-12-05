"""Web-based, approval-driven SDLC platform.

Layering (business logic never lives in the API or the frontend):
    sdlc_platform/db        -- SQLAlchemy models (system of record)
    sdlc_platform/services  -- approval engine, artifacts, knowledge, integrations glue
    sdlc_platform/workflow  -- LangGraph workflow built from a stage registry
    sdlc_platform/api       -- FastAPI routers (thin)
"""
