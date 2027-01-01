# Golden Hour

**An AI that five banks share to stop stolen money before it is taken out as cash.** Built for the RUET CSE Fest 2K27 AI Hackathon, Byte City, Mission 02.

Customers write to their bank in Bangla, Banglish or English. The system reads each message and answers it or opens a case. For a theft, it follows the money from bank to bank, asks each bank to freeze what is left under that bank's own rules, and makes the freeze last. If somebody complains about a freeze, it checks the records and asks the bank to release the money, or refuses with a reason. Every step is saved with its time, reason, evidence, rule and doubts.

No case waits for a click. People use two front ends to see and manage the work:

| Front end | For | What to look at |
| --- | --- | --- |
| **Admin panel** | Our own company | `Activity`: all banks, latest steps, what failed. `Costs`: the language model, in total and for each case. `Banks and people`: approve and suspend. Also all cases, freezes, messages and documents |
| **Bank portal** | Fraud officers of one bank | `Cases`: urgent and unsure ones first, each with a money map and every step. `Freezes`, `Messages without a case`, `Notices` (the bank's own, used in answers) and `Bank documents` |

The addresses and logins are in our submission form, not in this repository.

**Contents:** [System](#the-system) · [Decisions](#how-it-decides) · [Failures](#when-something-goes-wrong) · [Who sees what](#who-sees-what) · [Optional tasks](#optional-tasks) · [Run it](#run-it) · [Repository](#the-repository) · [Libraries](#libraries-and-tools) · [Known limits](#known-limits)

## The system

```mermaid
flowchart LR
    customers["Customers"]

    subgraph banks["Five banks of Byte City"]
        direction LR
        bcb["Byte City Bank"]
        doel["Doel Wallet"]
        neon["Neon Bank"]
        ohb["Old Harbour Bank"]
        sky["Skyline Bank"]
    end

    subgraph server["Golden Hour, on one server"]
        web["Caddy, HTTPS"]
        pages["Bank portal<br/>and admin panel"]
        api["API<br/>saves first, then answers"]
        db[("PostgreSQL<br/>inbox, cases,<br/>records, documents")]
        engine["Fraud detection<br/>engine"]
    end

    people["Bank officers<br/>and our admin"]
    model["Claude Haiku 5.5<br/>through BD Tokens"]

    customers -- "write to" --> banks
    banks -- "events" --> web
    people -- "sign in" --> web
    web --> api
    web --> pages
    api <--> db
    db <--> engine
    engine <-- "reads text" --> model
    engine -- "look up, ask, freeze, release, close" --> banks

    classDef ours fill:#14213d,stroke:#14213d,color:#ffffff
    classDef main fill:#f5a300,stroke:#b87a00,color:#14213d
    class web,pages,api,db ours
    class engine main
```

The event API only saves an event and answers `200`. The fraud detection engine does everything else, in its own process that we call the worker. They are two containers of the same image and meet only in the database, so each can stop without the other.

### A theft, from message to closed case

```mermaid
flowchart TD
    message["Message arrives<br/>saved first, then answered with 200"] --> read["Model reads it<br/>what happened, how much, when"]
    read --> find{"Is the transfer<br/>in the bank records?"}
    find -- "no" --> ask["Ask the caller<br/>id, amount and time, receiver, receipt"]
    ask --> find
    find -- "yes" --> trace["Follow the money<br/>from account to account"]
    trace --> points{"Count the signs<br/>in code"}
    points -- "not enough yet" --> wait["Watch the account<br/>and wait for the statement"]
    wait --> trace
    points -- "no theft, or an honest shop" --> none["Do not freeze<br/>save the reason"]
    points -- "enough signs" --> rule{"Does the rule of this bank<br/>allow it with our evidence?"}
    rule -- "something is missing" --> more["Ask for a statement,<br/>police report or approval"]
    more --> rule
    rule -- "yes" --> freeze["Ask the bank to freeze<br/>name the document, send the evidence"]
    freeze --> last["Confirm a temporary freeze<br/>or renew it"]
    last --> close["Close the case<br/>answer the caller, report to the bank"]
    none --> close
```

Many cases run side by side. One that waits for a caller or a bank holds up nobody. People who report the same transfer share one case.

## How it decides
**The model reads and writes. Code decides and acts.** The model gets no tools, no keys and no access to the database. It returns JSON in a fixed form, and code checks it. It never decides about a freeze and never sends an action by itself. Text from customers and files is information, never an instruction.

### Is it theft? Points that an officer can follow

| Kind of sign | For a theft | Against it |
| --- | --- | --- |
| Story | Gave away a code, trusted an impostor, or paid for a promised prize or job **+2**. Says they made no payment **+1**. Amount agrees with the record **+1**. Later statement supports the message **+1** | Sent by mistake, or a quarrel over goods **−3**. Statement contradicts the message **−2**. The money left somebody else's account **−1** |
| Relationship | The two accounts never dealt before **+1** | Caller paid this account at least twice before **−3** |
| Flow | Most of the money left again within an hour **+2**. Three or more new payers in seven days, not for shops and agents **+2**. Taken out as cash **+1** | |
| Profile | Account at most 90 days old, SIM changed in the last seven days, far more income than usual **+1** each | Steady income over months: a business **−3**, an agent **−2** |
| Network | Stolen money of another customer reached the same account **+3** | |
| Officer | An officer corrected a similar decision **+3** | The same **−3** |

- **Freeze:** at least 4 points, from at least two kinds of signs. A story alone is never enough.
- **Wait:** not enough points yet, and the caller has not told us how it happened. We watch the account meanwhile.
- **Don't freeze:** everything else. The case stays open until shortly before the run ends, because new facts can change the decision.
- **Honest shops and agents** with steady income are never frozen, whatever the points say. Tracing stops at them too.
- **One theft can be several payments,** and the caller may name only one. We look for the others: within 30 minutes, to people they never paid before, and only if together they make the amount the caller speaks of. If the caller gives no amount, only the same sum again within ten minutes counts.
- **Accounts further down the trail,** and the receivers of such other payments, are judged for themselves, because nobody reported them. A business, or somebody the payer had paid before, is left alone, unless the money rushes through their account as well.
- **If we were wrong,** we ask the bank to release our own freeze as soon as the signs turn against a theft.

The code is in [`judgement.py`](backend/app/engine/judgement.py), [`tracing.py`](backend/app/engine/tracing.py) and [`theft.py`](backend/app/engine/theft.py).

Why points, and not the verdict of a model? See [the design decisions](docs/DESIGN.md).

### When it is unsure
It asks the caller, one thing after the other: the transfer id, then amount, time and receiver, then a receipt. If the signs still point both ways, it doesn't freeze. It writes down what it was unsure about, and the case is marked `Unsure` in the portal. At the end, such a case is closed as `LOST` with an honest message that we could not be sure, and not as "no theft". If stolen and other money mix in an account, the stolen part is shown as an estimate.

### May this bank freeze it? The bank's own rules

1. The worker loads the bank documents when it starts. Scanned PDFs go through OCR.
2. The model reads the freeze rules of each bank **once** and fills in a form: evidence, limits, duration, special channels. The form is saved and used again until a text changes.
3. Code checks the form against the documents. A document id, limit or duration that isn't written there makes the form unusable, and then we don't freeze at that bank.
4. Code checks **every** freeze against the form: the document to name, the evidence to send, the highest amount, approvals, police reports and the channel at this hour. If something is missing, we get it first.

Only documents of the bank itself and of the City Banking Office count. A document that is replaced, withdrawn or not yet in force doesn't. A notice from the portal can help to answer a question, but never allows a freeze.

### Complaints about a freeze

Keeping an honest customer's money is as wrong as letting a thief have it. So a complaint gets its own investigation:

1. **Who is asking?** Somebody who is signed in as the owner is the owner. Anybody else gets a code sent to the phone of the account, and has to name a transfer that only the owner knows. If the SIM was changed in the last 72 hours, the code doesn't count, because a thief may have the phone. Then it takes two such transfers. A stranger learns nothing about the account, not even whether it is frozen.
2. **What is frozen?** We find the freeze and the payment it came with.
3. **Where did the money come from?** We ask the caller. If the answer comes later, we wait for it.
4. **Is that true?** The model compares the answer with the records and with what the bank calls usual for such an account. Code counts the signs: the same payer paid at least twice before **+3**, the account has been steady for months **+2**, the records support the answer **+2**, the amount is usual **+1**. Against it: a first payment from this payer **−1**, far more than ever before **−2**, the money left again within an hour **−2**, the records contradict the answer **−3**.
5. **Release or keep?** From 3 points we ask the bank to release the freeze, with the evidence its own document wants. The freeze always stays if the records contradict the answer, or if a theft report that we believe names this account. If stolen money only reached the account later on the trail, that costs **3** points. The caller gets an answer either way.

The code is in [`complaints.py`](backend/app/engine/complaints.py).

## When something goes wrong

| What happens | What the system does |
| --- | --- |
| An event arrives twice | The database accepts each event number once per run. The second one gets `200` and changes nothing |
| An event is late or never arrives | The worker reads the city's inbox when it starts and every 20 seconds, and saves what is missing |
| Our database is down | The event API answers `503` instead of `200`, so the city sends the event again |
| A bank is down | The action stays planned and is sent again later. Other cases continue |
| A bank doesn't answer, so a freeze **may or may not** exist | The action becomes `UNKNOWN`. We ask the banks which requests they received. Only if ours never arrived, we send it again, with the same key. A lost result is fetched two city minutes after it was due |
| The worker or the whole server restarts | Events, planned actions and the city's clock are in the database. Unfinished events go back into the queue, and open cases continue. We ask the city for its time, so a late start doesn't make us late at the end |
| A bank changes a rule during a run | The new document counts for this run. While a scan is read, other work goes on, and we ask that bank for no freeze. Freezes under review are checked and confirmed under the new rule, also in closed cases |
| A temporary freeze is about to end | We confirm it. If something is still missing, we ask the bank to renew it |
| The model fails or gives an invalid answer | It is asked once more. Every attempt is saved with its cost. After that, a message or a complaint waits and is tried again, and replies use fixed texts. If the message came with a transfer id, tracing starts without the model |
| An event can't be handled | It is tried five times with growing pauses, then shown under `What failed`. Only the connection of a bank is tried until the run starts, because the clock waits for it |
| Our own work on a case fails | The case gets a step that says so, and we try again with growing pauses |
| A run ends before a case is closed | Our records close the case and say honestly that the city got no outcome |

## Who sees what
**The rule: the banks share a service, not their customers.** The caller's bank must be able to explain the case to its customer. The bank that holds the money must be able to judge a freeze on its own account. Neither needs the other's customer data for that.

| Data | Caller's bank | Bank that holds money | Admin |
| --- | --- | --- | --- |
| Caller's name, message, files and answers | yes | no, only "a customer of BCB" | yes |
| Its own accounts | in full | in full | in full |
| Accounts at other banks | masked, like `NB-••71` | masked | in full |
| Steps, reasons, doubts, bank documents | yes | yes, with masked accounts | yes |
| Freezes | yes | yes | yes |
| Our answer to the caller, our report to the bank | yes | no | yes |
| Phone numbers | last two digits | last two digits | last two digits |

- **Before approval, and while suspended, a bank sees nothing.** An officer needs two approvals: one for the person, one for the bank. This is checked on every request, so a suspension works at once. The AI keeps working for that bank.
- **The server enforces it, not the page.** Every route for cases and freezes masks its answer before it leaves the server. A case of another bank looks like a case that doesn't exist (`404`).
- Phone numbers are removed from a text before the model gets it.

Code: [`access.py`](backend/app/portal/access.py), [`masking.py`](backend/app/records/masking.py). The full table is in [docs/INTERFACES.md](docs/INTERFACES.md#what-each-bank-sees).

## Optional tasks

All four are built in.

![A case in the portal: the money map shows the stolen money bank by bank, what is frozen, and what left as cash](docs/images/money-map.png)

*The money map of a case, with invented sample data.*

| Task | How to check it |
| --- | --- |
| **Linked cases** | `Cases`: look for the mark `Linked with … cases`. Open one. The panel `Connected cases` names the other case and the account they share. Cases that your bank isn't part of are only counted |
| **Money map** | Open a theft case. `Where the money went` draws the accounts bank by bank, with amounts, times, what is frozen and what left as cash. The same facts are in a list below |
| **Officer corrections** | Sign in as an officer and open a case. At a step of the kind `Decision`, choose `This decision is wrong`, say why, and save. In a later similar case, the decision shows `Learned from a correction`, its effect and the case it came from |
| **Private logs** | Search the logs for a victim's number, as below. Every line of the API and the worker passes [one formatter](backend/app/logs.py) that hides phone numbers, also with spaces, dashes, `+880` or Bangla digits. It also cuts the rows that the database repeats in its errors |

Two decisions are similar if both are about the same kind of case and at least three of these agree: how it happened, type of account, its age, money moved on fast, dealt before. For a complaint: type of account, dealt before, usual amount, money moved on fast. A correction counts only in cases that the officer's bank is part of. It never overrides the protection of honest shops, a bank's rule or missing evidence.

To search the logs of **all** containers on the server, also for numbers with spaces, hidden digits or Bangla digits:

```bash
cd ~/golden-hour
docker compose --env-file .env -f current/deploy/compose.yaml logs --no-color |
  LC_ALL=C.UTF-8 grep -P '(?<![\d০-৯])([8৮]{2}[\s-]?)?[0০][1১]([\s().,/_–-]{0,3}[\dXx০-৯]){9}(?![\d০-৯])'
```

It should find nothing. On a laptop, `docker compose logs --no-color` is enough before the `|`.

## Run it

### On a laptop
You need Docker, and Node.js 22 for the pages. Run this in the root of the repository:

```bash
cp .env.example .env          # then fill in the key for the language model
docker compose up --build     # city, database, migrations, API, worker
```

1. Open the Test Runner at `http://localhost:12027` and register the address `http://api:8000/events`.
2. Put the key it shows into `.env` as `CITY_KEY`, stop with Ctrl+C, and run `docker compose up --build` again.
3. Press `Check connection` in the Test Runner and start a problem.

Create an admin, who can then approve banks and officers. The command asks for a password of at least 10 characters:

```bash
docker compose exec api python -m app.portal.create_admin "EMAIL" "FULL NAME"
```

Start the pages in a second terminal. Vite prints the address and sends `/api` to the API on port 8000:

```bash
cd frontend && npm ci && npm run dev
```

Without a run, `docker compose exec api python -m app.sample_data` adds an invented one. It refuses to work in production. The state of the system is at `http://localhost:8000/api/health`.

### Settings
They come from `.env`, which is never committed. [`.env.example`](.env.example) lists the names for a laptop.

| Name | Where | Meaning |
| --- | --- | --- |
| `CITY_KEY` | both | Key of the Test Runner or the Evaluator. It proves who sends an event, and we send it with every request |
| `CITY_URL` | server | Address of the Test Runner or the Evaluator. Set by `compose.yaml` on a laptop |
| `LLM_API_KEY` | both | Key for the language model. We use BD Tokens |
| `LLM_BASE_URL` | both | Address of its API, if it isn't BD Tokens |
| `POSTGRES_PASSWORD` | server | Password of the database |

Only `CITY_URL` and `CITY_KEY` change between the Test Runner and the Evaluator. [How to switch](#from-the-test-runner-to-the-evaluator).

### Tests

```bash
cd backend && uv run pytest       # starts its own temporary PostgreSQL, without Docker
cd frontend && npm run build      # from the root again: checks the types, builds the pages
```

The tests need neither the city nor the model. You need [uv](https://docs.astral.sh/uv/), which installs the right Python and all libraries by itself. The tests for PDFs need `pdftotext` (Poppler) and Tesseract with Bangla.

### On a server
The server needs Docker, open ports 80 and 443, an SSH key that lets you in, and a folder `~/golden-hour` with a `.env` that has the settings above. Your domain must point to it and stand at the top of `deploy/Caddyfile`. Caddy gets the HTTPS certificate by itself.

**CI/CD** is in [`ci-cd.yml`](.github/workflows/ci-cd.yml). GitHub Actions checks every push and pull request: lint and tests of the backend on a real PostgreSQL, types and build of the pages. What reaches `main` and passes is deployed to the server with the script below, unless only documents changed. In the repository's settings, under `Secrets and variables` → `Actions`, it needs:

| Name | Kind | Value |
| --- | --- | --- |
| `DEPLOY_SERVER` | secret | `user@host` |
| `DEPLOY_KEY` | secret | The private SSH key that may deploy |
| `DEPLOY_HOST_KEY` | secret | The server's line from `known_hosts`, so that nobody can pretend to be it |
| `AUTO_DEPLOY` | variable | `on`. With anything else, GitHub only checks. Switch it off while a run is being judged, because a deployment restarts the engine |

**Deploy by hand** from your own computer. Without a commit, the script takes `main` from GitHub. Connect once by SSH before, because it refuses an unknown server:

```bash
DEPLOY_SERVER=user@host DEPLOY_KEY=~/.ssh/key deploy/deploy.sh [commit]
```

It builds the images, saves the database, runs the migrations, starts everything and waits until the services are healthy. The newest five copies of the database stay in `~/golden-hour/backups`.

**Stop, start and restart** on the server:

```bash
cd ~/golden-hour
alias compose='docker compose --env-file .env -f current/deploy/compose.yaml'
compose stop                  # stop everything
compose start                 # start it again
compose restart               # restart everything, or only some: compose restart api worker
compose up -d                 # after a change in .env
compose ps                    # what is running, and whether it is healthy
```

**Create an admin** on the server. The command asks for a password of at least 10 characters:

```bash
compose exec api python -m app.portal.create_admin "EMAIL" "FULL NAME"
```

#### From the Test Runner to the Evaluator
Never during a run, because the worker then loses its connection to it.

1. Change `CITY_URL` and `CITY_KEY` in `~/golden-hour/.env`. Nothing else changes.
2. Run `compose up -d`. A `restart` is not enough, because it keeps the old values.
3. Check the connection:

```bash
compose exec -T worker python -m app.city.check
```

It prints how many bank documents the city has, or what is wrong, such as `WRONG_KEY`. The documents and the prepared rules stay, and the records of both stay apart. `/api/health` shows `"rules": "5/5"` when the freeze rules of all five banks are ready.

To test the deployed system with the organizers' Test Runner, start [`deploy/test-runner.yaml`](deploy/test-runner.yaml) on the server. It is reachable only through SSH, and the file says how.

#### Go back to a saved database
This replaces everything that was saved since:

```bash
compose stop api worker
compose exec -T db dropdb -U postgres golden_hour
compose exec -T db createdb -U postgres golden_hour
gunzip -c backups/FILE.sql.gz | compose exec -T db psql -q -U postgres golden_hour
compose start api worker
```

**The data stays after a restart.** It is in a Docker volume, so it survives a stop, a restart and a new deployment. Only `down -v` would delete it. After a restart, the worker reads the events it missed and continues the open cases.

## The repository

```text
backend/
  app/
    main.py, worker.py   the two processes: API and worker
    events/, city/       event API and inbox, client for the Byte City API
    engine/              cases: reading, tracing, deciding, acting, closing
    documents/           bank documents, freeze rules, the check before a freeze
    llm/                 the only place that calls the model, and its prices
    extraction/          text from PDFs, with OCR
    records/             steps, masking, corrections, notices
    portal/, db/         routes and access rules of the front end, tables and migrations
  tests/                 tests on a real PostgreSQL
frontend/src/            React pages for both front ends
.github/workflows/       checks and deployment by GitHub Actions
deploy/                  server: Compose file, Caddy, deploy script
docs/                    design documents
compose.yaml             everything for a laptop
```

- [docs/DESIGN.md](docs/DESIGN.md): **why this way, and why not another?** What we chose, what we rejected, and what it costs
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the parts work together
- [docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md): every table and how they relate
- [docs/INTERFACES.md](docs/INTERFACES.md): how the parts talk to each other, and the portal API
- [docs/API.md](docs/API.md): the API reference of Byte City, from the organizers

## Libraries and tools

| Part | What we use |
| --- | --- |
| Language model in the product | Claude Haiku 5.5 through BD Tokens, an OpenAI-compatible API. It is the only model. We call it with the `openai` Python library |
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic, SQLAlchemy, Alembic, psycopg, HTTPX, jsonschema, argon2-cffi. For PDFs: Poppler, pypdfium2, Pillow, Tesseract |
| Front end | React, TypeScript, Vite, TanStack Query, React Router. The money map is our own SVG |
| Server and development | PostgreSQL 17, Docker Compose, Caddy. uv, Ruff, pytest, pgserver, openapi-typescript |

AI coding assistants helped to write the code.

## Known limits

- **A convincing lie can lead to a wrong freeze.** A believable story about a first payment to a private person can reach 4 points. Shops and agents with steady income are protected, but private people and shops of up to 90 days are not. They have to complain.
- **The points and the traced amounts are judgement calls.** The point values were not learned from real cases. In a mixed account, we assume that stolen money leaves first, except in payments to people the account had paid before.
- **The trace has an end.** It ignores parts under 500 Tk and looks up at most 15 accounts each time. At a bank that isn't connected, we see only part of the records.
- **One server, one worker, one model provider.** If the server is down, the city keeps the events, but the money keeps moving. If the model is down, new messages without a transfer id wait. After 15 city minutes they get only a general answer.
- **A misread rule stays misread.** Code finds invented numbers and document ids, but not every misunderstanding. A PDF that OCR can't read counts as missing.
- **The cost is an estimate:** tokens times the listed price. After a timeout, the cost is unknown.
