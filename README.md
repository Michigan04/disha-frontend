# Disha: Student Risk Identification and Intervention Platform

Frontend for the **Student Risk Identification and Intervention Platform** (IITM BS, Software Engineering, Team 026): a **sign-in page**, the **student portal**, and a **staff portal** for support staff, course instructors and administrators.

Built with **Vue 3, Vite, Vue Router and Pinia** on the frontend and **FastAPI, SQLAlchemy, Alembic and PostgreSQL** in `backend/`. The backend checks passwords, enforces every role's permissions, stores all records (assignments, interventions, rules, imports, study plans, audit log) and answers the chatbot. Swagger UI for the API is at `http://localhost:8000/api/docs` locally and `https://<your-app>.vercel.app/api/docs` when deployed (ReDoc at `/api/redoc`).

## Run it

You need **Node.js 20 or later**, **Python 3.12 or later** and **PostgreSQL**.

**Backend** (first time):

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env             # then set DATABASE_URL and JWT_SECRET
createdb disha                   # or create the database in pgAdmin
uvicorn app.main:app --reload    # http://localhost:8000, Swagger UI at /api/docs
```

On start-up the backend applies the Alembic migrations and, if the database is empty, seeds the demo accounts and the 60-student cohort (`AUTO_MIGRATE`, `AUTO_SEED`, `SEED_DEMO_DATA` in `backend/.env`).

**Frontend**, in a second terminal from the project folder:

```bash
npm install
npm run dev        # http://localhost:5173; /api is forwarded to http://localhost:8000
```

To build for production:

```bash
npm run build      # output goes to dist/
npm run preview    # serves dist/ on http://localhost:4173
```

The app uses hash routes (`/#/oppe`). If the frontend and API are on different hosts, set `VITE_API_URL` (for example `https://api.example.com/api`) and add the frontend's address to `CORS_ORIGINS` in the backend.

## Deploy on Vercel (with Neon)

One Vercel project serves both parts: the built frontend from `dist/`, and the FastAPI backend as a Python function (`api/index.py`) for every `/api/...` request. Python packages come from `requirements.txt` at the project root.

1. **Create the database.** In [Neon](https://neon.tech) create a project and copy the **pooled** connection string (Dashboard → Connect, "Connection pooling" on; the host contains `-pooler`).
2. **Set up the tables and demo data once**, from your machine:

   ```bash
   cd backend
   # PowerShell:  $env:DATABASE_URL="postgresql://...-pooler...neon.tech/neondb?sslmode=require"
   DATABASE_URL="postgresql://...-pooler...neon.tech/neondb?sslmode=require" python -m app.bootstrap
   ```

   It applies the migrations and seeds the demo accounts and cohort. Running it again is safe. Do the same after adding a new migration.
3. **Import the repository in Vercel** (Add New… → Project). Leave the detected settings; `vercel.json` sets the Vite build, the `dist` folder and the Python function.
4. **Give the project the database URL**: either connect Neon under the project's **Storage** tab (Vercel then adds `POSTGRES_URL`, which the backend uses), or add `DATABASE_URL` (the pooled URL) under Settings → Environment Variables. Recommended: a `JWT_SECRET`. On Vercel the backend already keeps one pooled connection per warm instance and defaults `AUTO_MIGRATE=false` and `AUTO_SEED=false`; `.env.vercel` lists the rest. Optionally `VITE_GOOGLE_CLIENT_ID`.
5. **Deploy.** Every push to `main` redeploys. Check `https://<your-project>.vercel.app/api/health`: it answers `{"status":"ok", ...}` when the function can reach Neon, and names the problem otherwise (for example `"host": "localhost"` means no database URL is set).

If you use Google Calendar, add the Vercel URL to the OAuth client's **Authorised JavaScript origins**.

## Sign in

The app opens on the sign-in page. Pick a role, click a demo account to fill in the form, and press **Sign in**. Every demo account uses the password **`disha123`** (`DEMO_PASSWORD`). The sign-in page lists the accounts from `GET /api/auth/demo-accounts`; set `SHOW_DEMO_ACCOUNTS=false` to hide them. **Sign out** is at the bottom of the side menu (top right on a phone).

| Role | Email | Lands on | What you will see |
|---|---|---|---|
| Student | `ananya@disha.demo` | Student home | Low risk: study plan for Statistics II |
| Student | `rahul@disha.demo` | Student home | High risk: instructor support |
| Student | `karthik@disha.demo` | Student home | On track, Diploma |
| Support staff | `neha@disha.demo` | Staff overview | Her own caseload, follow-ups, interventions |
| Course instructor | `kavya@disha.demo` | My course | Students referred to Programming in Python, course totals |
| Administrator | `admin@disha.demo` | Staff overview | Everything: at-risk list, assigning, interventions, reports, data upload, rules, users, audit log |

Each role can open only its own pages. A student who types a staff address, or support staff who open the rules page, are sent back to their own home page, and the API refuses the request (403) whatever the browser does.

### The three demo students

| Student | Level | Situation | What you will see |
|---|---|---|---|
| Ananya Rao | Foundation, term 4 | Failed Statistics II once | **Low risk**: 12-week study plan for Statistics II, built from past students |
| Rahul Verma | Foundation, term 4 | Failed Programming in Python twice | **High risk**: instructor support with a weekly check-in; predicted score below the pass mark |
| Karthik Iyer | Diploma, term 3 | No failures | **On track**: course guides and predicted grades only |

## Features

| # | Feature | Where |
|---|---|---|
| 1 | CGPA and terms tracking: CGPA, term-by-term GPA chart, terms used out of the limit, milestones | **CGPA and terms** page; CGPA card and the route on **Home** |
| 2 | Chatbot that knows the student's data and the program rules | **Ask Disha** page; suggested questions on **Home** |
| 3 | Progress tracking for every student, with guidance after a failed course | **Courses** and each course page |
| 4 | Two risk levels: **High** (same course failed twice, instructor support) and **Low** (one course failed once, guidance from past students) | Status band on **Home**; course page |
| 5 | OPPE eligibility, with each condition and the student's own values | **OPPE eligibility** card on **Home**; **OPPE eligibility** page |
| 6 | Google Calendar integration: upcoming meetings on the dashboard | **Upcoming meetings** on **Home**; **Meetings** page |
| 7 | Chatbot replies in a fixed JSON format, checked before display | **View JSON** under every answer |
| 8 | **Today panel**: today's meetings at the top right of Home, with a live countdown and Join button | **Home**, top right |
| 9 | **Course guide** for every course this term: pass rate, hours a week that paid off, week-by-week workload, common slip-ups, what passing students did, resources | Course page, **Course guide** tab; "How others passed it" on **Home** |
| 10 | **Study plan** for a course failed once: 12 weeks of tick-off tasks, exam checkpoints, progress ring | Course page, **Study plan** tab; "Your study plan" on **Home** |
| 11 | **Predicted score**: expected final score and grade from graded assignments and quizzes so far, what is pulling it up or down, and a "what if" slider | Course page, **Overview** tab; predicted grade beside each course on **Home**; ask Disha "Will I pass my courses this term?" |
| 12 | **Sign-in with roles**: student, support staff, course instructor, administrator; each role sees only its own pages | `/#/login` |
| 13 | **Proactive support**: request a staff check-in; high risk and repeated first-person academic-stress signals can generate in-app staff alerts | **Ask Disha** |
| 14 | **Chat recovery and follow-up**: retries one invalid model reply, then uses a checked fallback; registration questions can be clarified and resumed; low-confidence replies can be reviewed by assigned staff | **Ask Disha**, **Staff → Notifications** |
| 15 | **Chat scope guardrails**: refuses quiz, exam, homework, assignment solutions and unrelated arithmetic, while allowing Disha-related grade/CGPA calculations | **Ask Disha** |

### Staff portal

Staff see a demo cohort of **60 students**: the three demo students plus 57 generated ones. Every number comes from the same rules the student pages use (CGPA, milestones, risk, OPPE, prediction), so Rahul looks the same to staff as he does to himself.

| Feature | User story | Who | Where |
|---|---|---|---|
| Overview: KPI tiles with weekly trends, risk mix chart (with a split by level), where cases stand, caseload against capacity, students newly moved to High risk, at-risk students by week, courses with the most risk flags, follow-ups due, caseload by staff member, data and system health, today's meetings | US-04, US-07, US-13 | Admin, support | **Overview** |
| At-risk list sorted by urgency, with filters for risk, level, term and owner, the main reason, the model's predicted score, owner and case status | US-04 | Admin, support | **At-risk students** |
| Assign one or many students to a staff member, with a reason; capacity shown | US-07 | Admin | **At-risk students** (tick rows) and each profile (**Reassign**) |
| Student profile: risk reasons with the rule behind each, suggested actions labelled academic support, planning advice or administrative follow-up ("Mark shared"), route through the degree, this term's courses with predictions, course attempts, owner history | US-05 | Admin, support | Click any student |
| Log an intervention: call, email, meeting or referral, linked reason, notes, outcome and follow-up date, with checks before saving | US-06 | Admin, support | Student profile |
| Interventions board: follow-ups due and overdue (oldest first), every case by outcome, change an outcome from the card | US-06 | Admin, support | **Interventions** |
| Notifications: review and mark as read support requests and automatic high-risk/repeated-stress alerts; open a student's profile or an escalated chat trace | — | Admin, support, assigned staff | **Notifications** |
| Chat review: read the retained context for a low-confidence escalation and mark it reviewed | — | Admin, assigned staff | **Chat review** from a linked notification |
| Course view for instructors: only students referred to their course, record support offered, course totals by component | US-12 | Instructor | **My course** |
| Reports: time to first contact and to resolution, risk by term, outcomes by intervention type, top risk reasons, progress by level and admission cohort; totals only | US-11, US-13 | Admin | **Reports** |
| CSV upload with a template, row-by-row checks (row number and reason for each rejected row), confirm, then risk recalculation; import history and data freshness | US-09 | Admin | **Data and system** |
| System status and AI: imports, recalculations, alert batches, model version and accuracy, switch the language model off, flag sample messages | US-15 | Admin | **Data and system** |
| Risk and milestone rules: edit thresholds and milestones, check the effect (who would change level) before applying, version history with reasons | US-08 | Admin | **Rules and access** |
| Users and access: what each role can do, change a staff member's role, deactivate an account | US-14 | Admin | **Rules and access**, second tab |
| Audit log: every assignment, intervention, outcome, rule change, import, recalculation and setting, searchable by text, action, person and date; read only | US-10 | Admin | **Audit log** |

Try this as the administrator: assign Vikram Singh and Yash Jain (filter **Owner: No owner**), open Vikram and log a call, change the High-risk rule to 3 failed attempts and check the effect, import the sample file on **Data and system**, then see all of it in the **Audit log**.

### Pages

| Route | Page |
|---|---|
| `/#/` | Home: route through the degree, risk status, meetings, CGPA, OPPE eligibility, this term's courses |
| `/#/progress` | CGPA and terms |
| `/#/courses` | All courses, with filters |
| `/#/courses/:id` | One course, in tabs: **Overview** (instructor check-in, this term so far, predicted score, OPPE), **Course guide**, **Study plan** (failed once), **Attempts**. Open a tab directly with `?tab=guide` or `?tab=plan` |
| `/#/oppe` | OPPE eligibility in detail |
| `/#/meetings` | Google Calendar connection and upcoming meetings |
| `/#/ask` | Ask Disha chatbot |
| `/#/login` | Sign in |
| `/#/staff` | Staff overview (admin, support) |
| `/#/staff/students` | At-risk students; `?risk=high`, `?owner=none` and similar open it filtered |
| `/#/staff/students/:id` | Student profile for staff |
| `/#/staff/interventions` | Follow-ups and the interventions board |
| `/#/staff/notifications` | In-app support and risk notifications |
| `/#/staff/chat-escalations/:id` | Assigned-staff review of an escalated chat context |
| `/#/staff/course` | Course instructor's view |
| `/#/staff/reports` | Reports (admin) |
| `/#/staff/data` | Data upload and system status (admin) |
| `/#/staff/rules` | Rules, users and access (admin) |
| `/#/staff/audit` | Audit log (admin) |

### Risk rules

The rules live in `src/utils/progress.js` (`risk()`) and `src/data/rules.js`. They only consider courses the student has **not yet cleared**:

- **High risk**: the same course failed twice. The course page shows the instructor working with the student and the next check-in.
- **Low risk**: a course failed once. The course page shows how past students who failed it once went on to pass it, and a week-by-week plan.
- **On track**: no uncleared failed course.

## Connecting the real services

Copy `.env.example` to `.env` to set the frontend values, and `backend/.env.example` to `backend/.env` for the backend. Restart the servers afterwards.

```bash
# .env (frontend)
VITE_API_URL=                    # leave empty when the API is served at /api
VITE_GOOGLE_CLIENT_ID=1234567890-abc.apps.googleusercontent.com

# backend/.env
OLLAMA_URL=http://localhost:11434
OLLAMA_MODEL=llama3.1:8b
OPENROUTER_API_KEY=              # optional; fallback if Ollama is unavailable
OPENROUTER_MODEL=mistralai/mistral-small-3.2-24b-instruct
```

### Chatbot (feature 2 and 7)

The Ask Disha page checks `GET /api/chat/status` for live model availability and sends questions to `POST /api/chat`. For ordinary questions, the backend uses the configured Ollama/OpenRouter model and MCP/LangGraph pipeline when enabled. If no model is configured or chat is switched off, the backend returns 503 and the frontend uses its built-in responder. Out-of-scope requests are checked by a deterministic backend guardrail before any MCP or model call, even when model chat is unavailable.

```json
{
  "system": "You are Disha, an assistant for students of the IITM BS degree...",
  "messages": [{ "role": "user", "content": "Am I eligible for my next OPPE?" }],
  "context": { "student": { "...": "..." }, "program_rules": { "...": "..." } },
  "response_schema": { "type": "object", "required": ["answer", "intent", "..."] }
}
```

The backend returns `{ "response": ... }` holding one JSON object in this shape:

```json
{
  "answer": "You are not eligible for OPPE 1 yet.",
  "intent": "oppe",
  "key_points": ["Assignment average 31, needs 40"],
  "actions": [{ "label": "Open OPPE eligibility", "route": "/oppe" }],
  "follow_up_questions": ["When is my next OPPE?"],
  "sources": [{ "title": "OPPE eligibility rules for your courses" }],
  "confidence": "high",
  "escalate_to_human": false
}
```

`RESPONSE_SCHEMA` in `src/services/chat.js` is the full JSON Schema. `validateResponse()` rejects replies that do not match it, and only allows in-app routes in action buttons.

If `OLLAMA_MODEL` is set, Disha tries Ollama first and uses OpenRouter if Ollama is unavailable. If `OLLAMA_MODEL` is empty and `OPENROUTER_API_KEY` is set, it uses OpenRouter directly. When neither provider is configured, or the administrator switches the language model off on **Data and system**, the backend returns 503 and a built-in responder handles supported questions (CGPA, a target CGPA, OPPE eligibility, failed courses, terms and milestones, meetings, registration, weekly focus) from the student's data. Quiz/exam/homework/assignment solution requests and standalone arithmetic are refused by a rules-based guardrail; legitimate Disha academic calculations such as CGPA projections remain supported.

The live chat endpoint runs a LangGraph workflow: classify the question, retrieve authenticated context from Disha's MCP server, calculate credit-weighted CGPA target scenarios where relevant, generate a structured answer with the selected model provider, then validate the response and remove any action routes outside the student app. Invalid model output is retried once; after a second generation or schema-validation failure, the backend returns a schema-checked deterministic fallback and marks it for staff review. CGPA target and hypothetical-grade claims are replaced with deterministic calculations based on exact earned grade points and credits, so the model cannot invent or contradict those numbers. The frontend-provided context and system prompt are not trusted as academic data. Ask Disha shows the detected intent, MCP tools actually called, model and endpoint, retry/fallback status, and validation status. MCP tools are read-only and do not update academic records. The MCP service must be running and reachable for live model-backed answers. If MCP fails during a meeting question, the frontend may use its built-in calendar rule and clearly labels that fallback; other MCP failures are shown as errors.

Ask Disha conversations can be resumed on the same signed-in account for up to 30 days. The browser stores only the conversation ID; the backend stores recent turns so the model can handle short follow-ups and so assigned staff can inspect context after a low-confidence escalation. Students are told when an escalated transcript may be visible to assigned staff or administrators. Staff review is available from the linked **Staff → Notifications** item and can be marked reviewed. Other automatic high-risk and repeated-stress alert messages still omit chat text. An initial registration question may ask for the term and courses; follow-up answers resume that thread, but Disha does not claim registration eligibility or submit a registration because no registration-validation tool is connected to chat.

The **Ask support to contact me** button is always available on Ask Disha. It creates an audited in-app notification for the student's assigned staff member, or active administrators if no active staff member is assigned. Repeat requests are deduplicated per student per day. The notification identifies the student and asks staff to review their record; it does not include chat text. Staff read these in **Staff → Notifications**. Email/SMS delivery and response-time guarantees are not configured.

During chat, Disha checks for a limited set of first-person academic-stress phrases. It stores only the signal category and timestamp—not the message—and sends an in-app check-in alert from the third detected signal in a rolling seven-day window. Older signal records are pruned on the student's next detected signal after 30 days. This phrase-based cue is not a mental-health assessment and may miss indirect expressions. Current high-risk status also generates a daily-deduplicated in-app staff alert when risk is recalculated or checked during chat. Risk checks are event-triggered, not continuous background monitoring. High-risk and repeated-stress notifications do not automatically create intervention records, and automated email delivery is not configured.

OpenRouter is a third-party provider: when used, Disha sends it the user's question and the MCP-retrieved academic context so it can produce an answer. Keep `OPENROUTER_API_KEY` only in the ignored `backend/.env` (or your deployment's secret settings), never commit it. The key shared in chat should be rotated in OpenRouter after configuring the replacement.

For the full request flow, tool access rules, local setup, deployment notes, and current limitations, see [Chat and MCP implementation](./docs/CHAT_MCP_LANGGRAPH.md).

### MCP tools (read-only; used by live chat)

The LangGraph chat calls the authenticated MCP tools as part of live answer generation. Student questions use the caller's own academic summary and current program rules; meeting questions additionally retrieve upcoming meetings. Support staff and administrators can ask about a student by UUID to retrieve that student's risk or intervention details. MCP independently verifies the same Disha bearer token and enforces each tool's role restrictions.

| Tool | Access |
|---|---|
| `get_my_academic_summary` | Student's own CGPA, courses, predictions, milestones, risk and OPPE status |
| `get_my_upcoming_meetings` | Meetings belonging to the signed-in user |
| `get_program_rules` | Current program rules |
| `get_student_risk` | Student risk summary; support staff and administrators |
| `get_student_interventions` | Recent interventions; support staff and administrators |

Install the backend dependencies, then start the MCP service in a separate terminal from `backend/`:

```bash
python -m app.mcp_server
```

By default the Streamable HTTP endpoint is `http://127.0.0.1:8001/mcp`, accessible only from the local machine. Keep this process running while using Ollama-backed chat. The API connects to the endpoint configured by `MCP_URL` (defaults to the local endpoint); when `MCP_HOST` or `MCP_PORT` is changed, update `MCP_URL` to match. MCP clients must send a still-valid Disha JWT as a bearer token. For a remote deployment, run the MCP process as a separate service from the Vercel API function, set the same strong `JWT_SECRET` and database URL, set the API's `MCP_URL` to the service's HTTPS endpoint, and put the MCP service behind HTTPS and appropriate network controls. Do not expose the MCP process publicly over plain HTTP. The server rechecks that accounts are active and applies the same role boundaries as the API; it exposes no database query interface or write tools. Meetings come from Disha's stored meeting records; this does not independently connect to Google Calendar. Changes such as assignments and interventions remain in the authenticated staff UI/API and its audit trail.

After adding a migration, apply it from `backend/` with `alembic upgrade head` (or rerun `python -m app.bootstrap` for the deployment setup above). The latest migration adds resumable chat conversations, a 30-day expiry, review status, and notification links; apply it before using chat persistence or escalation review.

### Google Calendar (feature 6)

1. In Google Cloud Console, create a project and enable the **Google Calendar API**.
2. Create an **OAuth client ID** of type **Web application**. Add `http://localhost:5173` (and your deployed URL) under **Authorised JavaScript origins**.
3. Set up the OAuth consent screen, and add your team's Google accounts as test users.
4. Put the client ID in `VITE_GOOGLE_CLIENT_ID`.

The app signs in with Google Identity Services and asks for the read-only scope `calendar.readonly`. It then reads the next 30 days of events from the student's primary calendar, including the Meet link. It never writes to the calendar. Without a client ID, **Connect Google Calendar** simulates a connection with the sample meetings.

## Speed and storage

Every page reads its data from the API after sign-in (`src/services/loader.js`): first `GET /api/auth/me` (the session is checked against the database), then reference data and the student record or staff dashboard. It refreshes every 30 seconds and when the tab comes back into view.

- **No response cache.** Every GET is built from the database. The earlier ETag / `data_version` cache was removed: on Vercel it added a version lookup to every read and an UPSERT on one hot row to every write, while each serverless instance's response store rarely hit. A background refresh whose body matches the last one does not re-render the page (compared in memory; nothing is kept in local storage). Responses over 1 KB are gzipped.
- **Few queries per request.** Settings are read once per request, and one-to-one relations (staff profiles, intervention details) are joined, not loaded row by row. The staff dashboard went from 77 queries to 32.
- **Indexes.** HASH indexes for columns only compared with `=` (UUID foreign keys, `lower(email)` for sign-in, audit action and entity, notification dedupe key): a 4-byte hash per row instead of the full key. Composite B-trees where a query filters and sorts (`meetings (user_id, end_at)`, `risk_assessments (student_id, assessment_date)`, `notifications (user_id, created_at)`, and for the dashboard reads `interventions (student_id, created_at)` and `(status, created_at)`, `assessment_scores (student_id, academic_term_id)`, `oppe_exams (academic_term_id, exam_date)`, `student_assignments (student_id, assigned_at)`, `students (created_at, student_identifier)`, `data_imports (status, created_at)`). On Vercel, apply them once with `alembic upgrade head` against Neon. Indexes that only repeated a unique constraint, or covered columns with a handful of values, were dropped (86 → 73).
- **Compact storage for a 1 GB database.** A risk recalculation stores a new assessment only when a student's level, score or reasons change; weekly totals go to `risk_snapshots`. Applied uploads keep only their summary, unconfirmed checks are removed after a day, and JSON and long text use lz4 compression. Measured on the demo data: about 8.4 KB per student including indexes, so roughly 85,000 students fit in 1 GB with headroom.

## Project structure

```
src/
  App.vue               shows the current layout
  main.js               app setup, fonts
  router/index.js       routes, and which roles may open each one
  layouts/
    StudentLayout.vue   student side menu (desktop), top bar and tab bar (phone)
    StaffLayout.vue     staff side menu, filtered by role
  stores/
    auth.js             demo sign-in and the signed-in user
    student.js          the signed-in student and everything worked out from it
    staff.js            staff data and actions: assign, log, outcomes, rules, imports, audit
  data/
    students.js         three sample students (grades, OPPEs, meetings, instructor support)
    courses.js          course catalogue
    rules.js            milestones, grade points, risk levels
    insights.js         what helped past students who failed once (sample figures)
    guides.js           course guides: how last term's students passed each course
    plans.js            12-week study plans for courses failed once
    schemes.js          grading weights per course and grade bands
    accounts.js         demo accounts and roles
    staff.js            staff members, permissions, staff meetings
    cohort.js           the 60-student demo cohort and its intervention history
    actions.js          suggested actions, intervention types and outcomes
  utils/
    progress.js         CGPA, course status, milestones, risk, OPPE eligibility
    predict.js          predicted final score, likely range and what moves it
    staff.js            risk with the admin's thresholds, reasons, staff summary per student
    csv.js              CSV parsing and row checks for uploads
    dates.js            date formatting and term arithmetic
  services/
    chat.js             chatbot: JSON schema, context, validation, built-in responder
    calendar.js         Google Calendar connection and events
  components/           RouteTrack, RiskPanel, TodayCard, PredictionCard, CourseGuide, StudyPlan, ...
    staff/              Kpi, KpiChart, Donut, Gauge, RiskChip, StackBar, TrendChart, Timeline, InterventionForm, Person
  views/                one file per student page, LoginView.vue
    staff/              one file per staff page
  styles/main.css       colours, type and shared styles
```

## Notes

- All names, grades, statistics and meetings are sample data.
- **How the prediction works (sample model):** known assessment scores count as recorded, and a missed OPPE counts as 0. For each remaining part, the estimate is `assignment average + adjustment - 4` when Quiz 1 is not yet available; otherwise it is `0.55 × assignment average + 0.45 × Quiz 1 + adjustment`. The estimate is clamped to 0–100, then combined with known parts using the course's assessment weights. This is a simple heuristic, not a model trained on last term's students. The final score is rounded to one decimal and compared directly with configured grade thresholds (so 59.5 is D and 60 is C; it is not rounded up to a whole-number band first). Weights and grade bands are loaded from backend reference data, seeded from `backend/seed/demo_data.json`; `src/data/schemes.js` is a reactive container populated by the API.
- Study plan ticks are saved per student on the server (`/api/me/study-plan/:courseId`).
- **Sign-in:** the backend checks the email and password and issues a JWT (`JWT_SECRET`, `JWT_EXPIRE_MINUTES`); every endpoint checks the role again. Passwords are stored as plain text while `HASH_PASSWORDS=false`; set it to `true` before real use (existing passwords are upgraded to PBKDF2 at the next sign-in).
- Staff changes (assignments, interventions, outcomes, rules, imports, settings) are saved by the backend and written to the audit log.
- The interface is responsive from 360 px phones to wide screens, works with the keyboard, has visible focus outlines, and turns off motion for people who prefer reduced motion.
- The milestone and risk rules are stored in the database as versioned settings; the administrator edits them on **Rules and access**.

## Team 026

- Somya Tambi
- Vaibhavi Tiwari
- Venkatesha Anish Krishna
- Anunay Sinha
- Abir Saha
