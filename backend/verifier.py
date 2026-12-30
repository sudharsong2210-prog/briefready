"""Deterministic verification, vague-term detection, and PII scanning utilities."""

from __future__ import annotations

import re
from typing import Iterable

from .models import (
    AnalysisMetrics,
    ChecklistItem,
    ClarificationQuestion,
    EditableBrief,
    PIIWarning,
    RequirementCategory,
    RequirementItem,
    VagueTermMatch,
    VerificationAuditEntry,
)

# Catalog of vague terms highlighted in client requests with concrete clarification guidance.
VAGUE_TERMS_CATALOG: list[dict[str, str]] = [
    {
        "term": "modern",
        "pattern": r"\bmodern(?:ized|ize)?\b",
        "category": "Design Preference",
        "suggestion": "Ask for 2–3 reference websites, brand colors, typography, or layout examples.",
    },
    {
        "term": "simple",
        "pattern": r"\bsimple\b",
        "category": "Scope / UX",
        "suggestion": "Clarify exact screen count, required steps, and features intentionally excluded from v1.",
    },
    {
        "term": "ASAP",
        "pattern": r"\b(?:asap|as soon as possible|urgently|right away)\b",
        "category": "Timeline",
        "suggestion": "Replace with a concrete target launch date, MVP milestone, and priority trade-offs.",
    },
    {
        "term": "soon",
        "pattern": r"\bsoon\b",
        "category": "Timeline",
        "suggestion": "Confirm a specific calendar date or week for review and final handover.",
    },
    {
        "term": "clean",
        "pattern": r"\bclean\b",
        "category": "Design Preference",
        "suggestion": "Define visual density, whitespace preferences, and whether a design system exists.",
    },
    {
        "term": "fast",
        "pattern": r"\b(?:fast|quick|quickly|speedy)\b",
        "category": "Performance",
        "suggestion": "Set measurable targets (e.g., page load under 2 seconds on 4G mobile).",
    },
    {
        "term": "user-friendly",
        "pattern": r"\buser[- ]friendly\b",
        "category": "UX / Usability",
        "suggestion": "Specify target user persona, accessibility standard (e.g., WCAG AA), and key user flows.",
    },
    {
        "term": "easy",
        "pattern": r"\beasy(?:-to-use| to use)?\b",
        "category": "UX / Usability",
        "suggestion": "Define who the primary user is and what task must be completed without training.",
    },
    {
        "term": "intuitive",
        "pattern": r"\bintuitive\b",
        "category": "UX / Usability",
        "suggestion": "Request wireframes or benchmark apps demonstrating the expected navigation flow.",
    },
    {
        "term": "scalable",
        "pattern": r"\bscalable\b",
        "category": "Architecture",
        "suggestion": "Quantify expected concurrent users, data volume, and growth horizon (6–12 months).",
    },
    {
        "term": "mobile-friendly",
        "pattern": r"\b(?:mobile[- ]friendly|responsive)\b",
        "category": "Compatibility",
        "suggestion": "Specify supported devices, minimum viewport widths, and priority browsers.",
    },
    {
        "term": "nice",
        "pattern": r"\b(?:nice|cool|awesome|attractive|sleek)\b",
        "category": "Design Preference",
        "suggestion": "Gather concrete visual inspiration instead of subjective adjectives.",
    },
    {
        "term": "professional",
        "pattern": r"\bprofessional\b",
        "category": "Design / Tone",
        "suggestion": "Confirm brand guidelines, tone of copy, and industry peer examples.",
    },
    {
        "term": "basic",
        "pattern": r"\bbasic\b",
        "category": "Scope",
        "suggestion": "List exact must-have vs. out-of-scope features to avoid scope creep.",
    },
    {
        "term": "affordable",
        "pattern": r"\b(?:affordable|cheap|low[- ]cost|reasonable budget)\b",
        "category": "Budget",
        "suggestion": "Request a specific numeric budget range or fixed cap and phasing priorities.",
    },
    {
        "term": "flexible",
        "pattern": r"\bflexible\b",
        "category": "Architecture / Process",
        "suggestion": "Specify which settings, workflows, or fields must actually be configurable.",
    },
    {
        "term": "secure",
        "pattern": r"\bsecure\b",
        "category": "Security",
        "suggestion": "Clarify concrete requirements: auth method, roles, HTTPS, compliance (GDPR/HIPAA).",
    },
    {
        "term": "seamless",
        "pattern": r"\bseamless\b",
        "category": "Integration / UX",
        "suggestion": "Specify which systems connect, sync frequency, and failure-handling behavior.",
    },
    {
        "term": "maybe",
        "pattern": r"\b(?:maybe|probably|possibly|ideally|might)\b",
        "category": "Uncertainty",
        "suggestion": "Confirm whether this item is required for MVP, phase 2, or optional.",
    },
    {
        "term": "etc.",
        "pattern": r"\betc\.?\b|\band more\b|\band stuff\b",
        "category": "Open-Ended Scope",
        "suggestion": "Replace open-ended lists with an exhaustive, signed-off scope inventory.",
    },
]

_PII_PATTERNS: list[dict[str, str]] = [
    {
        "kind": "email",
        "pattern": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
        "message": "Email address detected. Remove client emails before sending text to an AI API.",
    },
    {
        "kind": "phone",
        "pattern": r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3,5}\)?[\s.-]?)?\d{3,5}[\s.-]?\d{4}(?!\d)",
        "message": "Phone number detected. Redact personal contact numbers to protect privacy.",
    },
    {
        "kind": "secret",
        "pattern": r"\b(?:AIza[0-9A-Za-z\-_]{16,}|sk-[0-9A-Za-z]{16,}|ghp_[0-9A-Za-z]{20,}|password\s*[:=]\s*\S+)\b",
        "message": "Possible API key, token, or password detected! Never paste credentials into briefs.",
    },
    {
        "kind": "card_like",
        "pattern": r"\b(?:\d{4}[\s-]){3}\d{4}\b",
        "message": "Possible payment card number detected. Remove immediately before processing.",
    },
    {
        "kind": "id_number",
        "pattern": r"\b\d{3}-\d{2}-\d{4}\b|\b\d{4}\s\d{4}\s\d{4}\b",
        "message": "Possible government ID (SSN/Aadhaar-like) detected. Do not share personal IDs.",
    },
]


def _normalize(text: str) -> str:
    """Lowercase and collapse whitespace/quotes for reliable substring verification."""
    text = text.lower()
    text = text.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _mask_snippet(value: str) -> str:
    if len(value) <= 6:
        return "***"
    return f"{value[:2]}•••{value[-2:]}"


def detect_pii(text: str) -> tuple[list[PIIWarning], str]:
    """Scan user text for likely personal information or credentials."""
    warnings: list[PIIWarning] = []
    redacted = text
    seen: set[tuple[str, str]] = set()

    for rule in _PII_PATTERNS:
        kind = rule["kind"]
        for match in re.finditer(rule["pattern"], text, flags=re.IGNORECASE):
            raw = match.group(0).strip()
            # Filter out harmless year/budget ranges masquerading as phone numbers.
            if kind == "phone":
                digits = re.sub(r"\D", "", raw)
                if len(digits) < 9 or len(digits) > 15:
                    continue
            if kind == "card_like":
                digits = re.sub(r"\D", "", raw)
                if len(digits) != 16:
                    continue
            key = (kind, raw.lower())
            if key in seen:
                continue
            seen.add(key)
            warnings.append(
                PIIWarning(
                    kind=kind,  # type: ignore[arg-type]
                    match_preview=_mask_snippet(raw),
                    message=rule["message"],
                )
            )
            redacted = redacted.replace(raw, f"[REDACTED_{kind.upper()}]")

    return warnings, redacted


def detect_vague_terms(text: str) -> list[VagueTermMatch]:
    """Find ambiguous words/phrases in the client request with action suggestions."""
    results: list[VagueTermMatch] = []
    for entry in VAGUE_TERMS_CATALOG:
        matches = list(re.finditer(entry["pattern"], text, flags=re.IGNORECASE))
        if not matches:
            continue
        first = matches[0]
        start = max(0, first.start() - 28)
        end = min(len(text), first.end() + 28)
        snippet = text[start:end].replace("\n", " ").strip()
        if start > 0:
            snippet = "…" + snippet
        if end < len(text):
            snippet = snippet + "…"
        results.append(
            VagueTermMatch(
                term=entry["term"],
                category=entry["category"],
                context=snippet,
                suggestion=entry["suggestion"],
                count=len(matches),
            )
        )
    return results


def quote_exists_in_source(quote: str | None, source_text: str) -> bool:
    """Return True if the exact supporting quote (normalized) exists in source text."""
    if not quote or len(quote.strip()) < 3:
        return False
    norm_quote = _normalize(quote).strip('"\'.,;:')
    norm_source = _normalize(source_text)
    if len(norm_quote) < 3:
        return False
    return norm_quote in norm_source


def verify_requirements(
    requirements: list[RequirementItem],
    source_text: str,
    reply_texts: Iterable[str] = (),
) -> tuple[list[RequirementItem], list[VerificationAuditEntry]]:
    """
    Verify supporting quotes against the original request (and any client replies).
    Any requirement marked 'confirmed' without verifiable evidence is automatically
    downgraded to 'unclear' so unsupported claims are never trusted blindly.
    """
    combined_source = "\n\n".join([source_text, *reply_texts])
    verified_items: list[RequirementItem] = []
    audit: list[VerificationAuditEntry] = []

    for req in requirements:
        original_status = req.status
        updated = req.model_copy(deep=True)

        if req.status == "confirmed":
            has_evidence = quote_exists_in_source(req.evidence_quote, combined_source)
            if has_evidence:
                updated.verification_state = "verified"
                updated.verification_note = "Supporting quote verified verbatim in provided text."
                audit.append(
                    VerificationAuditEntry(
                        requirement_id=req.id,
                        title=req.title,
                        original_status=original_status,
                        final_status=updated.status,
                        evidence_quote=req.evidence_quote,
                        verified=True,
                        note="Quote matched normalized source text.",
                    )
                )
            else:
                updated.status = "unclear"
                updated.verification_state = "downgraded"
                updated.verification_note = (
                    "Downgraded from Confirmed to Unclear: supporting quote was missing "
                    "or not found verbatim in the client's text."
                )
                audit.append(
                    VerificationAuditEntry(
                        requirement_id=req.id,
                        title=req.title,
                        original_status=original_status,
                        final_status=updated.status,
                        evidence_quote=req.evidence_quote,
                        verified=False,
                        note="Unsupported claim prevented from being treated as Confirmed.",
                    )
                )
        elif req.status in ("unclear", "conflict") and req.evidence_quote:
            has_evidence = quote_exists_in_source(req.evidence_quote, combined_source)
            if has_evidence:
                updated.verification_state = "verified"
                updated.verification_note = "Flagged phrase verified in provided text."
                audit.append(
                    VerificationAuditEntry(
                        requirement_id=req.id,
                        title=req.title,
                        original_status=original_status,
                        final_status=updated.status,
                        evidence_quote=req.evidence_quote,
                        verified=True,
                        note="Quoted phrase located in source text.",
                    )
                )
            else:
                updated.evidence_quote = None
                updated.verification_state = "downgraded"
                updated.verification_note = "Suggested quote removed because it was not in source text."
                audit.append(
                    VerificationAuditEntry(
                        requirement_id=req.id,
                        title=req.title,
                        original_status=original_status,
                        final_status=updated.status,
                        evidence_quote=req.evidence_quote,
                        verified=False,
                        note="Unmatched quote stripped for transparency.",
                    )
                )
        else:
            updated.verification_state = "not_applicable"
            updated.verification_note = (
                "No direct quote expected for missing requirements."
                if req.status == "missing"
                else None
            )

        verified_items.append(updated)

    return verified_items, audit


def compute_metrics(
    requirements: list[RequirementItem],
    vague_terms: list[VagueTermMatch],
    audit: list[VerificationAuditEntry],
) -> AnalysisMetrics:
    confirmed = sum(1 for r in requirements if r.status == "confirmed")
    unclear = sum(1 for r in requirements if r.status == "unclear")
    missing = sum(1 for r in requirements if r.status == "missing")
    conflict = sum(1 for r in requirements if r.status == "conflict")
    total = len(requirements)
    vague_total = sum(v.count for v in vague_terms)
    verified_quotes = sum(1 for a in audit if a.verified)
    downgraded = sum(1 for r in requirements if r.verification_state == "downgraded")

    if total == 0:
        score = 0
    else:
        raw = ((confirmed * 1.0) + (unclear * 0.45)) / total * 100
        penalty = min(15, conflict * 8)
        score = max(0, min(100, round(raw - penalty)))

    return AnalysisMetrics(
        total_requirements=total,
        confirmed_count=confirmed,
        unclear_count=unclear,
        missing_count=missing,
        conflict_count=conflict,
        vague_term_count=vague_total,
        verified_quotes=verified_quotes,
        downgraded_claims=downgraded,
        readiness_score=score,
    )


def build_brief_from_requirements(
    project_title: str,
    requirements: list[RequirementItem],
) -> EditableBrief:
    def format_line(req: RequirementItem) -> str:
        prefix = {
            "confirmed": "[Confirmed]",
            "unclear": "[Needs Clarification]",
            "missing": "[Missing]",
            "conflict": "[CONFLICT]",
        }[req.status]
        return f"{prefix} {req.title}: {req.description}"

    deliverables = [format_line(r) for r in requirements if r.category == "deliverable"]
    features = [format_line(r) for r in requirements if r.category == "feature"]
    constraints = [format_line(r) for r in requirements if r.category == "constraint"]
    responsibilities = [
        format_line(r) for r in requirements if r.category == "responsibility"
    ]
    timeline_items = [r for r in requirements if r.category == "timeline"]
    timeline = (
        "; ".join(
            f"{r.title} ({r.status.upper()}): {r.due_date or r.description}"
            for r in timeline_items
        )
        if timeline_items
        else "Not specified — target dates must be confirmed with the client."
    )

    confirmed = sum(1 for r in requirements if r.status == "confirmed")
    open_items = len(requirements) - confirmed
    summary = (
        f"{project_title} contains {len(requirements)} extracted requirements: "
        f"{confirmed} confirmed with verified source evidence and {open_items} "
        f"requiring clarification, definition, or conflict resolution before development kick-off."
    )

    return EditableBrief(
        project_title=project_title,
        summary=summary,
        deliverables=deliverables or ["[Missing] Confirm primary deliverable(s) and handover format."],
        key_features=features or ["[Missing] Confirm detailed feature list and MVP scope."],
        constraints=constraints or ["[Missing] Confirm technical, budget, and compliance constraints."],
        timeline=timeline,
        responsibilities=responsibilities
        or ["[Missing] Confirm who provides copy, design assets, API access, and final QA approval."],
    )


def build_checklist(requirements: list[RequirementItem]) -> list[ChecklistItem]:
    items: list[ChecklistItem] = []
    for idx, req in enumerate(requirements, start=1):
        if req.status == "confirmed":
            status = "ready"
            priority = "medium"
            task = f"Implement / deliver: {req.title}"
        elif req.status == "conflict":
            status = "blocked"
            priority = "high"
            task = f"Resolve conflict before building: {req.title}"
        elif req.status == "missing":
            status = "needs_info"
            priority = "high" if req.category in ("timeline", "deliverable", "constraint") else "medium"
            task = f"Obtain missing specification: {req.title}"
        else:
            status = "needs_info"
            priority = "high" if req.category in ("timeline", "constraint") else "medium"
            task = f"Clarify scope & acceptance criteria: {req.title}"

        items.append(
            ChecklistItem(
                id=f"CHK-{idx:02d}",
                task=task,
                category=req.category,
                related_requirement_id=req.id,
                priority=priority,  # type: ignore[arg-type]
                status=status,  # type: ignore[arg-type]
                completed=False,
            )
        )
    return items


def _priority_for_requirement(req: RequirementItem) -> str:
    if req.status == "conflict":
        return "high"
    if req.category in ("timeline", "deliverable", "constraint") and req.status == "missing":
        return "high"
    if req.vague_terms and req.category in ("timeline", "feature"):
        return "high"
    if req.status in ("missing", "unclear"):
        return "medium"
    return "low"


def _default_question_for(req: RequirementItem) -> tuple[str, str]:
    title_low = req.title.lower()
    if req.status == "conflict":
        detail = req.conflict_detail or req.description
        return (
            f"We noticed conflicting details regarding '{req.title}' ({detail}). Which requirement should we follow?",
            "Direct contradiction between the original request and follow-up reply.",
        )
    if "deadline" in title_low or "timeline" in title_low or req.category == "timeline":
        return (
            f"What is the exact target date (and key milestone dates) for {req.title.lower()}?",
            "A vague or missing timeline prevents realistic sprint and resource planning.",
        )
    if "budget" in title_low:
        return (
            "What is your approved budget range or cap, and how should we prioritize features if trade-offs are needed?",
            "No budget constraint was stated in the request.",
        )
    if "auth" in title_low or "login" in title_low or "role" in title_low:
        return (
            "Do users need login/accounts, and if so, which roles (e.g., Admin, Staff, Customer) and sign-in methods are required?",
            "Authentication and permissions heavily impact architecture and security scope.",
        )
    if "hosting" in title_low or "deploy" in title_low or "domain" in title_low:
        return (
            "Where should the application be hosted (existing cloud provider, domain, or our recommendation), and who owns billing/access?",
            "Deployment environment and ownership are currently unspecified.",
        )
    if "design" in title_low or "brand" in title_low:
        return (
            f"For '{req.title}', could you share 2–3 reference sites, brand colors, logos, or existing Figma/wireframe files?",
            "Subjective design words ('modern', 'clean', etc.) can be interpreted very differently.",
        )
    if "payment" in title_low:
        return (
            "Which payment gateway(s), currencies, tax/invoice rules, and refund workflows must be supported?",
            "Payment integration details are required before estimating or coding checkout.",
        )
    if "content" in title_low or "copy" in title_low or "asset" in title_low or req.category == "responsibility":
        return (
            f"Who will be responsible for providing and approving '{req.title.lower()}', and by what date?",
            "Clear ownership prevents delivery bottlenecks during development.",
        )
    if req.vague_terms:
        joined = ", ".join(f'"{t}"' for t in req.vague_terms[:3])
        return (
            f"You mentioned {joined} for '{req.title}'. Could you share concrete criteria or examples so we build to the exact expectation?",
            f"Contains ambiguous wording ({joined}) that needs measurable definition.",
        )
    return (
        f"Could you clarify the specific requirements and acceptance criteria for '{req.title}'?",
        "Requirement is incomplete or missing supporting confirmation.",
    )


def build_questions(requirements: list[RequirementItem]) -> list[ClarificationQuestion]:
    """Generate prioritised clarification questions ONLY for unresolved or conflicting items."""
    order = {"high": 0, "medium": 1, "low": 2}
    questions: list[ClarificationQuestion] = []

    unresolved = [r for r in requirements if r.status in ("conflict", "missing", "unclear")]
    for idx, req in enumerate(unresolved, start=1):
        q_text, reason = _default_question_for(req)
        priority = _priority_for_requirement(req)
        questions.append(
            ClarificationQuestion(
                id=f"Q-{idx:02d}",
                priority=priority,  # type: ignore[arg-type]
                category=req.category,
                question=q_text,
                reason=reason,
                related_requirement_id=req.id,
                source_status=req.status,  # type: ignore[arg-type]
            )
        )

    questions.sort(key=lambda q: order[q.priority])
    for i, q in enumerate(questions, start=1):
        q.id = f"Q-{i:02d}"
    return questions
