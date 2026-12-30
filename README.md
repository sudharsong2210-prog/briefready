# BriefReady — Verified AI Development Brief Builder

**Live Web App:** https://sudharsong2210-prog.github.io/briefready/

BriefReady transforms unclear or incomplete client project requests into verified, structured, and editable development briefs with zero login, zero database storage, and built-in human verification.

## Stack (matching abstract)
- **Frontend**: HTML, CSS, Vanilla JavaScript (`frontend/`)
- **Backend**: Python + FastAPI (`backend/main.py`)
- **Validation**: Pydantic v2 (`backend/models.py`)
- **AI Engine**: Gemini REST API (optional via `GEMINI_API_KEY`) with built-in deterministic Analyzer fallback for offline demos

## Key Features
1. **Requirement Extraction & Classification**: `Confirmed`, `Unclear`, `Missing`, and `Conflict` across Deliverables, Features, Constraints, Timeline, and Responsibilities.
2. **Evidence Verification Guardrail**: Verifies supporting quotes verbatim against normalized source text and automatically downgrades unsupported `Confirmed` claims to `Unclear`.
3. **Vague Term Detection**: Highlights subjective wording (`"modern"`, `"simple"`, `"ASAP"`, `"fast"`, `"scalable"`, etc.) with concrete clarification tips.
4. **Privacy & PII Scanner**: Warns against sharing emails, phone numbers, credentials, card numbers, or IDs, with one-click redaction.
5. **Iterative Follow-Up Loop**: Paste client replies to update the brief, surface change logs, detect contradictions, and regenerate follow-up questions strictly for unresolved or conflicting items.
6. **Human Verification Gate & Export**: Unlocks Copy Markdown, `.md` download, and `.json` export only after explicit review checks are ticked.

## Run Locally
```bash
cd briefready
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 8000
```
Open `http://127.0.0.1:8000` in your browser.

### Optional: Enable Live Gemini AI
```bash
export GEMINI_API_KEY="your-api-key-here"
uvicorn backend.main:app --reload --port 8000
```
The API key is read only on the backend and never exposed to the browser.
