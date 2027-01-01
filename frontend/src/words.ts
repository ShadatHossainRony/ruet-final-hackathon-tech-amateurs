/** What the codes of the API are called on the pages. */

type Tone = "good" | "bad" | "wait" | "plain";
type Word = { text: string; tone: Tone };

const word = (text: string, tone: Tone = "plain"): Word => ({ text, tone });

const WORDS: Record<string, Word> = {
  // Cases
  THEFT: word("Theft"),
  FREEZE_COMPLAINT: word("Complaint about a freeze"),
  OTHER: word("Other"),
  OPEN: word("Working on it", "wait"),
  WAITING: word("Waiting for an answer", "wait"),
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
  FREEZE_ENDS_SOON: word("Temporary freeze", "wait"),
  RULE_CHANGED: word("Rule changed", "bad"),
  ACTION_FAILED: word("Action failed", "bad"),
  UNSURE: word("Unsure", "wait"),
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
};

/** A code that we don't know still has to be readable. */
export function say(code: string): Word {
  const spaced = code.toLowerCase().replaceAll("_", " ");
  return WORDS[code] ?? word(spaced.charAt(0).toUpperCase() + spaced.slice(1));
}

export const BANKS: Record<string, string> = {
  BCB: "Byte City Bank",
  DOEL: "Doel Wallet",
  NEON: "Neon Bank",
  OHB: "Old Harbour Bank",
  SKY: "Skyline Bank",
};

const taka = new Intl.NumberFormat("en-IN");
export const money = (amount: number | null) =>
  amount === null ? "Not known yet" : `${taka.format(amount)} Tk`;

/** One call costs far less than a cent. */
export const dollars = (amount: string | number) => `$${Number(amount).toFixed(4)}`;

// Byte City lives in Bangladesh time, wherever the officer sits.
const zone = { timeZone: "Asia/Dhaka", hour12: false } as const;
const clock = new Intl.DateTimeFormat("en-GB", { ...zone, hour: "2-digit", minute: "2-digit" });
const day = new Intl.DateTimeFormat("en-GB", { ...zone, day: "numeric", month: "short", year: "numeric" });
export const time = (iso: string) => clock.format(new Date(iso));
export const date = (iso: string) => day.format(new Date(iso));
export const dateAndTime = (iso: string) => `${date(iso)}, ${time(iso)}`;
