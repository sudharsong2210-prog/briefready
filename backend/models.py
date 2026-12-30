"""Pydantic schemas for BriefReady request/response validation."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

RequirementStatus = Literal["confirmed", "unclear", "missing", "conflict"]
RequirementCategory = Literal[
    "deliverable", "feature", "constraint", "timeline", "responsibility"
]
PriorityLevel = Literal["high", "medium", "low"]
VerificationState = Literal["verified", "downgraded", "not_applicable"]


class PIIWarning(BaseModel):
    kind: Literal["email", "phone", "secret", "card_like", "id_number"]
    match_preview: str = Field(..., description="Masked preview of the detected sensitive snippet")
    message: str


class VagueTermMatch(BaseModel):
    term: str
    category: str
    context: str
    suggestion: str
    count: int = 1


class RequirementItem(BaseModel):
    id: str
    category: RequirementCategory
    title: str
    description: str
    status: RequirementStatus
    evidence_quote: Optional[str] = None
    source: Literal["original", "reply", "inferred"] = "original"
    verification_state: VerificationState = "not_applicable"
    verification_note: Optional[str] = None
    vague_terms: list[str] = Field(default_factory=list)
    owner: Optional[str] = None
    due_date: Optional[str] = None
    conflict_detail: Optional[str] = None

    @field_validator("title", "description")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be empty")
        return cleaned


class ChecklistItem(BaseModel):
    id: str
    task: str
    category: RequirementCategory
    related_requirement_id: Optional[str] = None
    priority: PriorityLevel = "medium"
    status: Literal["ready", "blocked", "needs_info"] = "ready"
    completed: bool = False


class ClarificationQuestion(BaseModel):
    id: str
    priority: PriorityLevel
    category: RequirementCategory
    question: str
    reason: str
    related_requirement_id: Optional[str] = None
    source_status: Literal["unclear", "missing", "conflict"] = "missing"


class EditableBrief(BaseModel):
    project_title: str
    summary: str
    deliverables: list[str] = Field(default_factory=list)
    key_features: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    timeline: str = "Not specified"
    responsibilities: list[str] = Field(default_factory=list)
    assumptions_warning: str = (
        "Items marked Unclear, Missing, or Conflict are NOT confirmed commitments "
        "and require client clarification plus human sign-off."
    )


class VerificationAuditEntry(BaseModel):
    requirement_id: str
    title: str
    original_status: RequirementStatus
    final_status: RequirementStatus
    evidence_quote: Optional[str] = None
    verified: bool
    note: str


class AnalysisMetrics(BaseModel):
    total_requirements: int
    confirmed_count: int
    unclear_count: int
    missing_count: int
    conflict_count: int
    vague_term_count: int
    verified_quotes: int
    downgraded_claims: int
    readiness_score: int = Field(..., ge=0, le=100)


class ChangeLogEntry(BaseModel):
    requirement_id: str
    title: str
    change_type: Literal["resolved", "updated", "conflict", "added", "unchanged"]
    previous_status: Optional[RequirementStatus] = None
    new_status: RequirementStatus
    summary: str


class AnalyzeRequest(BaseModel):
    client_text: str = Field(..., min_length=15, max_length=20000)
    use_demo_mode: Optional[bool] = False


class RefineRequest(BaseModel):
    original_text: str = Field(..., min_length=15, max_length=20000)
    client_reply: str = Field(..., min_length=5, max_length=20000)
    current_requirements: list[RequirementItem]
    previous_replies: list[str] = Field(default_factory=list)
    project_title: Optional[str] = None
    use_demo_mode: Optional[bool] = False


class PIICheckRequest(BaseModel):
    text: str = Field(..., max_length=20000)


class PIICheckResponse(BaseModel):
    has_warnings: bool
    warnings: list[PIIWarning]
    redacted_text: str


class BriefAnalysisResponse(BaseModel):
    engine: Literal["gemini", "local_analyzer"]
    engine_notice: str
    schema_validated: bool = True
    project_title: str
    metrics: AnalysisMetrics
    requirements: list[RequirementItem]
    vague_terms: list[VagueTermMatch]
    pii_warnings: list[PIIWarning]
    brief: EditableBrief
    checklist: list[ChecklistItem]
    questions: list[ClarificationQuestion]
    verification_audit: list[VerificationAuditEntry]
    change_log: list[ChangeLogEntry] = Field(default_factory=list)
