# Architecture

**One service that five banks share, so that stolen money can be frozen before it is cashed out.** It reads a customer's message, follows the money across banks, asks the right bank to act under that bank's own rule, and records why.

This is the design that the code follows. Details are in [the database schema](DATABASE_SCHEMA.md) and [the interfaces](INTERFACES.md).

## The system

```mermaid
flowchart LR
    city["Byte City<br/>customers and banks"]
    people["Bank officers<br/>and our admin"]

    subgraph vps["One server"]
        caddy["Caddy<br/>HTTPS"]
        web["React pages"]
        api["API<br/>FastAPI"]
        worker["Worker<br/>investigates and decides"]
        db[("PostgreSQL<br/>inbox, cases, records")]
    end

    model["Claude Haiku 5.5<br/>through BD Tokens"]

    city -- "events" --> caddy
    people --> caddy
    caddy --> web
    caddy --> api
    api -- "save, then answer 200" --> db
    worker <--> db
    worker -- "look up, ask, freeze, close" --> city
    worker -- "read, propose" --> model
```

Two ideas hold it together:

- **The database is the only meeting point.** The API saves events, the worker handles them, the pages read the records. Each can stop and start without the others.
- **The model reads and proposes. Code decides and acts.** No model answer reaches a bank before code has checked it.

## From message to frozen money

```mermaid
sequenceDiagram
    autonumber
    participant C as Byte City
    participant A as API
    participant D as Database
    participant W as Worker
    participant L as Model

    C->>A: MESSAGE
    A->>D: save the event
    A-->>C: 200
    W->>D: take the next event
    W->>L: what does this person want?
    L-->>W: structured answer
    W->>C: look up the transfer and the accounts
    W->>C: open a case, watch the account, ask the caller
    Note over W: follow the money, find the bank's rule
    W->>W: check rule, evidence and amount in code
    W->>D: save the planned freeze
    W->>C: REQUEST_FREEZE with document and evidence
    C->>A: ACTION_RESULT, some city minutes later
    A->>D: save the event
    W->>C: confirm the freeze, close the case
    W->>D: every step, with its reason and its doubts
```

Nothing waits for one slow case. While a caller looks for a receipt, the worker continues with the others.

## Who decides what

| Question | Model | Code |
| --- | --- | --- |
| What does the message say, in Bangla, Banglish or English? | reads | checks the structure |
| Does the caller own this account? | | compares it with the login. Otherwise: a code to the phone, and a transfer that only the owner knows |
| Is a complaint about a freeze right? | compares the explanation with the records | counts the signs in the records. If the two disagree, the freeze stays |
| Where did the money go, and how much of it is stolen? | | follows the transfers |
| Which document applies, and what does it ask for? | reads the documents once, before a run | checks dates, issuer and evidence for every request |
| Is this theft? | says what kind of story it is | adds points for signs in the story and the records. Without enough, it asks, waits or refuses |
| May this freeze be sent? | | decides |
| How do we explain it to the caller? | writes | checks that accounts and larger numbers come from our facts, otherwise sends a fixed text |

Text from messages, files and payment notes is information, never an instruction.

## When something goes wrong

| What happens | What the system does |
| --- | --- |
| The same event arrives twice | The database accepts each event number once. The second gets `200` and changes nothing |
| The API restarts | Caddy waits for it for a moment. Byte City repeats what got no `200` |
| The worker stops in the middle of a case | The events and planned actions are saved. After the restart it reads the city's inbox and continues |
| A bank doesn't answer, so the freeze **may or may not** exist | The action becomes `UNKNOWN`. The worker asks the bank for its list of requests before it tries again |
| A bank is down | The action is tried again later. Other cases continue |
| A bank changes its rule | The new document counts for this run only. Freezes under review are checked against it |
| The model is slow or fails | It is asked once more in the remaining time. If that fails too, the message or the complaint waits and is tried again later. No freeze and no release is based on a guess |
| A new Test Runner also calls its run `R-1` | The run gets a new identity of our own. Old records stay separate |
| A freeze was wrong | It is released with a reason, and an officer can mark the decision as wrong |

## Trust between banks

The banks share a service, not their customers. The caller's bank sees the message and the caller. The bank that holds the money sees its own account, the amount, the reason and the document, but the caller only as "a customer of BCB". Account numbers of other banks are masked. The server applies this before anything reaches a page. [Full table](INTERFACES.md#what-each-bank-sees).

- A case of another bank looks the same as a case that doesn't exist.
- The AI never waits for the portal. Suspending a bank closes its pages, not its protection.
- One-time codes and phone numbers are kept out of logs and out of the model.

## The model is treated as a stranger

Our callers include criminals, and the model reads what they write. So it gets no tools, no keys and no access to the database. It receives text and returns an answer in a fixed form. The worst thing a malicious message can produce is a wrong answer, and wrong answers are what the checks in code are for.

Claude Haiku 5.5 is our only model. It answers in about four seconds and costs less than a tenth of a cent for a message, so we can read every message as it comes. In our first test it understood ten of ten invented messages in Bangla, Banglish and English, one of which gives the model an order. Ten messages are a first check, not a proof. `python -m evals.understanding` repeats it.

## Choices

| We chose | Instead of | Because | What it costs us |
| --- | --- | --- | --- |
| One database as storage and queue | Redis or Kafka | One thing to run and to recover | Not made for thousands of events a second |
| One backend image, started as API and worker | Microservices | Small team, one deployment, separate crashes | Both must be deployed together |
| Code decides, model advises | An agent that acts by itself | Every freeze can be explained and repeated | More rules to write |
| Bank rules prepared before a run | Searching all documents for every message | Faster, cheaper, and can be checked in advance | A rule that is read wrongly stays wrong until it is found |
| One small, fast model for everything | A stronger model for hard cases, and a backup | The hard part is done in code, so the model only reads and writes. One model means one set of prompts to check | If the model is down, messages wait, and callers get only fixed texts |
| Pages ask for news every few seconds | WebSockets | Survives restarts without extra code | A few seconds of delay |

## Limits we know

- One server. If it is down, the city keeps the events, but the money keeps moving.
- At a bank that isn't connected we see only part of the records. The trace can end there.
- When stolen and honest money mix in one account, the stolen part is an estimate. We show it as one.
- The LLM cost is an estimate: the tokens used, times the listed price.
