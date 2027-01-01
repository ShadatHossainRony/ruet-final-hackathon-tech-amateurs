import type { UseQueryResult } from "@tanstack/react-query";
import { type ReactNode, createContext, useContext, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { useRunSearch } from "./session";
import { say } from "./words";

export function Badge({ code }: { code: string }) {
  const { text, tone } = say(code);
  return <span className={`badge ${tone}`}>{text}</span>;
}

export function Panel({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="panel">
      <header>
        <h2>{title}</h2>
        {note && <span className="soft">{note}</span>}
      </header>
      {children}
    </section>
  );
}

export function PageTitle({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="page-title">
      <h1>{title}</h1>
      {children}
    </div>
  );
}

export function Fact({ name, value, gold }: { name: string; value: string | number; gold?: boolean }) {
  return (
    <div>
      <dt>{name}</dt>
      <dd className={gold ? "gold" : undefined}>{value}</dd>
    </div>
  );
}

/** A cell that shows its own heading on a small screen, where the table has no columns. */
export function Cell({ name, amount, children }: { name: string; amount?: boolean; children: ReactNode }) {
  return (
    <td data-name={name} className={amount ? "amount" : undefined}>
      <div>{children}</div>
    </td>
  );
}

export function CaseLink({ id, name }: { id: string | null; name: string | null }) {
  const search = useRunSearch();
  return id ? <Link to={`/cases/${id}${search}`}>{name ?? "New case"}</Link> : "–";
}

/** Buttons of which one is chosen. A third value is the number of things behind it. */
export function Choices({ label, options, chosen, choose }: {
  label: string;
  options: readonly (readonly [value: string, name: string, count?: number])[];
  chosen: string;
  choose: (value: string) => void;
}) {
  return (
    <div className="choices" role="group" aria-label={label}>
      {options.map(([value, name, count]) => (
        <button key={value} aria-pressed={chosen === value} onClick={() => choose(value)}>
          {name}
          {count !== undefined && <span className="number"> {count}</span>}
        </button>
      ))}
    </div>
  );
}

/** A button that asks again before it does something. `target` tells screen readers what it is for. */
export function AskFirst({ name, target, question, busy, act }: {
  name: string;
  target: string;
  question: string;
  busy: boolean;
  act: () => void;
}) {
  const [asking, setAsking] = useState(false);
  const wasAsking = useRef(false);
  const start = useRef<HTMLButtonElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (asking) cancel.current?.focus();
    else if (wasAsking.current) start.current?.focus();
    wasAsking.current = asking;
  }, [asking]);

  if (!asking) {
    return (
      <button ref={start} disabled={busy} aria-label={`${name} ${target}`} onClick={() => setAsking(true)}>
        {name}
      </button>
    );
  }
  return (
    <div
      className="ask"
      role="group"
      aria-label={`${name} ${target}?`}
      onKeyDown={(event) => event.key === "Escape" && setAsking(false)}
    >
      <p>{question}</p>
      <button
        className="danger"
        disabled={busy}
        aria-label={`Yes, ${name.toLowerCase()} ${target}`}
        onClick={() => {
          setAsking(false);
          act();
        }}
      >
        Yes, {name.toLowerCase()}
      </button>
      <button ref={cancel} onClick={() => setAsking(false)}>Cancel</button>
    </div>
  );
}

/** True while the frame already tells that the server or the database is down. */
export const DownContext = createContext(false);

/** Shows the data, or why there is none. Old data stays visible when a refresh fails. */
export function Loaded<T>({
  query,
  empty,
  children,
}: {
  query: UseQueryResult<T>;
  empty?: string;
  children: (data: T) => ReactNode;
}) {
  const isDown = useContext(DownContext);
  const { data, error, isPending, refetch } = query;
  if (data === undefined) {
    if (isPending) return <p className="state" role="status">Loading…</p>;
    return (
      <div className="state bad" role="alert">
        <p>{error?.message ?? "This could not be loaded."}</p>
        <button onClick={() => refetch()}>Try again</button>
      </div>
    );
  }
  return (
    <>
      {error && !isDown && (
        <p className="banner" role="status">
          This could not be refreshed. You see the last known state.
        </p>
      )}
      {empty && Array.isArray(data) && data.length === 0 ? <p className="state">{empty}</p> : children(data)}
    </>
  );
}
