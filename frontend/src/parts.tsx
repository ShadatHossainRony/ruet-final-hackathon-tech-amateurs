import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";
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
      {error && (
        <p className="banner" role="status">
          No connection to the server. You see the last known state.
        </p>
      )}
      {empty && Array.isArray(data) && data.length === 0 ? <p className="state">{empty}</p> : children(data)}
    </>
  );
}
