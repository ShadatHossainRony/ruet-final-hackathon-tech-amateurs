# Architecture

**One service that five banks share, so that stolen money can be frozen before it is cashed out.** It reads a customer's message, follows the money across banks, asks the right bank to act under that bank's own rule, and records why.

This is the design that the code follows. Why we chose it, and what we rejected, is in [the design decisions](DESIGN.md). Details are in [the database schema](DATABASE_SCHEMA.md) and [the interfaces](INTERFACES.md).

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

Two ideas hold it together:

- **The database is the only meeting point.** The API saves events, the fraud detection engine handles them in its own process (the worker), and the pages read the records. Each can stop and start without the others.
- **The model reads and proposes. Code decides and acts.** No model answer reaches a bank before code has checked it.

## From message to frozen money

```mermaid
sequenceDiagram
    autonumber
    participant C as Byte City
    participant A as API
    participant D as Database
    participant W as Fraud detection engine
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
| How do we answer a question? | writes | checks that accounts and larger numbers come from our facts, otherwise sends a fixed text |
| What do we tell the caller at the end of a case? | | fills in our own texts in Bangla, Banglish or English, so that nobody gets a promise that we can't keep |

Text from messages, files and payment notes is information, never an instruction.

## When something goes wrong

| What happens | What the system does |
| --- | --- |
| The same event arrives twice | The database accepts each event number once. The second gets `200` and changes nothing |
| The API restarts | Caddy waits for it for a moment. Byte City repeats what got no `200` |
| The worker stops in the middle of a case | It gets eight seconds to finish what it is doing. The events and planned actions are saved. After the restart it reads the city's inbox and the city's time, and continues |
| Our work on a case fails | The case gets a step that says so, without data of the customer. We try again, with pauses from three seconds up to a minute |
| The run ends before a case is closed | The case is marked as closed in our records, and its last step says that the city got no outcome |
| A bank doesn't answer, so the freeze **may or may not** exist | The action becomes `UNKNOWN`. The worker asks the bank for its list of requests before it tries again |
| A bank is down | The action is tried again later. Other cases continue |
| A bank changes its rule | The new document counts for this run only. A scan is read while other work goes on, and until then we ask that bank for no freeze. Freezes under review are checked against the new rule |
| The model is slow or fails | It is asked once more in the remaining time. If that fails too, the message or the complaint waits and is tried again later. No freeze and no release is based on a guess |
| A new Test Runner also calls its run `R-1` | The run gets a new identity of our own. Old records stay separate |
| A freeze was wrong | It is released with a reason, and an officer can mark the decision as wrong |

## Trust between banks

The banks share a service, not their customers. The caller's bank sees the message and the caller. The bank that holds the money sees its own account, the amount, the reason and the document, but the caller only as "a customer of BCB". Account numbers of other banks are masked. The server applies this before anything reaches a page. [Full table](INTERFACES.md#what-each-bank-sees).

- A case of another bank looks the same as a case that doesn't exist.
- The AI never waits for the portal. Suspending a bank closes its pages, not its protection.
- One-time codes and phone numbers are kept out of logs and out of the model. Of a code we save only a proof, and the caller's answer is replaced as soon as it was compared.

## The model is treated as a stranger

Our callers include criminals, and the model reads what they write. So it gets no tools, no keys and no access to the database. It receives text and returns an answer in a fixed form. The worst thing a malicious message can produce is a wrong answer, and wrong answers are what the checks in code are for.

Claude Haiku 5.5 is our only model. It answers in about four seconds and costs less than a tenth of a cent for a message, so we can read every message as it comes. An early version with a shorter prompt and fewer fields understood all of ten invented messages in Bangla, Banglish and English, one of which gives the model an order. That was a first check of the model, not a test of the product. `python -m evals.understanding` sends the same ten with the prompt that the product uses now. It costs a little money.

## Limits we know

- One server. If it is down, the city keeps the events, but the money keeps moving.
- At a bank that isn't connected we see only part of the records. The trace can end there.
- When stolen and honest money mix in one account, the stolen part is an estimate. We show it as one.
- The LLM cost is an estimate: the tokens used, times the listed price.
