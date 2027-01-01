import type { MoneyMap, Move, Place } from "../../api";

/*
 * One column for each bank, in the order the money went. An account stands in the row of the
 * account that paid it, if the way there is free. Otherwise it gets a row further down. So lines
 * run only between the columns, between the rows, or on a free way, and never through an account.
 */

export const CARD = 160;
const GAP = 124;
const ROW_GAP = 34;
const CARD_HEIGHT = 82;
const EXIT_HEIGHT = 68;
const PORT = 36; // from one arriving line to the next, with room for its two labels
const HEADER = 34;
const EDGE = 4;

export type Flow = { stolen: number; amount: number; moves: Move[] };
export type Card = { place: Place; x: number; y: number; height: number; arrived: number; sent: number; exits: Exit[] };
export type Exit = Flow & { kind: Place["kind"]; y: number };
export type Line = Flow & { path: string; labelX: number; labelY: number; anchor: "start" | "end"; id: string };
export type Layout = { width: number; height: number; banks: { bank: string | null; x: number }[]; cards: Card[]; lines: Line[] };

type Link = Flow & { from: number; to: number };
type Spot = { row: number; column: number; payer?: number };

export function layOut(map: MoneyMap): Layout {
  const payers = new Set(map.moves.map((move) => move.from_place));
  const accounts = map.places.filter((place) => place.kind === "ACCOUNT" || payers.has(place.id));
  const isAccount = new Set(accounts.map((place) => place.id));
  const banks = [...new Set(accounts.map((place) => place.bank))];
  const all = group(map.moves);
  const links = all.filter((link) => isAccount.has(link.to) && link.from !== link.to);
  const spots = place(accounts, links, banks);
  const x = (column: number) => EDGE + column * (CARD + GAP);

  const comesFromRight = (link: Link) => spotOf(spots, link.to).column <= spotOf(spots, link.from).column;
  const arriving = (id: number, right: boolean) =>
    links
      .filter((link) => link.to === id && comesFromRight(link) === right)
      .sort((a, b) => spotOf(spots, a.from).row - spotOf(spots, b.from).row);

  // The others make a detour between the rows.
  const isStraight = (link: Link) => {
    const [start, end] = [spotOf(spots, link.from), spotOf(spots, link.to)];
    const isNext = end.column === start.column || end.column === start.column + 1;
    return isNext || (!comesFromRight(link) && end.payer === link.from);
  };
  const hasDetourOnTop = links.some((link) => !isStraight(link) && spotOf(spots, link.to).row === 0);
  const header = HEADER + (hasDetourOnTop ? ROW_GAP : 0);

  const kinds = new Map(map.places.map((place) => [place.id, place.kind]));
  const heightOf = (id: number) => {
    const left = arriving(id, false).length;
    const right = arriving(id, true).length;
    return Math.max(CARD_HEIGHT, 12 + left * PORT, right && 48 + right * PORT);
  };
  const exitsOf = (id: number) => all.filter((link) => link.from === id && !isAccount.has(link.to));

  const rowHeights: number[] = [];
  for (const { id } of accounts) {
    const { row } = spotOf(spots, id);
    const height = heightOf(id) + exitsOf(id).length * EXIT_HEIGHT;
    rowHeights[row] = Math.max(rowHeights[row] ?? 0, height);
  }
  const tops = rowHeights.map((_, row) =>
    rowHeights.slice(0, row).reduce((sum, height) => sum + height + ROW_GAP, header),
  );

  const cards = accounts.map((account): Card => {
    const { row, column } = spotOf(spots, account.id);
    const height = heightOf(account.id);
    const y = tops[row] ?? header;
    return {
      place: account,
      x: x(column),
      y,
      height,
      arrived: sum(links.filter((link) => link.to === account.id)),
      sent: sum(all.filter((link) => link.from === account.id)),
      exits: exitsOf(account.id).map((link, index) => ({
        ...link,
        kind: kinds.get(link.to) ?? "UNKNOWN",
        y: y + height + index * EXIT_HEIGHT,
      })),
    };
  });
  const cardOf = new Map(cards.map((card) => [card.place.id, card]));

  const lines = links.flatMap((link): Line[] => {
    const from = cardOf.get(link.from);
    const to = cardOf.get(link.to);
    if (!from || !to) return [];
    const start = spotOf(spots, link.from);
    const right = comesFromRight(link);
    const port = arriving(link.to, right).indexOf(link);
    const y = to.y + (right ? 66 : 24) + port * PORT;
    const shift = (start.row % 3) * 8;
    const lane = from.x + CARD + 10 + shift; // next to the payer
    const channel = to.y - 10 - shift; // above the receiver
    const enter = right ? to.x + CARD + 10 + shift : to.x - GAP + 10 + shift;
    const points: Point[] = [[from.x + CARD, from.y + 24], [lane, from.y + 24]];
    if (isStraight(link)) points.push([lane, y]);
    else points.push([lane, channel], [enter, channel], [enter, y]);
    points.push([right ? to.x + CARD + 2 : to.x - 2, y]);
    return [
      {
        ...link,
        id: `${link.from} ${link.to}`,
        path: rounded(points),
        labelX: right ? to.x + CARD + 40 : to.x - 12,
        labelY: y,
        anchor: right ? "start" : "end",
      },
    ];
  });

  const needsRightSide = links.some((link) => comesFromRight(link) && spotOf(spots, link.to).column === banks.length - 1);
  return {
    width: x(banks.length - 1) + CARD + EDGE + (needsRightSide ? GAP : 0),
    height: tops.reduce((bottom, top, row) => Math.max(bottom, top + (rowHeights[row] ?? 0)), header) + EDGE,
    banks: banks.map((bank, column) => ({ bank, x: x(column) })),
    cards,
    lines,
  };
}

/** Several transfers between the same two accounts are one line. */
function group(moves: Move[]): Link[] {
  const links = new Map<string, Link>();
  for (const move of moves) {
    const key = `${move.from_place} ${move.to_place}`;
    const link = links.get(key) ?? { from: move.from_place, to: move.to_place, stolen: 0, amount: 0, moves: [] };
    link.stolen += move.stolen;
    link.amount += move.amount;
    link.moves.push(move);
    links.set(key, link);
  }
  return [...links.values()];
}

function place(accounts: Place[], links: Link[], banks: (string | null)[]): Map<number, Spot> {
  const spots = new Map<number, Spot>();
  const taken = new Set<string>();
  let rows = 0;
  for (const account of accounts) {
    const column = banks.indexOf(account.bank);
    const payer = links.find((link) => link.to === account.id && spots.has(link.from))?.from;
    const start = payer === undefined ? undefined : spots.get(payer);
    const isForward = start !== undefined && column > start.column;
    const first = isForward ? start.column + 1 : column;
    const cells = (row: number) => Array.from({ length: column - first + 1 }, (_, index) => `${row} ${first + index}`);
    let row = start ? start.row + (isForward ? 0 : 1) : rows;
    while (cells(row).some((cell) => taken.has(cell))) row += 1;
    cells(row).forEach((cell) => taken.add(cell));
    spots.set(account.id, { row, column, payer });
    rows = Math.max(rows, row + 1);
  }
  return spots;
}

const spotOf = (spots: Map<number, Spot>, id: number): Spot => spots.get(id) ?? { row: 0, column: 0 };
const sum = (links: Link[]) => links.reduce((total, link) => total + link.stolen, 0);

type Point = [number, number];

/** A line through the points, with soft corners. */
function rounded(points: Point[]): string {
  const [first, ...rest] = points.filter((point, index) => {
    const before = points[index - 1];
    return !before || before[0] !== point[0] || before[1] !== point[1];
  });
  if (!first) return "";
  let path = `M${first[0]},${first[1]}`;
  let previous = first;
  rest.forEach((point, index) => {
    const next = rest[index + 1];
    if (next) {
      const a = towards(point, previous);
      const b = towards(point, next);
      path += ` L${a[0]},${a[1]} Q${point[0]},${point[1]} ${b[0]},${b[1]}`;
    } else {
      path += ` L${point[0]},${point[1]}`;
    }
    previous = point;
  });
  return path;
}

/** Up to 7 pixels from one point in the direction of another. */
function towards(from: Point, to: Point): Point {
  const [dx, dy] = [to[0] - from[0], to[1] - from[1]];
  const length = Math.hypot(dx, dy) || 1;
  const step = Math.min(7, length / 2);
  return [from[0] + (dx / length) * step, from[1] + (dy / length) * step];
}
