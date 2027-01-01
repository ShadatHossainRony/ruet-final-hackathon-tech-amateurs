import { Link, useSearchParams } from "react-router";
import { type CaseSummary, useApi, withParams } from "../api";
import { Badge, Loaded, PageTitle } from "../parts";
import { useMe, useRun } from "../session";
import { money, say, time } from "../words";

const FILTERS = [
  ["", "All"],
  ["OPEN", "Working on it"],
  ["WAITING", "Waiting"],
  ["CLOSED", "Closed"],
] as const;

export function Cases() {
  const { run, live } = useRun();
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const cases = useApi<CaseSummary[]>(withParams("/cases", { run: run?.id, status }), live);

  function choose(value: string) {
    setParams((old) => {
      if (value) old.set("status", value);
      else old.delete("status");
      return old;
    });
  }

  return (
    <>
      <PageTitle title="Cases">
        <div className="choices" role="group" aria-label="Show">
          {FILTERS.map(([value, name]) => (
            <button key={value} aria-pressed={status === value} onClick={() => choose(value)}>
              {name}
            </button>
          ))}
        </div>
      </PageTitle>
      <Loaded query={cases} empty="No cases here. A new one appears as soon as a customer reports something.">
        {(list) => (
          <>
            <Totals cases={list} />
            <ul className="cases">
              {list.map((item) => (
                <CaseRow key={item.id} item={item} search={params.has("run") ? `?run=${params.get("run")}` : ""} />
              ))}
            </ul>
          </>
        )}
      </Loaded>
    </>
  );
}

function Totals({ cases }: { cases: CaseSummary[] }) {
  const sum = (pick: (item: CaseSummary) => number | null) =>
    cases.reduce((total, item) => total + (pick(item) ?? 0), 0);
  const thefts = cases.filter((item) => item.kind === "THEFT");
  return (
    <dl className="facts">
      <div>
        <dt>Need a look</dt>
        <dd>{cases.filter((item) => item.attention.length > 0).length}</dd>
      </div>
      <div>
        <dt>Reported stolen</dt>
        <dd>{money(thefts.reduce((total, item) => total + (item.stolen ?? 0), 0))}</dd>
      </div>
      <div>
        <dt>Frozen now</dt>
        <dd className="gold">{money(sum((item) => item.frozen))}</dd>
      </div>
    </dl>
  );
}

function CaseRow({ item, search }: { item: CaseSummary; search: string }) {
  const me = useMe();
  return (
    <li className={item.attention.length ? "urgent" : ""}>
      <Link to={`/cases/${item.id}${search}`}>
        <div className="case-text">
          <div className="badges">
            <b>{item.city_case_id ?? "New"}</b>
            <span>{say(item.kind).text}</span>
            <Badge code={item.outcome ?? item.status} />
            {item.attention.map((reason) => (
              <Badge key={reason} code={reason} />
            ))}
          </div>
          <p>{item.summary ?? "The AI is still reading this case."}</p>
          <p className="soft">
            {time(item.opened_at)}, {me.bank ? item.our_role.map((role) => say(role).text).join(", ") : item.banks.join(", ")}
          </p>
        </div>
        <dl>
          <div>
            <dt>Stolen</dt>
            <dd>{money(item.stolen)}</dd>
          </div>
          <div>
            <dt>Frozen</dt>
            <dd>{money(item.frozen)}</dd>
          </div>
        </dl>
      </Link>
    </li>
  );
}
