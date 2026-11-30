# AI-Powered Banking Agent System
LangGraph + Gemini + FastAPI + MySQL. Every money operation passes a **mandatory dual human approval**
(customer, then bank manager) before a single cent moves.

## Fastest start
1. Install Python 3.10+ and MySQL 8 (or MariaDB 10.6+). Create the DB user once: `mysql -u root -p < sql/create_user.sql`
2. Run **`./start.sh`** (Mac/Linux) or double-click **`start.bat`** (Windows). The first run creates `.env`; edit it
   (MySQL user/password, `JWT_SECRET`, `WEBHOOK_SECRET`), then run the script again.
3. Open **http://localhost:8000/** (web app + voice assistant) or **http://localhost:8000/docs** (Swagger).
   Staff logins come from `BOOTSTRAP_*` in `.env` (defaults: `admin` / `manager`, password `ChangeMe123`; change them).

## Manual start
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                      # edit MySQL creds, JWT_SECRET, GOOGLE_API_KEY
# MySQL 8.0.16+ (or MariaDB 10.5+): the app creates the database + tables + checkpoint tables on startup,
# so the MySQL user needs CREATE privileges (or create the empty DB yourself).
uvicorn app.main:app --reload
```
Swagger UI: http://localhost:8000/docs  (use **Authorize** with the token from `/auth/login`).
Bootstrap ADMIN / MANAGER users are created from the `BOOTSTRAP_*` variables in `.env`.

Tests (need a reachable MySQL; they create a throw-away database): `pytest -q`

## Architecture
```
HTTP request ─► FastAPI route (JWT auth, schema validation)
              ─► LangGraph workflow  (thread_id = transaction_id / closure_id)
                  input_validation ─► intent_classification ─► [conditional routing]
                    ├ account_creation ─────────────────────────────────────────┐
                    ├ account_info ─────────────────────────────────────────────┤
                    ├ account_deletion ──────────────► manager_approval ─┐      │
                    └ credit_processing / debit_processing               │      │
                          ─► customer_approval ─► manager_approval ──────┤      │
                              (interrupt)            (interrupt)          ▼      │
                                                       db_execution ─► transaction_verification
                                                                              ▼      ▼
                                                              success_response   failure_handling
```
* **Predefined routing only.** `graph/routing.py` holds the intent→node map and the role→intent permission
  matrix. Gemini is used *only* to turn free text into one label from a fixed whitelist (and only when no
  explicit intent is supplied). It never sees the database, never picks tools, never executes anything;
  an LLM outage degrades to `UNKNOWN` → clarification message.
* **Agents** (`app/agents/*`) are plain, deterministic Python classes with parameterised SQL. Nodes call agents.
* **Human-in-the-loop** uses `langgraph.types.interrupt()` / `Command(resume=...)`. State is persisted by
  `PyMySQLSaver` (`langgraph-checkpoint-mysql`) so paused approvals survive restarts (covered by a test).
  `CHECKPOINT_BACKEND=memory` exists for local dev only and is refused in production.

## Dual-approval guarantees (and how each is enforced)
| Requirement | Enforcement |
|---|---|
| No balance change before both approvals | Balance is updated only in `BaseTransactionAgent.execute()`, which requires status `MANAGER_APPROVED` **and** re-reads both `approvals` rows |
| Exactly-once execution | Row lock (`SELECT … FOR UPDATE`) + compare-and-set on `transaction_status`; a second attempt gets `409 ALREADY_EXECUTED` |
| Authenticated approvers | JWT → user row; role/active flag are read from the **DB**, never from the token or request |
| Approval bound to exact transaction | `details_hash = SHA-256(txn_id\|account\|type\|amount)`; both approvers must echo it, stored in `approvals`; execution recomputes it |
| Timestamps | `approvals.approved_at` (microsecond precision) + `audit_logs` |
| Rejection stops execution | Either rejection → `REJECTED`; the router sends it to `failure_handling`; `execute()` refuses non-`MANAGER_APPROVED` |
| No overdraft | Checked at initiation **and** again under lock at execution |
| No replay / double-click | `UNIQUE(transaction_id, approver_role)`, state checks, per-workflow MySQL `GET_LOCK` |
| Invalid approval can't wedge a workflow | Eligibility is validated *before* the paused graph is resumed |

Transaction states: `PENDING → CUSTOMER_APPROVED → MANAGER_APPROVED → COMPLETED`; `REJECTED` / `FAILED` are terminal.

## API walkthrough
```text
POST /auth/register                    {"username","password"}           -> CUSTOMER (staff need an ADMIN token)
POST /auth/login                       -> access_token
POST /accounts/create                  {"full_name","email","phone","account_type"}   (CUSTOMER)
POST /transactions/credit|debit        {"account_number","amount"}       -> 202, returns transaction_id + details_hash
POST /approvals/customer/{txn_id}      {"approve":true,"details_hash":"…"}            (account owner)
POST /approvals/manager/{txn_id}       {"approve":true,"details_hash":"…"}            (MANAGER)  -> executes
GET  /approvals/pending                customer: own awaiting-confirmation; manager: awaiting-manager + closures
GET  /transactions/{id}   GET /accounts/{no}   GET /accounts/{no}/balance   GET /accounts/{no}/transactions
DELETE /accounts/{no}?reason=…         -> 202 closure request (balance must be 0, nothing pending)
POST /approvals/closure/{closure_id}   {"approve":true}                       (MANAGER)  -> account set to CLOSED
GET  /health        GET /logs?source=audit|app   (ADMIN only)
POST /agent/classify {"message":"…"}   -> Gemini suggests an intent label (executes nothing)
```
All responses use `{"success", "message", "data", "error"}`; money is always a **string** (`"299.50"`).

## Decisions where I extended the spec (please review)
1. `users.customer_id` (nullable FK): needed to verify account ownership.
2. `transactions.details_hash`, `transactions.initiated_by`, `approvals.details_hash`: bind approvals to exact details.
3. `closure_requests` table + `POST /approvals/closure/{id}`: account closure needs a manager approval record
   (the spec's `approvals` table is keyed to transactions).
4. Account creation opens accounts with a **0.00** balance. An initial deposit would be an unapproved balance change,
   so it must go through `/transactions/credit`.
5. MANAGER/ADMIN can *read* account info (audited); only CUSTOMERs can initiate transactions, only the
   account owner can give customer approval, only MANAGERs can give manager approval (ADMIN is read/ops only).
6. Non-owners get `404` (not `403`) on other people's accounts/transactions so account numbers can't be enumerated.

## Before going to production
* Real `JWT_SECRET`, TLS termination, a least-privilege MySQL user (the app only needs DML + DDL for first start),
  rate-limiting / lockout on `/auth/login`, and secret management for `GOOGLE_API_KEY`.
* Gemini model name is `GEMINI_MODEL` (default `gemini-3.5-flash`, as requested). I could only verify that the name is
  passed through to `langchain-google-genai`; I had no API key, so live Gemini calls are untested here.
* Tested on MariaDB 10.11 here; MySQL 8 is the target but I could not run it in my sandbox.

## Frontend + voice assistant
Open **http://localhost:8000/** after starting uvicorn (served from `frontend/`, same origin, so no CORS setup).
* **Customer:** register, open an account, see balance and history, request a deposit/withdrawal,
  confirm or reject it (step 1 of 2). **Manager:** approve/reject confirmed requests and account closures (step 2 of 2).
* **Voice assistant (voice to voice):** browser Speech Recognition (mic) in, Speech Synthesis out.
  It answers balance, recent transactions, pending confirmations and account details (read-only).
  Any credit/debit/deposit/withdraw/transfer request gets: *"Sorry, credit and debit requests are not in my service
  area. Please contact the bank manager."* The bot is rule-based on purpose (no LLM): it cannot be talked into moving money.
* Browser notes: speech recognition works in Chrome, Edge and Safari on `localhost` or HTTPS; Firefox has no
  speech recognition, so use the text box (spoken replies still work). Accounts are read via `GET /accounts/mine`.

## Event automation agent (webhooks -> queue -> workflow)
```
sender --POST /webhooks/{source} (HMAC-signed)--> verify -> INSERT event_queue (UNIQUE source,event_id) -> 202
worker(s): claim (FOR UPDATE SKIP LOCKED) -> LangGraph automation workflow -> COMPLETED
                                          └ failure: transient -> retry with backoff+jitter  | permanent / exhausted -> dead_letter_events
```
* **Send an event** (secret = `WEBHOOK_SECRET`): `X-Timestamp: <unix>`, `X-Signature: sha256=HMAC_SHA256(secret, "<ts>." + raw_body)`;
  body `{"event_id":"evt_1","event_type":"payment.received","data":{"account_number":"…","amount":"250.00","reference":"INV-1"}}`.
  Python helper: `app.security.webhook.sign_headers(raw, secret)`.
* **Event types** (fixed whitelist): `payment.received` (creates a PENDING credit that still needs customer + manager approval),
  `fraud.alert` (notifies managers + audit), `test.flaky` (non-production only: simulate failures).
* **Idempotency, three layers:** (1) `UNIQUE(source,event_id)` drops redelivered webhooks (same id + different payload -> 409);
  (2) atomic claim + compare-and-set on `locked_by`, so no two workers run one event; (3) handlers are replay-safe
  (deterministic transaction id, `INSERT IGNORE` notifications), so crash-after-work-before-ack retries change nothing.
* **Retry:** `delay = min(cap, base * 2^(attempt-1)) * jitter(0.5-1.0)`, up to `EVENT_MAX_ATTEMPTS`. 4xx/business errors are permanent
  (dead-letter at once); DB outages, 5xx and unexpected errors are retried. Orphaned `PROCESSING` events (worker crash) are recovered
  after `EVENT_VISIBILITY_TIMEOUT_SECONDS`. Full attempt history is in `workflow_runs`.
* **Dead letters (ADMIN):** `GET /events/dead-letters`, `POST /events/dead-letters/{id}/replay|discard`, `GET /events`, `GET /events/{id}`.
  Users read their alerts at `GET /notifications`.
* Scale-out: run any number of API processes; `SKIP LOCKED` keeps them from double-claiming. Set `EVENT_WORKER_ENABLED=false` on nodes that should only receive webhooks.
#   B a n k i n g - A g e n t - S y s t e m  
 