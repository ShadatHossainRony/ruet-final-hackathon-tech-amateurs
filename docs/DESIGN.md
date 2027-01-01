# Design decisions

**Why this way, and why not another?** Each part names what we chose, what we rejected, and what our choice costs. How the system works is in [ARCHITECTURE.md](ARCHITECTURE.md).

Three facts shaped everything:

- **Time is short.** In judging, a city minute lasts nine seconds and a run about ten minutes. The money keeps moving while we think.
- **Both mistakes hurt.** A missed freeze loses a victim's money. A wrong one blocks an honest person's.
- **Callers can lie.** Everything they write is a claim, also when it is addressed to our AI.

## At a glance

| We chose | Instead of | Because | What it costs us |
| --- | --- | --- | --- |
| Code decides, the model reads and writes | An agent that acts by itself | The same facts always give the same decision, and an officer can check it | More rules to write |
| Points with a threshold | A verdict from the model, or a trained score | We can name every reason, and we have no real cases to train on | The points are our judgement |
| Bank rules prepared before a run | Searching the documents for every message | Faster, cheaper, and checked in advance | A rule that is read wrongly stays wrong until somebody notices |
| One small model | A stronger one for hard cases, and a backup | The hard part is in code. One model means one set of prompts to check | If it is down, messages wait and callers get fixed texts |
| One database as storage and queue | Redis or Kafka | An event and its effect are saved together or not at all, and one thing to recover | Not made for thousands of events a second |
| One image, started as API and worker | Microservices | One deployment, but a crash of one doesn't stop the other | Both are always deployed together |
| Looking again, and waking up for events | Only one of the two | Events are fast, looking again repairs what was lost | Some requests find nothing new |
| Pages ask for news every few seconds | WebSockets | Works again after a restart without extra code | A few seconds of delay |

## Deciding about a theft

### Why points?

Each sign in the story and the bank records adds or takes away points. From 4 points we freeze. The step in the case shows every sign with its points, so an officer can disagree with one of them and not only with the result.

| Rejected | Why |
| --- | --- |
| Ask the model "is this theft?" | It can't be repeated exactly, its reason may be invented afterwards, and the criminal writes part of its input |
| Train a score on data | We have no real cases with known answers. A score from a few invented ones would look exact and mean little |
| Freeze everything that is reported | A false report would be enough to block an innocent person |
| Fixed rules such as "new account: freeze" | One sign is never proof. Students and new customers also have new accounts |

**Limits.** We chose the points by judgement. They were not measured on real thefts. Corrections by officers move a later similar decision by 3 points, but they don't change the table.

### Why two kinds of signs?

A caller controls the story, and only the story. A convincing text could collect 4 points alone. So a freeze also needs a sign from another source, such as the relationship of the two accounts, the flow of the money or the profile of the account. For the same reason, steady shops and agents are never frozen, whatever the points say.

**Limit.** "These two accounts never dealt before" is also true for an honest first payment. A good lie about a first payment to a private person can still succeed. That person has to complain, and then we check the records again.

### Why wait, and not always act at once?

If the points are not enough and the caller has not told us how it happened, we ask and watch the account. That costs about five city minutes, in which the money may leave. Asking is the smaller harm when the signs are weak. If they are strong, we don't wait for the answer.

## Freezing under the rules of five banks

### Why are the rules prepared before a run?

The model reads each bank's documents once and fills in a form: evidence, limits, duration, channel. Code then checks every request against the form.

| Rejected | Why |
| --- | --- |
| Give the model the documents for each freeze | Slower and dearer in the minutes that count, and the answer could differ from case to case |
| Search by similar text | It finds texts that look alike, also old, replaced or foreign ones. Issuer, dates and replacement decide which document counts, and code can compare those exactly |
| Write the five rules into the code | Faster today, but a rule can change during a run, and the code would be wrong |

Code compares the form with the texts: an id, a limit or a duration that isn't written there makes the form unusable. Then we don't freeze at that bank, and try to read the rules again a minute later. If a bank changes a rule during a run, only its rules are read again, for that run. Until the new text is read, we ask that bank for nothing.

**Limit.** A misunderstanding without a wrong number or id is not found.

### Temporary or lasting?

Some banks offer a quick freeze that ends by itself, and a lasting one that needs more evidence.

- We take the way for which we **have the evidence now**. If both are ready, we prefer the one that covers the whole amount, and then the lasting one.
- A temporary freeze buys time. We ask for the missing evidence at once and confirm the freeze when it is there. If it comes too late, we ask the bank to renew it.
- **Only lasting freezes count as saved.** A temporary one ends after we close the case, so our report doesn't call that money recovered.
- If we no longer believe that it was theft, we don't confirm it, and it ends by itself. A lasting freeze doesn't, so we ask the bank to release it.

Rejected: waiting until everything for a lasting freeze is there. By then the money is often gone.

## The language model

We use Claude Haiku 5.5 for reading messages and files, comparing explanations with records, reading bank rules, and writing answers. Every answer has a fixed form, and code checks it. The model has no tools, no keys and no database.

| Rejected | Why |
| --- | --- |
| A stronger model for hard cases | The hard questions, such as where the money went and whether the evidence is enough, are answered by code. A second model would need its own prompts and tests |
| A second provider as a backup | A backup that is rarely used is rarely tested. Instead, messages wait and are tried again, and answers have fixed texts |
| No model at all | Callers mix Bangla, Banglish and English, with mistakes. Word lists fail there |

**Limits.** Three calls at a time is the most that our provider allows. When many messages arrive together, they wait for each other. [`evals/understanding.py`](../backend/evals/understanding.py) checks the product's own prompt with ten invented messages. That finds a broken prompt, but it doesn't measure quality.

## The worker

### Why both looking again and waking up?

A case is a set of saved rows. One function reads them and does what is missing, so it can run at any time and any number of times. An event only wakes the case earlier.

| Rejected | Why |
| --- | --- |
| Only react to events | One lost event would stop a case for ever |
| Only look again every few seconds | The city allows ten requests a second. With twenty open thefts that is soon the bottleneck |
| A saved plan of steps for each case | After a crash, plan and reality can differ. Reading the rows again can't |

An open theft is looked at every two city minutes, and every eight if there is nothing to do. All work stops six city minutes before the end of the run, so that there is always time to confirm the last freezes and close every case.

### Why is every action saved before it is sent?

A bank may receive a request and not answer. If we asked again, the money could be frozen twice. So the action is saved as `UNKNOWN` before it goes out, and we ask the bank for its list of requests before we send it again.

### Why one database as the queue?

An event is marked as done in the same transaction that saves its effect. With a separate queue, a crash between the two would lose an event or handle it twice. We have a few events a second at most, far below what PostgreSQL can do.

**Limit.** There is exactly one worker. Two of them would work on the same cases.

## What each bank sees

The banks share a service, not their customers. We asked for each piece of data: who can't do their job without it?

| Who | Needs | So they see |
| --- | --- | --- |
| The caller's bank | To answer its own customer | Name, message, files and answers of its caller. Accounts at other banks are masked |
| The bank that holds the money | To judge a freeze on its own account | The account, the amount, the reason, the evidence and the document. The caller is only "a customer of" the other bank |
| A bank outside the case | Nothing | A page that says the case doesn't exist, so even its existence stays private |

| Rejected | Why |
| --- | --- |
| Every bank sees everything | Easier to build, but no bank may give its customers' data to a competitor |
| Each bank sees only its own account | Then nobody could understand why a freeze is justified |
| Hide data in the page | Anybody can read what the server sent. So the server masks it |

**Limit.** In free text, we find names, phone numbers and account ids by their form. An unusual spelling of a name can slip through. So quotes of the caller go into a part of each step that only the caller's bank can read.

The full table is in [INTERFACES.md](INTERFACES.md#what-each-bank-sees).

## What we would do next

1. Measure the points on real, closed cases, together with fraud officers.
2. Let an officer confirm the form of a bank's rules before it is used.
3. A second server, and workers that divide the runs between them.
