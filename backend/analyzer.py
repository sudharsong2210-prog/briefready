"""BriefReady analysis engine: Gemini API integration + deterministic local fallback."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Optional

from .models import (
    BriefAnalysisResponse,
    ChangeLogEntry,
    RequirementItem,
)
from .verifier import (
    build_brief_from_requirements,
    build_checklist,
    build_questions,
    compute_metrics,
    detect_pii,
    detect_vague_terms,
    verify_requirements,
)

# Built-in sample client requests + matching replies for instant testing and demos.
SAMPLE_SCENARIOS: list[dict[str, str]] = [
    {
        "id": "ecommerce",
        "label": "E-commerce Redesign (Classic Vague Email)",
        "project_title": "Online Store Redesign",
        "client_text": (
            "Hi team, we need a modern, clean e-commerce website redesign for our handmade "
            "skincare brand ASAP. Customers should be able to browse products by category, "
            "add items to a cart, and check out easily with UPI and cards. We also want a "
            "simple admin panel where our staff can update product prices and inventory. "
            "It must be mobile-friendly and fast. Please send a prototype soon so our "
            "marketing lead can review it. Maybe we can add customer loyalty points and etc. "
            "You can reach out to ops@glowleaf-demo.example if you need photos."
        ),
        "sample_reply": (
            "Thanks for the questions! Target launch is March 30, 2027, and we want a "
            "clickable prototype by March 5. Our budget cap is $4,500 fixed. For payments, "
            "please use Razorpay (UPI + cards, INR only). Keep loyalty points out of v1 — "
            "phase 2 only. Staff need one Admin role and customers can check out as guests "
            "without login. Wait, instead of March 30, our investor demo moved so launch "
            "needs to be March 18 actually! Our marketing lead will deliver product photos "
            "and copy on Google Drive by March 2. Host it on our existing Vercel + Supabase account."
        ),
    },
    {
        "id": "clinic",
        "label": "Clinic Appointment Portal (Healthcare Brief)",
        "project_title": "Clinic Appointment Booking Portal",
        "client_text": (
            "We run a dental clinic and want a simple, professional patient booking portal. "
            "Patients should pick a doctor, choose an available time slot, and receive a "
            "confirmation reminder. Receptionists need a daily calendar view to reschedule "
            "or cancel bookings. We already have a logo and brand colors (navy and teal). "
            "Make sure it is secure and intuitive for older patients."
        ),
        "sample_reply": (
            "We need SMS reminders via Twilio and email confirmations. Only receptionists "
            "and doctors need login (email + password); patients book with phone verification. "
            "Target beta date is April 15, 2027, budget around $6,000. We must store basic "
            "patient contact info with role-based access and encrypted HTTPS backups. "
            "Our clinic manager will supply doctor schedules and service prices next Monday. "
            "Also, deploy on AWS Lightsail managed by our IT contractor."
        ),
    },
    {
        "id": "restaurant",
        "label": "Restaurant Ordering App (Chat Fragment)",
        "project_title": "Cafe Table QR Ordering Web App",
        "client_text": (
            "Hey! Need a cool mobile-friendly QR menu & ordering app for our cafe. "
            "Guests scan the QR at the table, view the menu with photos, and send orders "
            "straight to the kitchen screen. Needs to work super fast during weekend rush "
            "and be scalable if we open two more branches. Launch asap before the summer festival!"
        ),
        "sample_reply": (
            "Summer festival starts May 10, 2027, so final go-live must be May 3. "
            "We'll pay $3,200 total for v1. Support 1 branch for now (up to 40 tables, "
            "200 orders/hour). Pay at counter after eating — no online payment gateway in v1! "
            "Kitchen needs a tablet web view with audio alert and Ready/Served buttons. "
            "Actually, we changed our mind: we do want optional Apple Pay / card checkout at the table too."
        ),
    },
]


def _extract_sentence_with(text: str, keywords: list[str]) -> Optional[str]:
    """Return the first sentence/clause containing any keyword for exact quote grounding."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]
    for sent in sentences:
        low = sent.lower()
        if any(re.search(kw, low) for kw in keywords):
            # Keep quote crisp and verbatim (<= 160 chars if possible).
            if len(sent) <= 180:
                return sent
            for kw in keywords:
                m = re.search(kw, sent, flags=re.IGNORECASE)
                if m:
                    start = max(0, m.start() - 40)
                    end = min(len(sent), m.end() + 90)
                    return sent[start:end].strip(" ,;.")
    return None


def _guess_title(text: str) -> str:
    low = text.lower()
    if any(k in low for k in ("e-commerce", "ecommerce", "online store", "checkout", "cart")):
        return "E-Commerce Web Application"
    if any(k in low for k in ("clinic", "patient", "dental", "appointment", "doctor")):
        return "Patient Appointment Booking Portal"
    if any(k in low for k in ("restaurant", "cafe", "qr menu", "kitchen", "table")):
        return "Restaurant QR Ordering Web App"
    if any(k in low for k in ("portfolio", "landing page", "brochure")):
        return "Marketing / Portfolio Website"
    if any(k in low for k in ("dashboard", "analytics", "crm", "erp")):
        return "Internal Management Dashboard"
    words = re.findall(r"[A-Za-z0-9]+", text)[:6]
    return (" ".join(words).title() + " Project") if words else "Client Software Project"


def _local_extract_requirements(text: str) -> tuple[str, list[RequirementItem]]:
    """Deterministic, high-signal requirement extractor for demo / offline operation."""
    low = text.lower()
    reqs: list[RequirementItem] = []
    idx = 1

    def add(
        category: str,
        title: str,
        description: str,
        status: str,
        quote: Optional[str] = None,
        vague: Optional[list[str]] = None,
        owner: Optional[str] = None,
        due_date: Optional[str] = None,
        source: str = "original",
    ) -> None:
        nonlocal idx
        reqs.append(
            RequirementItem(
                id=f"REQ-{idx:02d}",
                category=category,  # type: ignore[arg-type]
                title=title,
                description=description,
                status=status,  # type: ignore[arg-type]
                evidence_quote=quote,
                source=source,  # type: ignore[arg-type]
                vague_terms=vague or [],
                owner=owner,
                due_date=due_date,
            )
        )
        idx += 1

    title = _guess_title(text)

    # 1. Core Deliverable
    deliv_quote = _extract_sentence_with(
        text, [r"\bwebsite\b", r"\bweb app\b", r"\bportal\b", r"\bapp\b", r"\bplatform\b", r"\bdashboard\b", r"\bredesign\b"]
    )
    if deliv_quote:
        vague_hits = [w for w in ("modern", "clean", "simple", "cool", "professional") if re.search(rf"\b{w}\b", deliv_quote, re.I)]
        add(
            "deliverable",
            "Primary Web Application Deliverable",
            f"Build the requested {title.lower()} based on client specifications.",
            "confirmed",
            quote=deliv_quote,
            vague=vague_hits,
        )
    else:
        add(
            "deliverable",
            "Primary Deliverable Format",
            "Target platform (responsive web, native mobile, desktop, or prototype) is not stated.",
            "missing",
        )

    # 2. Prototype / Review deliverable
    proto_quote = _extract_sentence_with(text, [r"\bprototype\b", r"\bmockup\b", r"\bwireframe\b", r"\bdemo\b"])
    if proto_quote:
        vague_hits = [w for w in ("soon", "asap", "quick") if re.search(rf"\b{w}\b", proto_quote, re.I)]
        add(
            "deliverable",
            "Interactive Prototype for Review",
            "Client requested an early prototype for stakeholder review prior to full build.",
            "unclear" if vague_hits else "confirmed",
            quote=proto_quote,
            vague=vague_hits,
        )

    # 3. Domain / functional features
    feature_rules = [
        (
            "Catalog, Search & Shopping Cart",
            [r"\bbrowse\b", r"\bcategor", r"\bcart\b", r"\bproduct"],
            "Allow customers to browse items by category and manage items inside a shopping cart.",
        ),
        (
            "Payment & Checkout Flow",
            [r"\bcheck ?out\b", r"\bupi\b", r"\bcard\b", r"\bpayment\b", r"\bstripe\b", r"\brazorpay\b"],
            "Support checkout and payment processing as stated in the client request.",
        ),
        (
            "Admin / Staff Management Panel",
            [r"\badmin\b", r"\bstaff\b", r"\binventory\b", r"\bprice"],
            "Provide staff controls to manage prices, stock/inventory, or operational records.",
        ),
        (
            "Doctor & Time-Slot Booking Flow",
            [r"\bpick a doctor\b", r"\btime slot\b", r"\bbooking\b", r"\bappointment\b"],
            "Patients select a provider and available time slot to confirm an appointment.",
        ),
        (
            "Confirmation & Reminder Notifications",
            [r"\breminder\b", r"\bconfirmation\b", r"\bnotification\b", r"\bsms\b"],
            "Send automated confirmations/reminders (channel and provider still need confirmation).",
        ),
        (
            "Receptionist Calendar & Rescheduling",
            [r"\bcalendar\b", r"\breschedul\b", r"\bcancel\b", r"\breception"],
            "Provide a daily calendar view allowing staff to reschedule or cancel bookings.",
        ),
        (
            "QR Menu & Kitchen Order Screen",
            [r"\bqr\b", r"\bmenu\b", r"\bkitchen\b", r"\border"],
            "Guests scan a table QR code to browse the menu and push orders directly to a kitchen screen.",
        ),
        (
            "Customer Loyalty / Optional Extras",
            [r"\bloyalty\b", r"\betc\.", r"\bmaybe\b", r"\bmight\b"],
            "Optional feature mentioned tentatively; must be confirmed as MVP or Phase 2.",
        ),
    ]

    for f_title, kws, f_desc in feature_rules:
        q = _extract_sentence_with(text, kws)
        if not q:
            continue
        is_tentative = bool(re.search(r"\b(maybe|might|possibly|etc\.|ideally|reminder)\b", q, re.I)) and f_title in (
            "Customer Loyalty / Optional Extras",
            "Confirmation & Reminder Notifications",
        )
        vague_hits = [
            w for w in ("simple", "easy", "easily", "maybe", "etc.", "fast") if re.search(rf"\b{w}\b", q, re.I)
        ]
        status = "unclear" if (is_tentative or f_title == "Customer Loyalty / Optional Extras") else "confirmed"
        add("feature", f_title, f_desc, status, quote=q, vague=vague_hits)

    # Ensure at least one feature exists for generic requests
    if not any(r.category == "feature" for r in reqs):
        add(
            "feature",
            "Core Feature Breakdown",
            "Detailed list of user stories, pages, and interactive workflows is missing.",
            "missing",
        )

    # 4. Constraints: Performance, Responsive, Security, Design, Budget, Hosting
    perf_q = _extract_sentence_with(text, [r"\bmobile[- ]friendly\b", r"\bresponsive\b", r"\bfast\b", r"\bscalable\b"])
    if perf_q:
        vague_hits = [w for w in ("mobile-friendly", "fast", "scalable", "super fast") if re.search(rf"\b{w}\b", perf_q, re.I)]
        add(
            "constraint",
            "Performance, Responsiveness & Scale",
            "Expectations around speed, device support, or scale are stated qualitatively without metrics.",
            "unclear",
            quote=perf_q,
            vague=vague_hits,
        )

    design_q = _extract_sentence_with(text, [r"\bmodern\b", r"\bclean\b", r"\bbrand\b", r"\blogo\b", r"\bcolors?\b", r"\bintuitiv", r"\bcool\b", r"\bprofessional\b"])
    if design_q:
        vague_hits = [w for w in ("modern", "clean", "cool", "professional", "intuitive", "simple") if re.search(rf"\b{w}\b", design_q, re.I)]
        has_concrete_brand = bool(re.search(r"\b(logo|brand colors|navy|teal|figma)\b", design_q, re.I))
        add(
            "constraint",
            "UI/UX & Brand Design Direction",
            "Design assets partially mentioned; concrete visual guidelines and references still needed."
            if has_concrete_brand
            else "Style direction relies on subjective adjectives without references or brand guidelines.",
            "unclear",
            quote=design_q,
            vague=vague_hits,
        )

    sec_q = _extract_sentence_with(text, [r"\bsecure\b", r"\bsecurity\b", r"\bprivacy\b", r"\bcompliance\b", r"\bhipaa\b", r"\bgdpr\b"])
    if sec_q:
        add(
            "constraint",
            "Security & Data Protection",
            "Security is requested without specifying encryption, compliance, backup, or audit requirements.",
            "unclear",
            quote=sec_q,
            vague=["secure"],
        )

    # Deliberately check for key missing items common in vague briefs
    if not re.search(r"(\$|€|£|₹|\bbudget\b|\busd\b|\binr\b|\bprice\b\s*cap)", low):
        add(
            "constraint",
            "Project Budget & Cost Cap",
            "No budget range or commercial constraint was specified in the client request.",
            "missing",
        )

    if not re.search(r"\b(aws|vercel|netlify|render|supabase|firebase|azure|gcp|heroku|hosting|domain|deploy)\b", low):
        add(
            "constraint",
            "Hosting, Domain & Deployment Target",
            "Deployment infrastructure, domain ownership, and maintenance responsibilities are not stated.",
            "missing",
        )

    if not re.search(r"\b(auth|login|sign[- ]?in|sso|oauth|guest checkout|password|role[- ]based)\b", low):
        add(
            "feature",
            "User Authentication & Access Roles",
            "Not specified whether customers/users require accounts, roles, or guest workflows.",
            "missing",
        )

    # 5. Timeline / Deadline
    date_match = re.search(
        r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}(?:,?\s*\d{4})?)\b",
        text,
        re.I,
    )
    time_q = _extract_sentence_with(text, [r"\basap\b", r"\bsoon\b", r"\bdeadline\b", r"\blaunch\b", r"\bbefore\b", r"\bfestival\b", r"\bdate\b"])
    if date_match:
        add(
            "timeline",
            "Target Delivery Deadline",
            f"Client mentioned a concrete target date ({date_match.group(0)}).",
            "confirmed",
            quote=time_q or date_match.group(0),
            due_date=date_match.group(0),
        )
    elif time_q:
        vague_hits = [w for w in ("ASAP", "soon") if re.search(rf"\b{w}\b", time_q, re.I)]
        add(
            "timeline",
            "Target Delivery Deadline",
            "Urgency is expressed without a firm launch date or milestone schedule.",
            "unclear",
            quote=time_q,
            vague=vague_hits,
        )
    else:
        add(
            "timeline",
            "Target Delivery Deadline",
            "No launch date, milestone dates, or sprint cadence specified.",
            "missing",
        )

    # 6. Responsibilities
    resp_q = _extract_sentence_with(text, [r"\bmarketing lead\b", r"\breview\b", r"\bphotos?\b", r"\bcontent\b", r"\bmanager\b", r"\bcopy\b"])
    if resp_q:
        add(
            "responsibility",
            "Client Content, Assets & Review Ownership",
            "Stakeholder review or asset sharing is mentioned, but handover deadlines need confirmation.",
            "unclear",
            quote=resp_q,
            owner="Client stakeholder",
        )
    else:
        add(
            "responsibility",
            "Client Content, Assets & Approval Ownership",
            "Unclear who will supply final copy, images, test accounts, and sign-off.",
            "missing",
        )

    return title, reqs


def _local_refine_requirements(
    current_requirements: list[RequirementItem],
    client_reply: str,
) -> tuple[list[RequirementItem], list[ChangeLogEntry]]:
    """
    Merge a client reply into the existing requirement list, resolving answered gaps
    and explicitly flagging contradictions/conflicts for follow-up.
    """
    reply_low = client_reply.lower()
    updated_list: list[RequirementItem] = []
    changelog: list[ChangeLogEntry] = []

    def reply_quote(patterns: list[str]) -> Optional[str]:
        return _extract_sentence_with(client_reply, patterns)

    # Detect explicit contradiction signals inside the reply
    has_date_change = bool(
        re.search(r"\b(instead of|moved|changed|actually|earlier|pushed)\b", reply_low)
        and re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}\b", reply_low)
    )
    has_payment_conflict = bool(
        re.search(r"\bno online payment\b", reply_low)
        and re.search(r"\b(changed our mind|do want .*pay|apple pay|card checkout)\b", reply_low)
    )

    for req in current_requirements:
        prev_status = req.status
        new_req = req.model_copy(deep=True)
        title_low = req.title.lower()

        if "budget" in title_low:
            q = reply_quote([r"\$\s?\d", r"₹\s?\d", r"\bbudget\b", r"\bfixed\b", r"\binr\b", r"\busd\b"])
            if q:
                new_req.status = "confirmed"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.description = f"Budget clarified in client reply: {q}"
                new_req.vague_terms = []

        elif "hosting" in title_low or "deploy" in title_low:
            q = reply_quote([r"\bvercel\b", r"\bsupabase\b", r"\baws\b", r"\bnetlify\b", r"\bhost\b", r"\bdeploy\b", r"\blightsail\b"])
            if q:
                new_req.status = "confirmed"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.description = f"Deployment target confirmed: {q}"

        elif "auth" in title_low or "role" in title_low:
            q = reply_quote([r"\brole\b", r"\blogin\b", r"\bguest\b", r"\bpassword\b", r"\bphone verification\b"])
            if q:
                new_req.status = "confirmed"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.description = f"Access & authentication rules clarified: {q}"

        elif "payment" in title_low:
            if has_payment_conflict:
                q = reply_quote([r"\bchanged our mind\b", r"\bapple pay\b", r"\bcard checkout\b"]) or reply_quote([r"\bno online payment\b"])
                new_req.status = "conflict"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.conflict_detail = (
                    "Reply first stated 'no online payment gateway in v1' and later requested card/Apple Pay checkout at the table."
                )
            else:
                q = reply_quote([r"\brazorpay\b", r"\bstripe\b", r"\bno online payment\b", r"\bpay at counter\b", r"\bpayment\b"])
                if q:
                    new_req.status = "confirmed"
                    new_req.evidence_quote = q
                    new_req.source = "reply"
                    new_req.description = f"Payment workflow updated from reply: {q}"

        elif "loyalty" in title_low or "optional" in title_low:
            q = reply_quote([r"\bloyalty\b", r"\bphase 2\b", r"\bout of v1\b"])
            if q:
                new_req.status = "confirmed"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.description = f"Scope decision confirmed: {q}"
                new_req.vague_terms = []

        elif "deadline" in title_low or req.category == "timeline":
            if has_date_change:
                q = reply_quote([r"\binstead of\b", r"\bmoved\b", r"\bactually\b"])
                new_req.status = "conflict"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.conflict_detail = (
                    "Reply contains two different launch dates (an earlier target date contradicting the first date in the same thread)."
                )
            else:
                q = reply_quote([r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}\b", r"\btarget\b", r"\blaunch\b"])
                if q:
                    date_m = re.search(
                        r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}(?:,?\s*\d{4})?\b",
                        q,
                        re.I,
                    )
                    new_req.status = "confirmed"
                    new_req.evidence_quote = q
                    new_req.source = "reply"
                    new_req.due_date = date_m.group(0) if date_m else None
                    new_req.description = f"Timeline clarified: {q}"
                    new_req.vague_terms = []

        elif "prototype" in title_low:
            q = reply_quote([r"\bprototype\b"])
            if q:
                new_req.status = "confirmed"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.description = f"Prototype schedule confirmed: {q}"
                new_req.vague_terms = []

        elif "reminder" in title_low or "notification" in title_low:
            q = reply_quote([r"\bsms\b", r"\btwilio\b", r"\bemail confirmation\b", r"\breminder\b"])
            if q:
                new_req.status = "confirmed"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.description = f"Notification channels confirmed: {q}"

        elif "security" in title_low:
            q = reply_quote([r"\bhttps\b", r"\bencrypted\b", r"\brole-based\b", r"\bbackup\b"])
            if q:
                new_req.status = "confirmed"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.description = f"Security baseline confirmed: {q}"
                new_req.vague_terms = []

        elif req.category == "responsibility":
            q = reply_quote([r"\bdeliver\b", r"\bsupply\b", r"\bgoogle drive\b", r"\bmarketing lead\b", r"\bmanager\b"])
            if q:
                new_req.status = "confirmed"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.description = f"Ownership confirmed: {q}"

        elif "performance" in title_low or "scale" in title_low:
            q = reply_quote([r"\bbranch\b", r"\btables\b", r"\borders/hour\b", r"\bconcurrent\b"])
            if q:
                new_req.status = "confirmed"
                new_req.evidence_quote = q
                new_req.source = "reply"
                new_req.description = f"Capacity target confirmed: {q}"
                new_req.vague_terms = []

        # Also handle cafe payment conflict if requirement title was QR Menu or generic
        if has_payment_conflict and "qr menu" in title_low and not any("payment" in r.title.lower() for r in current_requirements):
            q = reply_quote([r"\bchanged our mind\b", r"\bapple pay\b"]) or reply_quote([r"\bno online payment\b"])
            extra = RequirementItem(
                id=f"REQ-{len(current_requirements) + 1:02d}",
                category="feature",
                title="Table Payment Checkout",
                description="Conflicting guidance on whether customers pay at counter or online at the table.",
                status="conflict",
                evidence_quote=q,
                source="reply",
                conflict_detail="Reply states 'no online payment gateway in v1' and then requests optional Apple Pay / card checkout.",
            )
            changelog.append(
                ChangeLogEntry(
                    requirement_id=extra.id,
                    title=extra.title,
                    change_type="conflict",
                    previous_status=None,
                    new_status="conflict",
                    summary="New contradiction detected in client reply regarding online payments.",
                )
            )
            updated_list.append(new_req)
            updated_list.append(extra)
            continue

        if new_req.status != prev_status:
            if new_req.status == "conflict":
                c_type = "conflict"
                summary = f"Conflict flagged ({prev_status} → conflict). Human & client resolution required."
            elif new_req.status == "confirmed":
                c_type = "resolved"
                summary = f"Resolved ({prev_status} → confirmed) using verified evidence from client reply."
            else:
                c_type = "updated"
                summary = f"Status changed ({prev_status} → {new_req.status})."
            changelog.append(
                ChangeLogEntry(
                    requirement_id=new_req.id,
                    title=new_req.title,
                    change_type=c_type,  # type: ignore[arg-type]
                    previous_status=prev_status,
                    new_status=new_req.status,
                    summary=summary,
                )
            )

        updated_list.append(new_req)

    return updated_list, changelog


def _call_gemini_json(prompt: str) -> Optional[dict]:
    """Call Gemini REST API securely using GEMINI_API_KEY env var (stdlib urllib)."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash").strip() or "gemini-2.0-flash"
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text_out = body["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text_out)
    except (urllib.error.URLError, KeyError, IndexError, ValueError, TimeoutError):
        return None


def _build_gemini_analyze_prompt(client_text: str) -> str:
    return (
        "You are BriefReady, a strict software requirements analyst.\n"
        "Analyze the client request below and return STRICT JSON matching this structure:\n"
        "{\n"
        '  "project_title": "Short title",\n'
        '  "requirements": [\n'
        "    {\n"
        '      "id": "REQ-01",\n'
        '      "category": "deliverable|feature|constraint|timeline|responsibility",\n'
        '      "title": "Short requirement name",\n'
        '      "description": "Clear actionable summary",\n'
        '      "status": "confirmed|unclear|missing",\n'
        '      "evidence_quote": "EXACT verbatim substring from the client text, or null if missing",\n'
        '      "vague_terms": ["modern"],\n'
        '      "owner": null,\n'
        '      "due_date": null\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Rules:\n"
        "1. NEVER invent details. Every confirmed item MUST copy an exact verbatim quote from the client text.\n"
        "2. Always include missing critical items (deadline, budget, hosting, auth/roles, stakeholder ownership) if absent.\n"
        "3. Flag vague terms such as modern, simple, ASAP, fast, clean, scalable, etc.\n\n"
        f"CLIENT REQUEST:\n\"\"\"\n{client_text}\n\"\"\""
    )


def _build_gemini_refine_prompt(
    original_text: str,
    current_requirements: list[RequirementItem],
    client_reply: str,
) -> str:
    existing_json = json.dumps([r.model_dump() for r in current_requirements], indent=2)
    return (
        "You are BriefReady, updating an existing requirements list using a new client reply.\n"
        "Return STRICT JSON:\n"
        "{\n"
        '  "requirements": [ ...same schema as existing, adding conflict_detail if contradicting... ],\n'
        '  "change_log": [\n'
        "    {\n"
        '      "requirement_id": "REQ-01",\n'
        '      "title": "Title",\n'
        '      "change_type": "resolved|updated|conflict|added",\n'
        '      "previous_status": "missing|unclear|confirmed|conflict|null",\n'
        '      "new_status": "confirmed|unclear|missing|conflict",\n'
        '      "summary": "Brief explanation"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Rules:\n"
        "1. Only mark a requirement confirmed if an exact verbatim quote exists in the original text or reply.\n"
        "2. If the client reply contradicts earlier text or contradicts itself, mark status as 'conflict'.\n\n"
        f"ORIGINAL REQUEST:\n\"\"\"\n{original_text}\n\"\"\"\n\n"
        f"CURRENT REQUIREMENTS:\n{existing_json}\n\n"
        f"NEW CLIENT REPLY:\n\"\"\"\n{client_reply}\n\"\"\""
    )


def analyze_request(client_text: str, use_demo_mode: bool = False) -> BriefAnalysisResponse:
    """Analyze a raw client request, verify evidence quotes, validate via Pydantic."""
    pii_warnings, _ = detect_pii(client_text)
    vague_terms = detect_vague_terms(client_text)

    engine = "local_analyzer"
    engine_notice = (
        "Running built-in deterministic Analyzer (Demo Mode). Set GEMINI_API_KEY in your "
        "environment to enable live Gemini LLM analysis."
    )
    project_title = ""
    raw_requirements: list[RequirementItem] = []

    if not use_demo_mode and os.getenv("GEMINI_API_KEY", "").strip():
        llm_data = _call_gemini_json(_build_gemini_analyze_prompt(client_text))
        if llm_data and isinstance(llm_data.get("requirements"), list):
            try:
                project_title = str(llm_data.get("project_title") or _guess_title(client_text))
                raw_requirements = [RequirementItem.model_validate(item) for item in llm_data["requirements"]]
                engine = "gemini"
                engine_notice = (
                    f"Analyzed with Gemini API ({os.getenv('GEMINI_MODEL', 'gemini-2.0-flash')}) "
                    "and verified against original source text."
                )
            except Exception:
                raw_requirements = []

    if not raw_requirements:
        project_title, raw_requirements = _local_extract_requirements(client_text)

    verified_reqs, audit = verify_requirements(raw_requirements, client_text)
    metrics = compute_metrics(verified_reqs, vague_terms, audit)
    brief = build_brief_from_requirements(project_title, verified_reqs)
    checklist = build_checklist(verified_reqs)
    questions = build_questions(verified_reqs)

    return BriefAnalysisResponse(
        engine=engine,  # type: ignore[arg-type]
        engine_notice=engine_notice,
        schema_validated=True,
        project_title=project_title,
        metrics=metrics,
        requirements=verified_reqs,
        vague_terms=vague_terms,
        pii_warnings=pii_warnings,
        brief=brief,
        checklist=checklist,
        questions=questions,
        verification_audit=audit,
        change_log=[],
    )


def refine_with_reply(
    original_text: str,
    client_reply: str,
    current_requirements: list[RequirementItem],
    previous_replies: list[str] | None = None,
    project_title: str | None = None,
    use_demo_mode: bool = False,
) -> BriefAnalysisResponse:
    """Update requirements using a client reply and regenerate questions only for unresolved items."""
    all_replies = [*(previous_replies or []), client_reply]
    combined_text = "\n\n".join([original_text, *all_replies])
    pii_warnings, _ = detect_pii(combined_text)
    vague_terms = detect_vague_terms(combined_text)

    engine = "local_analyzer"
    engine_notice = (
        "Updated using built-in deterministic Analyzer (Demo Mode). "
        "Follow-up questions were regenerated strictly for unresolved or conflicting items."
    )
    merged_reqs: list[RequirementItem] = []
    changelog: list[ChangeLogEntry] = []

    if not use_demo_mode and os.getenv("GEMINI_API_KEY", "").strip():
        llm_data = _call_gemini_json(
            _build_gemini_refine_prompt(original_text, current_requirements, client_reply)
        )
        if llm_data and isinstance(llm_data.get("requirements"), list):
            try:
                merged_reqs = [RequirementItem.model_validate(item) for item in llm_data["requirements"]]
                changelog = [ChangeLogEntry.model_validate(c) for c in llm_data.get("change_log", [])]
                engine = "gemini"
                engine_notice = (
                    f"Updated with Gemini API ({os.getenv('GEMINI_MODEL', 'gemini-2.0-flash')}) "
                    "and re-verified against original request + client reply."
                )
            except Exception:
                merged_reqs = []

    if not merged_reqs:
        merged_reqs, changelog = _local_refine_requirements(current_requirements, client_reply)

    verified_reqs, audit = verify_requirements(merged_reqs, original_text, all_replies)
    resolved_title = project_title or _guess_title(original_text)
    metrics = compute_metrics(verified_reqs, vague_terms, audit)
    brief = build_brief_from_requirements(resolved_title, verified_reqs)
    checklist = build_checklist(verified_reqs)
    questions = build_questions(verified_reqs)

    return BriefAnalysisResponse(
        engine=engine,  # type: ignore[arg-type]
        engine_notice=engine_notice,
        schema_validated=True,
        project_title=resolved_title,
        metrics=metrics,
        requirements=verified_reqs,
        vague_terms=vague_terms,
        pii_warnings=pii_warnings,
        brief=brief,
        checklist=checklist,
        questions=questions,
        verification_audit=audit,
        change_log=changelog,
    )
