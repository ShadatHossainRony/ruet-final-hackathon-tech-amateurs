import { BANKS, say } from "../../words";

const lower = (code: string) => {
  const { text } = say(code);
  return text.charAt(0).toLowerCase() + text.slice(1);
};

/** The engine's sentences can contain codes of the city and short names of banks. */
export function plain(text: string): string {
  return text
    .replace(/(?<![\w-])[A-Z]{2,}(?:_[A-Z]+)+(?![\w-])/g, lower)
    .replace(/(?<=: )[A-Z]{3,}(?=\.?$)/g, lower)
    .replace(/(?<![\w-])(?:BCB|DOEL|NEON|OHB|SKY)(?![\w-])/g, (bank) => BANKS[bank] ?? bank);
}

export const bankName = (bank: string) => BANKS[bank] ?? bank;

export const isCode = (value: unknown): value is string =>
  typeof value === "string" && /^[A-Z]+(_[A-Z\d]+)+$|^[A-Z]{4,}$/.test(value);

/** A reason from the city is either a code or a sentence. */
export const reasonInWords = (reason: string) => (isCode(reason) ? say(reason).text : plain(reason));
