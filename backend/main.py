"""FastAPI entrypoint for BriefReady — stateless, privacy-first AI brief builder."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .analyzer import SAMPLE_SCENARIOS, analyze_request, refine_with_reply
from .models import (
    AnalyzeRequest,
    BriefAnalysisResponse,
    PIICheckRequest,
    PIICheckResponse,
    RefineRequest,
)
from .verifier import detect_pii

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

app = FastAPI(
    title="BriefReady API",
    description=(
        "Stateless API that converts unclear client project requests into verified, "
        "structured, and editable development briefs with zero login or database storage."
    ),
    version="1.0.0",
)


@app.get("/api/health")
def health_check() -> dict[str, object]:
    """Report backend status and whether a Gemini API key is configured server-side."""
    has_key = bool(os.getenv("GEMINI_API_KEY", "").strip())
    return {
        "status": "ok",
        "gemini_configured": has_key,
        "mode": "gemini" if has_key else "local_analyzer",
        "storage": "none (stateless)",
    }


@app.get("/api/samples")
def list_samples() -> dict[str, list[dict[str, str]]]:
    """Provide realistic sample client requests and replies for testing/demos."""
    return {"samples": SAMPLE_SCENARIOS}


@app.post("/api/pii-check", response_model=PIICheckResponse)
def check_pii(payload: PIICheckRequest) -> PIICheckResponse:
    """Detect potential personal information or credentials before analysis."""
    warnings, redacted = detect_pii(payload.text)
    return PIICheckResponse(
        has_warnings=bool(warnings),
        warnings=warnings,
        redacted_text=redacted,
    )


@app.post("/api/analyze", response_model=BriefAnalysisResponse)
def analyze_endpoint(payload: AnalyzeRequest) -> BriefAnalysisResponse:
    """Analyze pasted client text and return a Pydantic-validated, verified brief."""
    return analyze_request(
        client_text=payload.client_text,
        use_demo_mode=bool(payload.use_demo_mode),
    )


@app.post("/api/refine", response_model=BriefAnalysisResponse)
def refine_endpoint(payload: RefineRequest) -> BriefAnalysisResponse:
    """Update requirements using a client reply and detect any conflicts."""
    return refine_with_reply(
        original_text=payload.original_text,
        client_reply=payload.client_reply,
        current_requirements=payload.current_requirements,
        previous_replies=payload.previous_replies,
        project_title=payload.project_title,
        use_demo_mode=bool(payload.use_demo_mode),
    )


# Serve static frontend assets (HTML, CSS, JS)
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "index.html"))
