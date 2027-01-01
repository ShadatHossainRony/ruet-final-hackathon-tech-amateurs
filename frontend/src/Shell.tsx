import { NavLink, Outlet, useSearchParams } from "react-router";
import { Loaded } from "./parts";
import { RunContext, useMe, useRuns, useSignOut } from "./session";
import { dateAndTime } from "./words";

const PAGES = [
  ["/cases", "Cases"],
  ["/freezes", "Freezes"],
  ["/messages", "Messages without a case"],
  ["/documents", "Bank documents"],
] as const;
const FOR_ADMINS = [
  ["/activity", "Activity"],
  ["/costs", "Costs"],
  ["/banks", "Banks and people"],
] as const;
const FOR_OFFICERS = [["/notices", "Notices"]] as const;

export function Shell() {
  const me = useMe();
  const signOut = useSignOut();
  const runs = useRuns();
  const [params, setParams] = useSearchParams();
  const pages = [...PAGES, ...(me.role === "ADMIN" ? FOR_ADMINS : FOR_OFFICERS)];
  // The chosen run stays chosen on the next page.
  const search = params.has("run") ? `?run=${params.get("run")}` : "";

  return (
    <div className="shell">
      <nav aria-label="Pages">
        <div className="brand">
          <img src="/icon.svg" alt="" width="30" height="30" />
          <div>
            <b>Golden Hour</b>
            <span>{me.bank?.name ?? "All banks"}</span>
          </div>
        </div>
        {pages.map(([path, name]) => (
          <NavLink key={path} to={path + search}>
            {name}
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
        <Loaded query={runs}>
          {(list) => {
            const chosen = params.get("run");
            const run = chosen === "all" ? null : (list.find((r) => r.id === chosen) ?? list[0] ?? null);
            const live = list.some((r) => r.status !== "ENDED");
            return (
              <RunContext value={{ run, runs: list, live }}>
                {list.length > 0 && (
                  <div className="run-bar">
                    <label>
                      Run{" "}
                      <select
                        value={run?.id ?? "all"}
                        onChange={(event) => setParams({ run: event.target.value })}
                      >
                        {list.map((r) => (
                          <option key={r.id} value={r.id}>
                            {r.name}, {dateAndTime(r.created_at)} ({r.cases} {r.cases === 1 ? "case" : "cases"})
                          </option>
                        ))}
                        <option value="all">All runs</option>
                      </select>
                    </label>
                    {live && <span className="live">Live, updates by itself</span>}
                  </div>
                )}
                <Outlet />
              </RunContext>
            );
          }}
        </Loaded>
      </main>
    </div>
  );
}
