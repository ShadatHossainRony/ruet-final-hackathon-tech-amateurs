/** What the codes of the API are called on the pages. */

type Tone = "good" | "bad" | "wait" | "urgent" | "plain";
type Word = { text: string; tone: Tone };

const word = (text: string, tone: Tone = "plain"): Word => ({ text, tone });

const WORDS: Record<string, Word> = {
  // Cases
  THEFT: word("Theft"),
  FREEZE_COMPLAINT: word("Complaint about a freeze"),
  OTHER: word("Other"),
  OPEN: word("Working on it"),
  WAITING: word("Waiting for an answer"),
  WAITS_FOR_CALLER: word("Waiting for the caller"),
  CLOSED: word("Closed"),
  RECOVERED: word("Money secured", "good"),
  PARTIAL: word("Partly secured", "wait"),
  LOST: word("Money lost", "bad"),
  REJECTED: word("Rejected"),
  DUPLICATE: word("Reported twice"),
  RELEASED: word("Released", "good"),
  RELEASE_REFUSED: word("Release refused", "bad"),
  VICTIM: word("Your customer reported it"),
  HOLDER: word("Money came to your bank"),
  // Why a case needs a look
  FREEZE_ENDS_SOON: word("Freeze not permanent yet", "urgent"),
  RULE_CHANGED: word("Rule changed", "urgent"),
  ACTION_FAILED: word("Action failed", "urgent"),
  WORK_FAILED: word("The AI got stuck", "urgent"),
  UNSURE: word("Unsure", "wait"),
  LINKED: word("Linked"),
  // Freezes
  TEMPORARY: word("Temporary", "wait"),
  PERMANENT: word("Permanent", "good"),
  STARTING: word("Starting", "wait"),
  ACTIVE: word("Active", "good"),
  UNDER_REVIEW: word("Under review", "bad"),
  LAPSED: word("Ended by itself", "bad"),
  // Steps
  MESSAGE: word("Message"),
  LOOKUP: word("Looked up"),
  QUESTION: word("Question"),
  ANSWER: word("Answer"),
  DECISION: word("Decision"),
  ACTION: word("Action"),
  RESULT: word("Result"),
  RULE_CHANGE: word("Rule change"),
  REPLY: word("Reply"),
  CLOSE: word("Closed"),
  ERROR: word("Problem", "bad"),
  // Actions
  PLANNED: word("Planned", "wait"),
  STARTED: word("In progress", "wait"),
  DONE: word("Done", "good"),
  FAILED: word("Failed", "bad"),
  UNKNOWN: word("No answer yet", "wait"),
  INVALID: word("Unusable answer", "bad"),
  TIMEOUT: word("Too slow", "bad"),
  // Portal access
  NONE: word("Nobody signed up"),
  PENDING: word("Waits for approval", "wait"),
  APPROVED: word("Approved", "good"),
  SUSPENDED: word("Suspended", "bad"),
  CONNECTED: word("In the run", "good"),
  JOINING: word("Joining the run", "wait"),
  NOT_IN_RUN: word("Not in the run"),
  // What we ask a bank or a caller to do
  WATCH_ACCOUNT: word("Watch an account"),
  ASK_CALLER: word("Ask the caller"),
  SEND_CODE: word("Send a one-time code"),
  REQUEST_FREEZE: word("Ask for a freeze"),
  CONFIRM_FREEZE: word("Make a freeze last"),
  RELEASE_FREEZE: word("Lift a freeze"),
  ESCALATE: word("Ask the duty manager"),
  LIST_REQUESTS: word("Ask which requests arrived"),
  // What we ask a caller for
  TRANSACTION_ID: word("The transaction ID"),
  AMOUNT_AND_TIME: word("The amount and the time"),
  RECIPIENT: word("Who got the money"),
  PAYMENT_PROOF: word("Proof of the payment"),
  ONE_TIME_CODE: word("The one-time code"),
  RECENT_ACTIVITY: word("The latest payments"),
  POLICE_REPORT: word("The police report"),
  HOW_IT_HAPPENED: word("How it happened"),
  SOURCE_OF_MONEY: word("Where the money came from"),
  // Evidence
  TRANSFER: word("Transfer"),
  ACCOUNT: word("Account record"),
  STATEMENT: word("Statement of the caller"),
  FILE: word("File"),
  APPROVAL: word("Approval of the duty manager"),
  CODE: word("One-time code"),
  TRACE: word("Traced transfer"),
  ACCOUNT_CHECK: word("Check of the account"),
  // Why a bank or the city said no
  BASIS_INVALID: word("The rule we named doesn't allow this", "bad"),
  EVIDENCE_MISSING: word("The rule needs more evidence", "bad"),
  POLICE_REPORT_REQUIRED: word("The bank needs a police report first", "bad"),
  OVER_LIMIT: word("The amount is over the limit of the rule", "bad"),
  WRONG_CHANNEL: word("The request must go another way at this hour", "bad"),
  DUPLICATE_REQUEST: word("The bank already has this request", "bad"),
  INSUFFICIENT_BALANCE: word("There is not enough money in the account", "bad"),
  FREEZE_ENDED: word("The freeze had already ended", "bad"),
  BANK_TIMEOUT: word("The bank didn't answer in time", "bad"),
  BANK_UNAVAILABLE: word("The bank can't be reached at the moment", "bad"),
  TRY_AGAIN: word("The bank was busy", "bad"),
  NO_CONNECTION: word("No connection to the city", "bad"),
  NO_ANSWER: word("The city didn't answer", "bad"),
  TRANSFER_NOT_FOUND: word("The bank doesn't know this transfer", "bad"),
  ACCOUNT_NOT_FOUND: word("The bank doesn't know this account", "bad"),
  CASE_CLOSED: word("The case was already closed", "bad"),
  MESSAGE_IN_CASE: word("The message already belongs to a case", "bad"),
  RUN_ENDED: word("The run is over"),
  RUN_NOT_FOUND: word("The city doesn't know this run any more", "bad"),
  WRONG_KEY: word("The city didn't accept our key", "bad"),
  SLOW_DOWN: word("Too many requests at once", "bad"),
  // Events of the city
  ACTION_RESULT: word("Result of an action"),
  RUN_STARTED: word("The run started"),
  BANK_JOINED: word("A bank joined the run"),
  CONNECTION_CHECK: word("Connection check"),
  // What a message is about, and the caller's story
  SPAM: word("Spam"),
  OWN_ACCOUNT: word("Their own account"),
  SOMEONE_ELSES_ACCOUNT: word("Somebody else's account"),
  COURT_ORDER: word("A court order"),
  BANK_INFORMATION: word("A general question"),
  CODE_SHARED: word("Gave a code to somebody"),
  IMPERSONATION: word("Somebody pretended to be a trusted person"),
  PRIZE_OR_JOB: word("A false prize, job or profit"),
  UNKNOWN_PAYMENT: word("A payment that the caller didn't make"),
  SENT_BY_MISTAKE: word("Sent to the wrong account"),
  GOODS_DISPUTE: word("A dispute about goods or services"),
  UNCLEAR: word("Not clear yet"),
  // What we use the AI model for
  triage: word("Understand a message"),
  write_reply: word("Write a reply"),
  read_rule: word("Read the rules of a bank"),
  decide: word("Decide about a case"),
  // Why a call to the AI model failed
  MODEL_INVALID: word("The AI model's answer had the wrong form", "bad"),
  MODEL_TIMEOUT: word("The AI model was too slow", "bad"),
  MODEL_ERROR: word("The AI model couldn't be reached", "bad"),
  REPAIRED: word("Repaired", "good"),
};

/** A code that we don't know still has to be readable. */
export function say(code: string): Word {
  const spaced = code.toLowerCase().replaceAll("_", " ").trim();
  return WORDS[code] ?? word(spaced.charAt(0).toUpperCase() + spaced.slice(1));
}

type CaseState = { status: string; outcome: string | null; attention: string[]; waits_for_caller: boolean };

export const statusOf = (item: CaseState) => (item.waits_for_caller ? "WAITS_FOR_CALLER" : item.status);

/** Something can go wrong if nobody acts. A doubt alone is not urgent. */
export const isUrgent = (item: CaseState) => item.attention.some((reason) => reason !== "UNSURE");

export const BANKS: Record<string, string> = {
  BCB: "Byte City Bank",
  DOEL: "Doel Wallet",
  NEON: "Neon Bank",
  OHB: "Old Harbour Bank",
  SKY: "Skyline Bank",
};

export const bankName = (id: string) => BANKS[id] ?? id;

/** Why something failed. The name of a program error tells an officer nothing. */
export const sayReason = (reason: string) =>
  /^[A-Z][a-z]+[A-Za-z]*$/.test(reason) ? "A problem in our own program" : inPlainWords(reason);

/** Text of the engine, with the names of banks and the words for codes. Not for customers' texts. */
export const inPlainWords = (text: string) =>
  text
    .replace(/\b(BCB|DOEL|NEON|OHB|SKY)\b/g, bankName)
    .replace(/\b[A-Z]+(_[A-Z]+)+\b/g, (code) => say(code).text);

const taka = new Intl.NumberFormat("en-IN");
export const money = (amount: number | null) =>
  amount === null ? "Not known yet" : `${taka.format(amount)} Tk`;

/** The amount that a complaint is about. */
export const disputedMoney = ({ disputed, status }: { disputed: number | null; status: string }) =>
  disputed === null && status === "CLOSED" ? "Not known" : money(disputed);

/** One call costs far less than a cent. */
export const dollars = (amount: string | number) => `$${Number(amount).toFixed(4)}`;

export const unknownCost = (calls: number) => `${calls} ${calls === 1 ? "call" : "calls"} of unknown cost`;

// Byte City lives in Bangladesh time, wherever the officer sits.
const zone = { timeZone: "Asia/Dhaka", hour12: false } as const;
const clock = new Intl.DateTimeFormat("en-GB", { ...zone, hour: "2-digit", minute: "2-digit" });
const day = new Intl.DateTimeFormat("en-GB", { ...zone, day: "numeric", month: "short", year: "numeric" });
export const time = (iso: string) => clock.format(new Date(iso));
export const date = (iso: string) => day.format(new Date(iso));
export const dateAndTime = (iso: string) => `${date(iso)}, ${time(iso)}`;
