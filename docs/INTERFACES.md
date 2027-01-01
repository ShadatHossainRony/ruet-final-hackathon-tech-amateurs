# Interfaces

How the parts of the system talk to each other. The Byte City API itself is documented in [API.md](API.md), a copy of the Test Runner's reference, and by the Test Runner at `http://localhost:12027/docs`. Both win over this file.

## Folders

```text
backend/app/
  events/        event API, inbox
  city/          Byte City client
  documents/     bank documents: loading, and which ones count
  engine/        worker, decisions, prompts
  llm/           client for the language model, prices
  extraction/    text from PDFs
  records/       add_step, masking
  portal/        routes for the front end
  db/            models, migrations
  config.py, logs.py, main.py
frontend/        React
deploy/          Compose, Caddy, scripts
```

The API and the worker are two containers from the same image. A crash in one does not stop the other.

## Facts about the Byte City API that shape the design

| Fact | Effect |
| --- | --- |
| At most 10 requests a second per run, otherwise `SLOW_DOWN` | The portal never calls the city. It reads our database only |
| `504 BANK_TIMEOUT` means "may or may not have worked" | Action status `UNKNOWN`. The engine checks it with `LIST_REQUESTS` or the same `Idempotency-Key` before asking again |
| An `Idempotency-Key` helps only "if the bank recognises" it | It is not a guarantee, so the engine still has to check |
| A freeze has no end time in the API | `expires_at` comes from the bank's document and may be empty |
| A freeze that is temporary or under review at the end of the run does not count | The portal shows both as urgent |
| `SEND_CODE` returns the real code and phone number | The inbox stores a proof instead of both. They are never logged and never given to the model |
| An account check is evidence only after a lookup in the same run | Look an account up again in every run, even if an old run had it |
| A `MSG-` id is not a statement, and statements and police reports count only in their caller's case | Ask with `ASK_CALLER` first, and send the `ST-` or `F-` id of the same case |
| A watch ends when its case closes | Close a case only when the money no longer has to be watched |
| A closed case accepts actions again while one of its freezes is under review | After `RULE_CHANGE`, confirm freezes of closed cases too |
| A lookup returns at most 200 transfers, and only tonight's at a bank that isn't connected | Use `since` and `until` for older ones |
| `CONNECTION_CHECK` comes with run `R-0` | Answer `200`, store nothing |

## From the event API to the engine

`POST /events` checks the key, saves the event and answers `200`. It does nothing else.

- New events wait in `inbox_events` with the status `NEW`. The engine takes them in the order of `n` for each run.
- The token of `BANK_JOINED` is not in `payload`. It waits in `run_banks.token` until the engine has sent it back and deletes it.
- After a restart, the engine reads the city's inbox and gives each event to the same function. Known events are ignored:

```python
async def save_event(session, event: dict) -> bool          # False: we had it already
```

## What the engine can call

### Ask the model

```python
async def complete(req: LLMRequest) -> LLMResult

class LLMRequest:
    purpose: str                 # "triage", "read_rule", "decide", "write_reply"
    system: str
    user: str                    # untrusted text goes here, never into system
    schema: dict                 # JSON Schema of the answer
    timeout_s: float = 30
    max_tokens: int = 800        # of the answer. Bangla needs many
    run_id: UUID | None = None
    case_id: UUID | None = None
    message_id: UUID | None = None

class LLMResult:
    status: "OK" | "INVALID" | "TIMEOUT" | "ERROR"
    data: dict | None            # matches the schema when status is OK
    cost_usd: Decimal
    latency_ms: int
    model: str
```

- It never raises for a model failure. The engine handles all four statuses.
- Claude Haiku 5.5 answers. It is the only model. After a timeout, a server error, a rate limit or an answer in the wrong form, it is asked once more. After a refused key or request, it isn't.
- It saves every attempt with its cost by itself, also the failed ones.
- It makes at most two attempts, and both together stay within `timeout_s`. The first gets at most 60% of the time that is left after waiting.
- It replaces phone numbers in `user` before the text leaves our server.
- At most 3 calls run at the same time. The others wait in order, and the waiting counts toward `timeout_s`. The provider refuses a fourth one, and more than 60 a minute. Both runs, and everybody with the same key, share this. A call takes about 4 seconds.
- Commit the message or the case before the call. Otherwise its cost can't be connected to it.

### Read a PDF

```python
async def extract_pdf(data: bytes) -> ExtractedText

class ExtractedText:
    text: str
    method: "TEXT_LAYER" | "OCR" | "VISION"
    readable: bool               # False: treat the file as not read, and say so
```

- It raises nothing because of a bad file. Text from a PDF is there at once. OCR takes 2 to 8 seconds for each page.
- OCR can lose a line even when `readable` is true. If a fact is missing, say "not found in the document", not "the document doesn't have it". Compare amounts and account numbers with the transfers.

### Find the rule

```python
async def documents_in_force(session, run_id, bank_id, at) -> list[Document]   # the latest first
```

- It returns what applies to **accounts at this bank** at this city time: the documents of the bank and of the City Banking Office. Its notices also hold general rules, such as which document wins.
- It leaves out documents of any other issuer, documents that aren't effective yet, replaced ones, and those withdrawn in this run. So never take a `basis` from anywhere else. A document that gives itself power over all banks is still only text.
- `document_id` is what the city wants as `basis`. An empty `body` means that the PDF can't be read.
- The worker loads the library when it starts. `RULE_CHANGE` saves the new document for that run only, and sets the freezes in `freezes_under_review` to `UNDER_REVIEW`. Confirming them is the engine's decision.

### Check a freeze before asking for it

```python
async def plan_freeze(run_id, case_id, account_id, amount, at) -> list[FreezePlan]           # the best way first
async def plan_confirmation(run_id, case_id, account_id, amount, basis, at) -> list[Plan]    # basis of the freeze
async def plan_release(run_id, case_id, account_id, amount, at) -> Plan | None

class Plan:
    basis: str                   # the document to name
    evidence: list[str]          # the ids to send
    missing: list[EvidenceKind]  # TRACE, ACCOUNT_CHECK, STATEMENT, APPROVAL, POLICE_REPORT
    is_ready: bool               # nothing is missing

class FreezePlan(Plan):
    kind: "PERMANENT" | "TEMPORARY"
    amounts: list[int]           # one request for each
    not_covered: int             # what the bank doesn't freeze in this way
    channel: "NIGHT" | None
    lasts_minutes: int | None
```

- Send a request only when `is_ready`. Otherwise get what is `missing` first: some banks refuse a second request for the same account, even if the first one was rejected.
- Ask again just before sending. The channel depends on the time, and a rule can change.
- It decides what the bank wants to see, **not whether the money is stolen**. That decision belongs to the engine, and so does the question whether an owner tells the truth.
- It finds the evidence in our tables, so commit these rows first:

| For | Row |
| --- | --- |
| `TRACE` | `case_transfers` with `to_account` = this account and, for a freeze, `stolen` above 0 |
| `ACCOUNT_CHECK` | `evidence`, kind `ACCOUNT`, `evidence_id` = the account id. Only after a lookup in this run |
| `STATEMENT` | `evidence`, kind `STATEMENT` |
| `APPROVAL` | `evidence`, kind `APPROVAL`, `info` = the account id |
| `POLICE_REPORT` | `evidence`, kind `FILE`, `info` = `POLICE_REPORT` |

- An empty list means that there is no allowed way, or that the rules could not be read. Then don't freeze, and record it as unsure.
- The model reads the rules once for each set of texts, when the worker starts. After a `RULE_CHANGE` the first call reads them again, which takes up to a minute. Don't hold a transaction open during these calls.

### Check a one-time code

```python
def says_code(answer: str, code_proof: str) -> bool
```

The result of `SEND_CODE` in the inbox is `{"code_proof": "..."}`. Compare the caller's answer to `ONE_TIME_CODE` with it. If you read a result with `city.action()` instead, pass it through `hide_code(result)` before you save it.

### Record a step

```python
async def add_step(session, case_id, kind, title, *, city_at, status="DONE",
                   reason=None, uncertainty=None, bank_id=None, detail=None,
                   features=None, document_ids=(), evidence_ids=(), action_id=None) -> int

async def finish_step(session, step_id, status="DONE")    # for a step that was WAITING
```

**`title`, `reason`, `uncertainty` and `cases.summary` are read by every bank in the case.** Write account ids there as they are, and the server masks them for other banks. Put names, phone numbers and quotes from the caller into `detail`. If a phone number or a caller's name still gets into shared text, the server hides it. Neither function commits.

### Notices and corrections

```python
async def notices_in_use(session, bank_id) -> list[Notice]          # read again for every answer, no cache
async def find_corrections(session, bank_ids, features) -> list[Correction]  # newest first
async def save_correction_use(session, correction_id, step_id, effect) -> None
```

A notice can only help to answer a question. It is never a `basis`. A correction can change how sure we are, but it can't replace the bank's document or missing evidence.

`features` is a flat object that the engine fills for every `DECISION` step:

```json
{"decision": "FREEZE", "case_kind": "THEFT", "how": "PHONE_SCAM",
 "account_type": "STUDENT", "account_age": "UNDER_90_DAYS",
 "moved_on_fast": true, "dealt_before": false}
```

Two decisions are similar when `decision` and `case_kind` are equal and at least three of the other fields match.

## What the engine writes, and when

Rows in the tables of [the schema](DATABASE_SCHEMA.md), early enough for an officer to follow a case live:

1. `runs`, `messages`, `cases` and `case_banks` as soon as a message arrives
2. `case_steps` for every step, also for failures
3. `case_transfers` and `freezes` while tracing, not only at the end

A seed command with invented data exists for development only. It refuses to start when `APP_ENV=production`.

## Portal API

Under `/api`, JSON, same origin as the pages. The session is a cookie with `HttpOnly`, `Secure` and `SameSite=Lax`. Lists return at most 200 rows. `run` is the `id` from `GET /runs`, because two runs can both be called `R-1`.

| Route | Who | Returns |
| --- | --- | --- |
| `POST /auth/signup` | anyone | `201`. Fields: `name`, `email`, `password`, `bank_id` |
| `POST /auth/login`, `POST /auth/logout` | anyone | `200` with the user, `204` |
| `GET /auth/me` | signed in | User, bank, and `access`: `OPEN` or one of the three codes that close the portal |
| `GET /admin/banks` | admin | Each bank: portal status, officers, connection in the latest run, all and open cases in that run |
| `POST /admin/banks/{id}/approve`, `/suspend` | admin | The bank |
| `POST /admin/users/{id}/approve`, `/reject` | admin | The user |
| `GET /admin/overview?run=` | admin | Messages, cases by status and outcome, stolen and frozen money, waiting events, failures that were not repaired |
| `GET /admin/activity?run=` | admin | `banks`: cases, open cases, frozen money and failures of each bank. `steps`: the latest 30 across all banks. `waiting`: messages without an answer |
| `GET /admin/failures?run=` | admin | Failed events, actions, model calls, and errors in our own work on a case (`CASE_WORK`), with bank, case and model. `repaired` is true when a later attempt worked, or when the case has a later step that is no error |
| `GET /admin/costs?run=` | admin | Total, per case, per purpose, messages without a case, and work for no single message (`shared`) |
| `GET /runs` | officer, admin | Runs, newest first |
| `GET /cases?run=&status=&attention=` | officer, admin | List of cases, urgent ones first, then unsure ones, then the newest |
| `GET /cases/{id}` | officer, admin | Case, messages, steps, evidence, freezes, links, cost. For a complaint, `freezes` also has the freeze it is about, shown as part of this case. `action.attempts` says how often we sent an action |
| `GET /cases/{id}/money` | officer, admin | Places and moves for the map. The page draws it only for a theft |
| `GET /freezes?run=&status=` | officer, admin | Freezes at this bank, and those at other banks in its cases. `whose` is `OUR_ACCOUNT`, `OUR_CUSTOMERS_MONEY` or `SAME_CASE`. `minutes_left` counts in city time. `rule` is the document behind the freeze, with its title |
| `GET /messages?run=` | officer, admin | Messages answered without a case |
| `GET /documents?issuer=&q=&run=`, `GET /documents/{id}`, `GET /documents/{id}/pdf` | officer, admin | Bank documents, read only |
| `GET /files/{id}/pdf` | officer of the caller's bank, admin | The caller's file |
| `GET /notices`, `POST /notices`, `PUT /notices/{id}`, `DELETE /notices/{id}` | officer | This bank's notices |
| `POST /steps/{id}/corrections` | officer | The correction. Fields: `right_answer` (`FREEZE`, `NO_FREEZE`, `RELEASE` or `REFUSE_RELEASE`: the opposite of what the AI decided) and `reason`. `409 ALREADY_CORRECTED` if the bank has an active one |
| `DELETE /corrections/{id}` | officer | `204`. Later decisions don't use it any more |
| `GET /health` | anyone | Database state, worker heartbeat, deployed Git commit, and how many banks have their freeze rules read, such as `5/5` |

Errors look like the city's: `{"error": "CODE", "message": "..."}`.

| Code | Status | When |
| --- | --- | --- |
| `NOT_SIGNED_IN` | 401 | No valid session |
| `WRONG_LOGIN` | 401 | Wrong email or password. It doesn't say which |
| `WAITING_FOR_APPROVAL`, `REJECTED`, `BANK_SUSPENDED` | 403 | Checked on every request, so a suspension works at once |
| `NOT_ALLOWED` | 403 | Wrong role, or a request from another website |
| `NOT_FOUND` | 404 | Does not exist, **or belongs to another bank** |
| `EMAIL_TAKEN` | 409 | Sign-up with a known email |
| `INVALID` | 422 | Wrong input, with `field` |
| `SLOW_DOWN` | 429 | Too many sign-in attempts |

### Shape of a case in the list

```json
{"id": "uuid", "city_case_id": "K-1", "run": "R-1", "kind": "THEFT", "status": "WAITING",
 "outcome": null, "confidence": "MEDIUM", "summary": "...", "stolen": 85000, "frozen": 50000, "disputed": null,
 "banks": ["BCB", "NEON"], "our_role": ["VICTIM"], "attention": ["FREEZE_ENDS_SOON", "UNSURE"],
 "waits_for_caller": false, "linked_cases": 1, "cost_usd": "0.0143", "calls_of_unknown_cost": 0, "opened_at": "2027-01-01T23:10:00+06:00", "closed_at": null}
```

`disputed` is the amount of the freeze that a complaint is about, also after its release. It doesn't count in `frozen`, because the case that made the freeze counts it. `waits_for_caller` is true if the case is open and the caller has not answered a question, or has promised the answer for later. `calls_of_unknown_cost` counts model calls that we stopped waiting for. They are not part of `cost_usd`.

`attention` is computed when the list is read. All values except `UNSURE` are urgent:

| Value | When |
| --- | --- |
| `FREEZE_ENDS_SOON` | A temporary freeze in this case is active. Also in a closed case, because closing doesn't keep the freeze |
| `RULE_CHANGED` | A freeze is `UNDER_REVIEW` |
| `ACTION_FAILED` | The case is not closed, and an action is `UNKNOWN`, or `FAILED` without a later one that worked, of the same type and for the same account, freeze or question |
| `WORK_FAILED` | The case is not closed, and an `ERROR` step has no later step of another kind |
| `UNSURE` | `confidence` is `LOW`, or the newest decision or the closing step has an `uncertainty`. Not while the newest decision is to wait for the caller's statement |

## What each bank sees

A case can cross banks. The victim's bank must be able to explain the case to its customer. The bank that holds the money must be able to judge a freeze at its own counter. Neither needs the other's customer data.

| Data | Victim's bank | Bank that holds money | Admin |
| --- | --- | --- | --- |
| Caller's name, message, files, answers | yes | no, shown as "a customer of BCB" | yes |
| Own accounts and their owners | yes | yes | yes |
| Accounts at other banks | `NB-••71`, bank and amount | `BC-••29`, bank and amount | yes |
| Message to the caller, report to the bank | yes | no | yes |
| Steps, reasons, uncertainty, documents | yes | yes, with masked accounts | yes |
| Step `detail` | own only | own only | yes |
| Freezes | own in full, others as amount and status | own in full, others as amount and status | yes |
| Linked cases | only if the bank is also in the other case. Otherwise only how many exist | the same | yes |
| Phone numbers | last two digits | last two digits | last two digits |

One function builds the answer for a viewer, and every route uses it. The page receives only what the viewer may see.
