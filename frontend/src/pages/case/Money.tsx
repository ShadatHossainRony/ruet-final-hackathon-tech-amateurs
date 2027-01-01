import type { MoneyMap } from "../../api";
import { Panel } from "../../parts";
import { money, time } from "../../words";
import { CARD, type Card, type Exit, type Flow, type Layout, type Line, layOut } from "./mapLayout";
import { bankName } from "./plain";

const EXITS = { CASH: "Taken out as cash", UNKNOWN: "Went out of our sight", ACCOUNT: "Went on" };

export function Money({ map }: { map: MoneyMap }) {
  if (map.moves.length === 0)
    return (
      <Panel title="Where the money went">
        <p className="state">No transfers found yet.</p>
      </Panel>
    );
  return (
    <Panel title="Where the money went">
      <MapDrawing layout={layOut(map)} transfers={map.moves.length} />
      <Legend />
      {map.cashed_out > 0 && (
        <p className="problem">{money(map.cashed_out)} left as cash and can't be frozen.</p>
      )}
      <details className="map-list">
        <summary>All transfers as a list ({map.moves.length})</summary>
        <TransferList map={map} />
      </details>
    </Panel>
  );
}

function MapDrawing({ layout, transfers }: { layout: Layout; transfers: number }) {
  const { width, height, banks, cards, lines } = layout;
  const label = `Map of ${transfers} transfers between ${cards.length} accounts. The list below has the same facts.`;
  return (
    <div className="map" tabIndex={0} role="region" aria-label="Map of the money, can be scrolled sideways">
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label}>
        <defs>
          <marker id="map-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" markerUnits="userSpaceOnUse" orient="auto">
            <path d="M0,0 L10,5 L0,10 z" />
          </marker>
        </defs>
        {banks.map(({ bank, x }) => (
          <g key={bank ?? ""}>
            <rect className="map-bank" x={x - 4} y={0} width={CARD + 8} height={height} rx={10} />
            <text className="map-bank-name" x={x + CARD / 2} y={20} textAnchor="middle">
              {bank ? bankName(bank) : "Bank not known"}
            </text>
          </g>
        ))}
        {lines.map((line) => (
          <path key={line.id} className="map-line" d={line.path} markerEnd="url(#map-arrow)" />
        ))}
        {cards.map((card) => (
          <AccountCard key={card.place.id} card={card} />
        ))}
        {lines.map((line) => (
          <LineLabel key={line.id} line={line} />
        ))}
      </svg>
    </div>
  );
}

function LineLabel({ line }: { line: Line }) {
  const { labelX: x, labelY: y, anchor } = line;
  return (
    <g textAnchor={anchor}>
      <text className="map-amount" x={x} y={y - 6}>{money(line.stolen)}</text>
      <text className="map-time" x={x} y={y + 15}>{when(line)}</text>
    </g>
  );
}

function when({ moves }: Flow): string {
  const first = moves[0];
  if (!first) return "";
  return moves.length === 1 ? time(first.city_at) : `${moves.length} times, ${time(first.city_at)}`;
}

function AccountCard({ card }: { card: Card }) {
  const { place, x, y, height, arrived, sent, exits } = card;
  const bar = CARD - 24;
  const share = arrived > 0 ? Math.min(place.frozen / arrived, 1) : 1;
  return (
    <g className={`map-account${place.frozen > 0 ? " frozen" : ""}${place.is_start ? " start" : ""}`}>
      {exits.map((exit) => (
        <ExitCard key={exit.kind} exit={exit} x={x} />
      ))}
      <rect className="map-card" x={x} y={y} width={CARD} height={height} rx={8} />
      <text className="map-name" x={x + 12} y={y + 22}>{place.account ?? "Unknown"}</text>
      <text className="map-fact" x={x + 12} y={y + 41}>
        {place.is_start ? `${money(sent)} stolen` : `${money(arrived)} arrived`}
      </text>
      {place.frozen > 0 ? (
        <>
          <Lock x={x + 12} y={y + 48} />
          <text className="map-frozen" x={x + 27} y={y + 59}>{money(place.frozen)} frozen</text>
          <rect className="map-track" x={x + 12} y={y + 66} width={bar} height={7} rx={3.5} />
          <rect className="map-gold" x={x + 12} y={y + 66} width={Math.max(bar * share, 7)} height={7} rx={3.5} />
        </>
      ) : (
        <text className="map-time" x={x + 12} y={y + 60}>
          {place.is_start ? "The money started here" : "Nothing frozen"}
        </text>
      )}
    </g>
  );
}

function Lock({ x, y }: { x: number; y: number }) {
  return (
    <g transform={`translate(${x} ${y})`} className="map-lock">
      <path d="M2.5,5 V3.5 a2.5,2.5 0 0 1 5,0 V5" />
      <rect x={0.5} y={5} width={9} height={7} rx={1.5} />
    </g>
  );
}

function ExitCard({ exit, x }: { exit: Exit; x: number }) {
  const middle = x + CARD / 2;
  return (
    <g>
      <path className="map-line" d={`M${middle},${exit.y} V${exit.y + 20}`} markerEnd="url(#map-arrow)" />
      <rect className="map-exit" x={x} y={exit.y + 22} width={CARD} height={44} rx={8} />
      <text className="map-fact" x={middle} y={exit.y + 40} textAnchor="middle">{EXITS[exit.kind]}</text>
      <text className="map-time" x={middle} y={exit.y + 57} textAnchor="middle">
        {money(exit.stolen)}, {when(exit)}
      </text>
    </g>
  );
}

function Legend() {
  return (
    <ul className="map-legend" aria-label="What the drawing means">
      <li><i className="start" /> Where the money was stolen</li>
      <li><i className="reached" /> Account that it reached</li>
      <li><i className="frozen" /> With frozen money. The gold bar is the frozen part</li>
      <li><i className="exit" /> Left the banks, can't be frozen</li>
    </ul>
  );
}

function TransferList({ map }: { map: MoneyMap }) {
  const places = new Map(map.places.map((place) => [place.id, place]));
  const name = (id: number) => {
    const place = places.get(id);
    if (!place || place.kind !== "ACCOUNT") return EXITS[place?.kind ?? "UNKNOWN"];
    return `${place.account}${place.bank ? `, ${bankName(place.bank)}` : ""}`;
  };
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            <th scope="col">Time</th>
            <th scope="col">From</th>
            <th scope="col">To</th>
            <th scope="col" className="amount">Stolen money</th>
            <th scope="col">Transfer</th>
          </tr>
        </thead>
        <tbody>
          {map.moves.map((move) => (
            <tr key={`${move.ref} ${move.to_place}`} id={`move-${move.ref}`}>
              <td><time dateTime={move.city_at}>{time(move.city_at)}</time></td>
              <td>{name(move.from_place)}</td>
              <td>{name(move.to_place)}</td>
              <td className="amount">
                {money(move.stolen)}
                {move.stolen !== move.amount && <small>of {money(move.amount)}</small>}
              </td>
              <td>{move.ref}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
