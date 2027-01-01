import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { type CaseSummary, MOST_ROWS, useApi, withParams } from "../api";
import { Badge, Choices, Fact, Loaded, PageTitle } from "../parts";
import { useMe, useRun, useRunSearch } from "../session";
import {
  BANKS,
  bankName,
  disputedMoney,
  dollars,
  inPlainWords,
  isUrgent,
  money,
  say,
  statusOf,
  time,
  unknownCost,
} from "../words";

const FILTERS: [value: string, name: string, belongs: (item: CaseSummary) => boolean][] = [
  ["", "All", () => true],
  ["urgent", "Urgent", isUrgent],
  ["unsure", "Unsure", (item) => item.attention.includes("UNSURE")],
  ["look", "Urgent or unsure", (item) => item.attention.length > 0],
  ["working", "Working", (item) => item.status !== "CLOSED"],
  ["closed", "Closed", (item) => item.status === "CLOSED"],
];

/** Everything that a person can see in a row, and so may look for. */
const searchText = (item: CaseSummary) =>
  [
    item.city_case_id,
    item.summary,
    say(item.kind).text,
    say(item.outcome ?? statusOf(item)).text,
    ...item.banks.flatMap((bank) => [bank, bankName(bank)]),
  ]
    .join(" ")
    .toLowerCase();

export function Cases() {
  const { run, live } = useRun();
  const me = useMe();
  const [params, setParams] = useSearchParams();
  const [words, setWords] = useState("");
  const show = params.get("show") ?? "";
  const bank = me.bank ? "" : (params.get("bank") ?? "");
  const cases = useApi<CaseSummary[]>(withParams("/cases", { run: run?.id }), live, true);

  function choose(name: string, value: string) {
    setParams((old) => {
      if (value) old.set(name, value);
      else old.delete(name);
      return old;
    });
  }

  const belongs = FILTERS.find(([value]) => value === show)?.[2] ?? (() => true);
  const wanted = words.toLowerCase().split(/\s+/).filter(Boolean);
  const atBank = (cases.data ?? []).filter((item) => !bank || item.banks.includes(bank));
  const found = atBank.filter(
    (item) => belongs(item) && wanted.every((word) => searchText(item).includes(word)),
  );

  return (
    <>
      <PageTitle title="Cases" />
      <Loaded
        query={cases}
        empty="No cases here. A new one appears as soon as a customer reports something."
      >
        {(list) => (
          <>
            <Totals cases={list} />
            <div className="filters">
              <Choices
                label="Which cases"
                chosen={show}
                choose={(value) => choose("show", value)}
                options={FILTERS.map(([value, name, test]) => [value, name, atBank.filter(test).length])}
              />
              {!me.bank && (
                <label>
                  Bank{" "}
                  <select value={bank} onChange={(event) => choose("bank", event.target.value)}>
                    <option value="">All banks</option>
                    {Object.entries(BANKS).map(([id, name]) => (
                      <option key={id} value={id}>{name}</option>
                    ))}
                  </select>
                </label>
              )}
              <label className="search">
                Search <input type="search" value={words} onChange={(event) => setWords(event.target.value)} />
              </label>
            </div>
            {list.length === MOST_ROWS && (
              <p className="soft">Only {MOST_ROWS} cases are shown and counted, the urgent ones first.</p>
            )}
            {found.length === 0 && <p className="state" role="status">No case fits this choice.</p>}
            <ul className="cases">
              {found.map((item) => (
                <CaseRow key={item.id} item={item} withRun={run === null} />
              ))}
            </ul>
          </>
        )}
      </Loaded>
    </>
  );
}

/** About all cases of the run, whatever is filtered. */
function Totals({ cases }: { cases: CaseSummary[] }) {
  const sum = (list: CaseSummary[], pick: (item: CaseSummary) => number | null) =>
    list.reduce((total, item) => total + (pick(item) ?? 0), 0);
  // The money of a case that was reported twice already counts in the other case.
  const thefts = cases.filter((item) => item.kind === "THEFT" && item.outcome !== "DUPLICATE");
  return (
    <dl className="facts">
      <Fact name="Urgent" value={cases.filter(isUrgent).length} />
      <Fact name="Reported stolen" value={money(sum(thefts, (item) => item.stolen))} />
      <Fact name="Frozen now" value={money(sum(cases, (item) => item.frozen))} gold />
      <Fact name="Cost of the AI" value={dollars(sum(cases, (item) => Number(item.cost_usd)))} />
    </dl>
  );
}

function CaseRow({ item, withRun }: { item: CaseSummary; withRun: boolean }) {
  const me = useMe();
  const search = useRunSearch();
  const others = item.banks.filter((bank) => bank !== me.bank?.id).map(bankName).join(", ");
  const about = [
    time(item.opened_at),
    withRun && `run ${item.run}`,
    ...item.our_role.map((role) => say(role).text),
    me.bank && others ? `with ${others}` : others,
  ];
  return (
    <li className={isUrgent(item) ? "urgent" : item.attention.length ? "unsure" : ""}>
      <Link to={`/cases/${item.id}${search}`}>
        <div className="case-text">
          <div className="badges">
            <b>{item.city_case_id ?? "New"}</b>
            <span>{say(item.kind).text}</span>
            <Badge code={item.outcome ?? statusOf(item)} />
            {item.attention.map((reason) => (
              <Badge key={reason} code={reason} />
            ))}
            {item.linked_cases > 0 && (
              <span className="badge" title="They share an account">
                Linked with {item.linked_cases} {item.linked_cases === 1 ? "case" : "cases"}
              </span>
            )}
          </div>
          <p>{item.summary ? inPlainWords(item.summary) : "The AI is still reading this case."}</p>
          <p className="soft">{about.filter(Boolean).join(", ")}</p>
        </div>
        <dl>
          {item.kind === "THEFT" && (
            <div>
              <dt>Stolen</dt>
              <dd>{money(item.stolen)}</dd>
            </div>
          )}
          {item.kind === "FREEZE_COMPLAINT" ? (
            <div>
              <dt>Disputed freeze</dt>
              <dd>{disputedMoney(item)}</dd>
            </div>
          ) : (
            <div>
              <dt>Frozen</dt>
              <dd>{money(item.frozen)}</dd>
            </div>
          )}
          <div>
            <dt>AI cost</dt>
            <dd>
              {dollars(item.cost_usd)}
              {item.calls_of_unknown_cost > 0 && <small>{unknownCost(item.calls_of_unknown_cost)}</small>}
            </dd>
          </div>
        </dl>
      </Link>
    </li>
  );
}
