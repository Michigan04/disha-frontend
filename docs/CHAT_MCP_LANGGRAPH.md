# Disha chat and MCP: implementation and request flow

This document describes the LangGraph and MCP integration added to Disha, how requests move through it, how to run it locally, and the current boundaries.

## What changed

- The live `POST /api/chat` path now runs through a LangGraph workflow instead of calling Ollama directly in the route.
- The workflow classifies the question, retrieves trusted data through MCP using the signed-in user's Disha JWT, asks the configured model provider for a structured response, validates the response, and removes unsafe action routes.
- The model is retried once after generation or response-schema failure. If its second response is still unusable, LangGraph returns a schema-validated deterministic fallback and requests staff review.
- Student conversations are persisted for up to 30 days to support follow-up clarification and, when needed, staff review. Students can resume a conversation after reload; staff can access only escalated conversations for students they are assigned to (or administrators).
- Students can list and reopen their own saved conversations from the Ask Disha chat history, three per page with the newest first; expired conversations are omitted.
- Client-provided `system`, `context`, and `response_schema` values are not used as authoritative instructions or academic data.
- The backend exposes a separate Streamable HTTP MCP server with five authenticated, read-only tools.
- LangGraph chat calls MCP tools directly: student requests retrieve the student's own academic summary and program rules; meeting questions additionally retrieve upcoming meetings. Support staff and administrators can request risk or intervention details by student UUID.
- MCP tools use Disha's academic services and records so risk, course status, predictions, milestones, and OPPE results use the same calculations as the API. MCP tools are read-only: these changes do not write or update academic records.
- Focused tests cover graph behavior, context provenance, MCP calls, invalid tokens, and student/staff access boundaries.

## Chat request flow

```text
Ask Disha page
    │
    ├─ GET /api/chat/status
    │     └─ checks whether Ollama or OpenRouter is configured and the administrator's llm_enabled setting
    │
    └─ POST /api/chat
          ├─ validates the signed-in user and message input
          ├─ ignores client-supplied system prompt/context/schema
          ├─ records privacy-minimal student support signals
          ├─ creates or resumes an owner-bound chat conversation
          └─ LangGraph
               1. classify: detect an intent from the latest question
               2. guardrail: refuse quiz/exam/homework solutions and unrelated arithmetic without calling MCP or a model
               3. retrieve: discover and call role-appropriate MCP tools using the Disha JWT
               4. calculate: derive credit-weighted CGPA outcomes from the student's exact academic record
               5. generate: ask the configured model for JSON matching the response schema
               6. validate: check fields, allowed routes, and replace CGPA/support claims with record-based results
               7. retry once if generation or validation failed
               8. after a second failure, return a checked deterministic fallback and flag for staff review
          ├─ saves the user/assistant turn and escalation metadata
          └─ returns conversation ID and execution details
```

### Context and calculations

For a student, LangGraph calls `get_my_academic_summary`; the MCP server finds the student record linked to the authenticated user and returns:

- CGPA, completed courses, course states, and current predictions
- Risk level, risk reasons, and failed attempts
- Any active instructor support plan and which courses have study plans/guides
- Milestones and current program rules
- OPPE status and criteria
- Meetings stored in Disha

Predicted course scores are weighted sums of completed assessment results and estimates for assessments not yet taken, using that course's grading scheme. For example, the seeded Statistics for Data Science II scheme weights assignments 10%, Quiz 1 20%, Quiz 2 20%, and the end-term exam 50%, with a -2 adjustment; Programming in Python uses weights of 10%, 15%, 20%, 15%, and 40% for assignments, Quiz 1, two OPPES, and the end-term exam. The grade is assigned from the predicted score to one decimal place against the configured minimum bands (for example, 50 = D and 60 = C); it is not rounded to a whole number first.

The workflow also calls `get_program_rules`. For meeting questions it calls `get_my_upcoming_meetings` and uses that response for meeting context. The relevant calculations are performed by Disha's academic services before the context reaches Ollama. The model describes those results; it is not the source of the official CGPA, risk, or eligibility calculation.

For CGPA target and hypothetical-grade questions, the authenticated academic summary includes the exact weighted grade points/credits already earned and the credits and predicted grades of each unpassed course in the current level. LangGraph calculates uniform-grade outcomes, the projection if current course predictions hold, and the minimum credit-weighted course-specific grade combinations that reach a target. It uses recent user questions to carry a numeric CGPA goal into short follow-ups (for example, “Should it be A or S?”). The validation step replaces generated CGPA claims with these deterministic calculations and clearly labels predictions as estimates rather than confirmed results. Current-term course status is also taken from the academic record, so an in-progress course is not described as already passed. Calculations use exact earned points, not the displayed two-decimal CGPA as an input.

Questions about support services are classified as `support` before CGPA keywords are considered. The final response is based on the student's current risk level and Disha's configured support rules: guidance from past students and course study plans for one uncleared failure, instructor support for repeated failures, or available course guides when no failure-triggered support applies. If a target CGPA is in recent user history, the response also includes the calculated grade needed. The assistant does not book sessions or promise services not present in the student's record.

For support/admin requests, a student UUID in the question enables `get_student_risk`; if the request mentions an intervention, contact, case history, or follow-up, it additionally calls `get_student_interventions`. The MCP server independently enforces the staff role. Other non-student roles receive program rules only.

The frontend's `SYSTEM_PROMPT`, context, and schema are still used by its local responder and UI, but the live backend independently constructs its prompt and response schema. User messages are trimmed and capped at 4,000 characters; at most the last 24 submitted messages are considered, and only user-role messages are forwarded as history. This allows short follow-up questions to retain recent goals such as a target CGPA.

### Structured answer and error behavior

The live backend requires an answer with:

- `answer`, `intent`, `key_points`, `actions`
- `follow_up_questions`, `sources`
- `confidence`, `escalate_to_human`

The backend validates these fields and discards action links that are not approved Disha routes. If the first model response cannot be generated or validated, it is retried once. A second failure produces a deterministic, schema-validated low-confidence fallback; the response is marked for human review, and a linked in-app notification is sent to the assigned staff member or active administrators. The frontend performs its own response validation before rendering.
Each successful live reply also includes execution details. Under the answer, Ask Disha shows the detected intent, MCP tools actually called, exact model and endpoint, and that LangGraph validated the response. **View JSON** includes the same metadata. Built-in frontend replies do not show this live-execution trace; a meeting fallback instead shows an explicit fallback notice.

Out-of-scope requests are handled by a deterministic Disha guardrail before MCP or model calls. The guardrail declines direct quiz, exam, homework, assignment, and standalone arithmetic solutions while allowing Disha-related grade/CGPA calculations and study guidance. The trace identifies these replies as handled by Disha's rules, not an LLM.

### Student support requests and automatic alerts

- The **Ask support to contact me** action is now always visible. It calls `POST /api/chat/support-request`, creates an audited in-app notification for the student's assigned staff member (or active administrators when unassigned), and deduplicates repeat requests for that student on the same day. The UI confirms only after the API succeeds.
- High-risk notifications are created during risk recalculation for every currently high-risk student, including first assessments and existing cases; alerts are deduplicated per staff recipient per day. Data-import commits trigger recalculation. A chat request also checks the signed-in student's current risk and sends a daily-deduplicated alert if high risk is present. This is event-triggered, not continuous monitoring: there is no scheduled background risk job in this change.
- Chat checks first-person academic-stress phrases. It stores only the signal category and timestamp—not the chat text—and uses a 30-day retention window (older entries are pruned on the student's next detected signal). One detected signal receives a supportive answer; the third signal in a rolling seven-day window generates an in-app check-in notification to assigned staff or administrators. The response tells the student when this occurs.
- Staff can review and mark these notifications as read from **Staff → Notifications**. These are in-app notifications only; email delivery is not configured. Notifications do not automatically create an intervention record or guarantee a staff response time.
- Low-confidence replies and model-validation fallbacks retain the recent chat transcript for up to 30 days. A linked notification opens **Staff → Chat review**, where the assigned staff member or an administrator can read the stored context and mark the review complete. Student users can retrieve only their own thread; other staff receive a not-found response unless they are an administrator or the assigned staff member. Distress/high-risk alerts do not include chat text unless a separate low-confidence chat-review notification is created.
- The browser stores the conversation ID per signed-in student and reloads the thread from the authenticated API. The backend, not browser-supplied assistant messages, supplies history on resumed threads. For a new registration question Disha asks which term and courses; the next answer continues the thread. Chat has no registration-validation tool, so it never reports eligibility as verified or submits a registration.
- Stress detection is a narrow phrase-based support cue, not a mental-health assessment. It can miss indirect wording or misread context. Students can always request a staff check-in directly.

To see it in the UI, open `/ask` and ask **“What is my CGPA?”**; the trace should show `cgpa`, the program-rules and academic-summary tools, and the configured model. Then ask **“When is my next live session?”**; the trace should additionally show the upcoming-meetings tool. The browser Network panel's `POST /api/chat` response contains the same `execution` object.

### What it can answer

This is a conversational interface over the student's current Disha records and registered MCP tools, not an unrestricted web-search assistant. It can combine supplied facts and rules, and CGPA target/hypothetical-grade answers are calculated deterministically from the student's credit-weighted record. It does not have tools for arbitrary external information or changing records. Other generated answers may still be wrong and should be checked against Disha's official records.

Fallback and failure behavior:

- If `OLLAMA_MODEL` is set, Ollama is tried first and OpenRouter is used if Ollama is unavailable or returns unusable data. If Ollama is unset but `OPENROUTER_API_KEY` is configured, OpenRouter is used directly.
- If neither model provider is configured, or an administrator disables the model, `/api/chat` returns **503**. The frontend then uses its built-in responder and does not call MCP.
- For live model-backed chat, MCP is required. If MCP is unreachable, fails authentication, or lacks a required tool, `/api/chat` returns **502**. For meeting questions only, the frontend can then use its built-in calendar rule and visibly labels the answer as a fallback; other questions show the error. This fallback does not claim to have used LangGraph, MCP, or an LLM.
- If generation or schema validation fails twice, the API returns the validated deterministic fallback and flags the conversation for staff review. If MCP fails, the API returns **502**; for meeting questions only, the frontend can use its explicit local calendar fallback.
- When OpenRouter is used, Disha sends the user's question and MCP-retrieved academic context to that third-party provider. Keep its API key in ignored `backend/.env` or deployment secret settings; never commit it.
- The chat endpoint still records support signals before returning 503 for ordinary questions when model chat is disabled; the frontend then answers with its built-in responder. Out-of-scope guardrails also work without a configured model. If the backend/database is unreachable, the frontend can only show a local refusal or its built-in answer, and automatic staff signaling is unavailable.

The graph is compiled once and invoked for each request. LangGraph itself has no checkpointer; Disha's SQL-backed conversation store preserves up to 24 recent messages for 30 days. Expired conversations are pruned on the next chat request. Model-validation failures are retained and can be reviewed by authorized staff.

## MCP server

The MCP service is a separate process from the FastAPI/Vercel API. It speaks Streamable HTTP and exposes `/mcp`. Live model-backed Disha chat connects to this service; it is not merely available to external MCP clients.

| Tool | What it returns | Who can use it |
|---|---|---|
| `get_my_academic_summary` | Own CGPA, courses, predictions, milestones, risk, and OPPE | Students |
| `get_my_upcoming_meetings` | Meetings associated with the caller's Disha account | Any active signed-in role |
| `get_program_rules` | Current risk, OPPE, grade-point, and milestone rules | Any active signed-in role |
| `get_student_risk` | A student's course/risk summary | Support staff and administrators |
| `get_student_interventions` | Up to 20 recent interventions for a student | Support staff and administrators |

### Program rule sources

The MCP `get_program_rules` tool is registered in `backend/app/mcp_server.py` and calls `get_program_rules()` in `backend/app/services/chat_tools.py`. That helper reads current rules and reference data through `backend/app/services/records.py`. Initial grade points, grade bands, levels, and risk labels are seeded from `backend/seed/demo_data.json` by `backend/app/seed.py`; admin-editable settings are read from the database. The frontend `src/data/rules.js` contains reactive state populated by the API, not the authoritative rule values.

### Authentication and authorization

MCP clients must send a Disha JWT as a bearer token. The MCP token verifier:

1. Validates the token signature and expiry using Disha's configured `JWT_SECRET`.
2. Checks that the account still exists and is active.
3. Loads the user's current Disha role.

Each tool checks the user's role and derives the identity from the validated token. Student self-service tools do not accept a student ID supplied by the caller. Staff tools reject students and instructors. All currently exposed tools are marked read-only; there are no MCP tools for creating interventions, changing assignments, editing rules, or importing data.

MCP meetings are from Disha's stored meeting records. The MCP server does not independently query Google Calendar.

## Run locally

Install backend dependencies if needed:

```powershell
cd backend
pip install -r requirements.txt
```

Set `DATABASE_URL`, `JWT_SECRET`, and the model provider settings in `backend/.env`. Ollama settings are `OLLAMA_URL` and `OLLAMA_MODEL`; for fallback, set `OPENROUTER_API_KEY` and optionally `OPENROUTER_MODEL` (defaults to `mistralai/mistral-small-3.2-24b-instruct`). Then run the MCP service, API, and frontend in separate terminals:

Apply database migrations before starting the API:

```powershell
alembic upgrade head
```

The chat persistence migration creates `chat_conversations` and adds a nullable conversation reference to notifications. Apply it before using resumable conversations or staff review.

Terminal 1, from the `backend` folder:

```powershell
python -m app.mcp_server
```

Terminal 2, from the `backend` folder:

```powershell
uvicorn app.main:app --reload
```

Terminal 3, from the repository root:

```powershell
npm run dev
```

The MCP service is the extra process required for live model-backed chat; starting only the frontend and API is not enough. It is not needed when neither model provider is configured or the administrator disables the model, because then the existing frontend responder handles chat. The default MCP endpoint is `http://127.0.0.1:8001/mcp`. The API client uses `MCP_URL`, which defaults to that endpoint; set it to the reachable endpoint if the MCP host or port differs, or for a remote deployment. `MCP_HOST` and `MCP_PORT` configure the server bind address and port in `backend/.env`.

To configure an MCP client, register that endpoint and pass the same Disha bearer token used by the app's API. The token must remain valid; users can sign in again to obtain a fresh one.

## Deployment notes

- Vercel continues to serve the frontend and FastAPI API. The MCP server is not mounted into the Vercel function; deploy it as a separate long-running service.
- Configure that service with the same database URL and a strong, shared `JWT_SECRET`, then put it behind HTTPS and appropriate network access controls.
- Configure the API's `MCP_URL` to point to the deployed MCP endpoint over HTTPS.
- If using OpenRouter in deployment, set `OPENROUTER_API_KEY` as a server-side secret and optionally set `OPENROUTER_MODEL`.
- Do not set `MCP_HOST=0.0.0.0` on an internet-facing deployment without a secure HTTPS reverse proxy and access controls.
- Do not expose the database directly to an MCP client or model.

## Code and validation references

- Chat endpoint: [`backend/app/routers/chat.py`](../backend/app/routers/chat.py)
- LangGraph workflow: [`backend/app/services/chat_graph.py`](../backend/app/services/chat_graph.py)
- Shared academic and role checks: [`backend/app/services/chat_tools.py`](../backend/app/services/chat_tools.py)
- MCP server and JWT verifier: [`backend/app/mcp_server.py`](../backend/app/mcp_server.py)
- Backend configuration: [`backend/app/config.py`](../backend/app/config.py)
- MCP and graph tests: [`backend/tests/`](../backend/tests/)

The integration tests verify the async chat-to-MCP call, forwarded bearer token, role-scoped tool selection, missing-tool errors, remote HTTPS enforcement, and explicit MCP connection failures. Run `python -m pytest -q tests` from `backend/` to verify the backend tests.
