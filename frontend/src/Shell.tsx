import { NavLink, Outlet, useSearchParams } from "react-router";
import { ApiError, type BankStatus, type Health, type Run, useApi } from "./api";
import { DownContext, Loaded } from "./parts";
import { RunContext, useMe, useRunSearch, useRuns, useSignOut } from "./session";
import { dateAndTime } from "./words";

const FOR_ADMINS = [
  ["/activity", "Activity"],
  ["/cases", "Cases"],
  ["/freezes", "Freezes"],
  ["/messages", "Messages without a case"],
  ["/costs", "Costs"],
  ["/banks", "Banks and people"],
  ["/documents", "Bank documents"],
] as const;
const FOR_OFFICERS = [
  ["/cases", "Cases"],
  ["/freezes", "Freezes"],
  ["/messages", "Messages without a case"],
  ["/notices", "Notices"],
  ["/documents", "Bank documents"],
] as const;

export function Shell() {
  const me = useMe();
  const signOut = useSignOut();
  const runs = useRuns();
  const problem = useProblem();
  const [params, setParams] = useSearchParams();
  const search = useRunSearch();
  const isAdmin = me.role === "ADMIN";

  function chooseRun(id: string) {
    setParams((old) => {
      old.set("run", id);
      return old;
    });
  }

  return (
    <DownContext value={problem?.isDown ?? false}>
      <div className="shell">
        <nav aria-label="Pages">
          <div className="brand">
            <img src="/icon.svg" alt="" width="30" height="30" />
            <div>
              <b>Golden Hour</b>
              <span>{me.bank?.name ?? "All banks"}</span>
            </div>
          </div>
          {(isAdmin ? FOR_ADMINS : FOR_OFFICERS).map(([path, name]) => (
            <NavLink key={path} to={path + search}>
              {name}
              {path === "/banks" && <WaitingSignUps />}
            </NavLink>
          ))}
          <div className="person">
            <span>{me.name}</span>
            <button className="link" onClick={signOut}>
              Sign out
            </button>
          </div>
        </nav>
        <main>
          <div role="alert">{problem && <p className="banner bad">{problem.text}</p>}</div>
          <Loaded query={runs}>
            {(list) => {
              const chosen = params.get("run");
              const run = chosen === "all" ? null : (list.find((r) => r.id === chosen) ?? list[0] ?? null);
              const live = list.some((r) => r.status !== "ENDED");
              return (
                <RunContext value={{ run, runs: list, live }}>
                  {list.length > 0 && <RunBar run={run} runs={list} live={live && !problem?.isDown} choose={chooseRun} />}
                  <Outlet />
                </RunContext>
              );
            }}
          </Loaded>
        </main>
      </div>
    </DownContext>
  );
}

function RunBar({ run, runs, live, choose }: {
  run: Run | null;
  runs: Run[];
  live: boolean;
  choose: (id: string) => void;
}) {
  return (
    <div className="run-bar">
      <label>
        Run{" "}
        <select value={run?.id ?? "all"} onChange={(event) => choose(event.target.value)}>
          {runs.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}, {dateAndTime(r.created_at)} ({r.cases} {r.cases === 1 ? "case" : "cases"})
            </option>
          ))}
          <option value="all">All runs</option>
        </select>
      </label>
      {live && <span className="live">Live, updates by itself</span>}
    </div>
  );
}

/** How many people wait for an admin. */
function WaitingSignUps() {
  const banks = useApi<BankStatus[]>("/admin/banks", true);
  const officers = banks.data?.flatMap((bank) => bank.officers) ?? [];
  const waiting = officers.filter((officer) => officer.status === "PENDING").length;
  if (waiting === 0) return null;
  return (
    <span className="waiting-count">
      {waiting}
      <span className="only-read"> waiting</span>
    </span>
  );
}

/** What is wrong with the whole system, in words. */
function useProblem(): { text: string; isDown: boolean } | null {
  const { data, error } = useApi<Health>("/health", true);
  if (error instanceof ApiError && error.status === 503)
    return { isDown: true, text: "The database is down. You see the last known state, and no changes are saved." };
  if (error) return { isDown: true, text: "No connection to the server. You see the last known state." };
  if (data?.worker === "late")
    return { isDown: false, text: "The AI has stopped for the moment. New messages wait until it is back." };
  if (data?.worker === "unknown")
    return { isDown: false, text: "The AI has not been started yet. New messages wait for it." };
  return null;
}
