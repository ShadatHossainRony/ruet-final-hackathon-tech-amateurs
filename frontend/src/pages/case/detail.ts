import type { Step } from "../../api";
import { money, say } from "../../words";
import { isCode, plain } from "./plain";

type Detail = Record<string, unknown>;

/** Shown elsewhere on the page, or only useful for the engine. */
const LEFT_OUT = new Set(["decision", "points", "info", "freeze_id", "comparison", "unsure_about"]);

const NAMES: Record<string, string> = {
  message_id: "Message",
  text: "Their words",
  intent: "Kind of message",
  about: "Concerns",
  story: "How it happened",
  amount_taka: "Amount",
  transfer_ids: "Transfers named",
  account_ids: "Accounts named",
  lasts_minutes: "Lasts",
};

const LANGUAGES: Record<string, string> = {
  bn: "Bangla",
  banglish: "Bangla in Latin letters",
  en: "English",
  mixed: "Bangla and English",
};

const VALUES: Record<string, (value: unknown) => string> = {
  text: String,
  language: (value) => LANGUAGES[String(value)] ?? String(value),
  amount_taka: (value) => money(Number(value)),
  balance: (value) => money(Number(value)),
  lasts_minutes: (value) => `${value} minutes`,
};

/** A yes or no is only worth a line if it is the unusual one. */
const SENTENCES: Record<string, { when: boolean; text: string }> = {
  read_by_model: { when: false, text: "The AI could not read this text." },
  contradicts_itself: { when: true, text: "This doesn't fit what the caller wrote before." },
  gives_orders_to_the_system: { when: true, text: "The text tries to give orders to our system." },
};

const understood = (detail: Step["detail"]) => (detail?.understood ?? {}) as Detail;

export function readDetail(detail: Detail): { rows: [name: string, value: string][]; sentences: string[] } {
  const { understood: _, ...rest } = detail;
  const all = Object.entries({ ...rest, ...understood(detail) });
  return {
    rows: all
      .filter(([name, value]) => !LEFT_OUT.has(name) && !(name in SENTENCES) && !isEmpty(value))
      .map(([name, value]) => [NAMES[name] ?? say(name).text, (VALUES[name] ?? inWords)(value)]),
    sentences: Object.entries(SENTENCES)
      .filter(([name, { when }]) => all.some(([known, value]) => known === name && value === when))
      .map(([, { text }]) => text),
  };
}

/** What the AI was unsure about. Its own words about a message are only for the caller's bank. */
export function doubtOf({ uncertainty, detail }: Step): string | null {
  const own = understood(detail).unsure_about;
  const more = typeof own === "string" && !uncertainty?.includes(own) ? own : "";
  return [uncertainty && plain(uncertainty), more].filter(Boolean).join(" ") || null;
}

/** How a customer's explanation fits the records. Only for those who may read the explanation. */
export const comparisonOf = ({ detail, reason }: Step): string | null => {
  const text = detail?.comparison;
  return typeof text === "string" && text && !reason?.includes(text) ? text : null;
};

const isEmpty = (value: unknown) =>
  value === null ||
  value === "" ||
  value === "NONE" ||
  (Array.isArray(value) && value.length === 0);

/** The engine decides what a detail contains, so this must work for any value. */
function inWords(value: unknown): string {
  if (isCode(value)) return say(value).text;
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString("en-US");
  if (Array.isArray(value)) return value.map(inWords).join(", ");
  if (typeof value === "object" && value !== null)
    return Object.entries(value)
      .filter(([, part]) => !isEmpty(part))
      .map(([name, part]) => `${say(name).text}: ${inWords(part)}`)
      .join("\n");
  return String(value); // may be a customer's own words, so it stays as it is
}
