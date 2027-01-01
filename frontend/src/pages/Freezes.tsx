import { useState } from "react";
import { useSearchParams } from "react-router";
import { type Freeze, MOST_ROWS, useApi, withParams } from "../api";
import { DocumentDrawer } from "../DocumentDrawer";
import { Badge, CaseLink, Cell, Choices, Loaded, PageTitle } from "../parts";
import { useMe, useRun } from "../session";
import { bankName, dateAndTime, money, say } from "../words";

const STATES = ["STARTING", "ACTIVE", "UNDER_REVIEW", "LAPSED", "RELEASED"];

export function Freezes() {
  const { run, live } = useRun();
  const me = useMe();
  const [params, setParams] = useSearchParams();
  const state = params.get("state") ?? "";
  const [openRule, setOpenRule] = useState<string | null>(null);
  const freezes = useApi<Freeze[]>(withParams("/freezes", { run: run?.id }), live, true);

  function choose(value: string) {
    setParams((old) => {
      if (value) old.set("state", value);
      else old.delete("state");
      return old;
    });
  }

  return (
    <>
      <PageTitle title="Freezes">
        {me.bank && (
          <p className="soft">On accounts at your bank, and at other banks in cases that involve your bank</p>
        )}
      </PageTitle>
      <Loaded query={freezes} empty="No money was frozen in this run.">
        {(list) => {
          const found = list.filter((freeze) => !state || freeze.status === state);
          const count = (code: string) => list.filter((freeze) => freeze.status === code).length;
          return (
            <>
              <div className="filters">
                <Choices
                  label="Which freezes"
                  chosen={state}
                  choose={choose}
                  options={[
                    ["", "All", list.length],
                    ...STATES.map((code) => [code, say(code).text, count(code)] as const),
                  ]}
                />
              </div>
              {list.length === MOST_ROWS && (
                <p className="soft">Only the {MOST_ROWS} freezes that changed last are shown and counted.</p>
              )}
              {found.length === 0 ? (
                <p className="state" role="status">No freeze is in this state.</p>
              ) : (
                <FreezeTable freezes={found} withRun={run === null} openRule={setOpenRule} />
              )}
            </>
          );
        }}
      </Loaded>
      {openRule && <DocumentDrawer id={openRule} run={run?.id} close={() => setOpenRule(null)} />}
    </>
  );
}

function FreezeTable({ freezes, withRun, openRule }: {
  freezes: Freeze[];
  withRun: boolean;
  openRule: (id: string) => void;
}) {
  return (
    <div className="table">
      <table className="stack">
        <thead>
          <tr>
            <th>Account</th>
            <th className="amount">Amount</th>
            <th>State</th>
            <th>Kind</th>
            <th>Ends</th>
            <th>Rule</th>
            <th>Case</th>
          </tr>
        </thead>
        <tbody>
          {freezes.map((freeze) => (
            <tr key={freeze.id}>
              <Cell name="Account">
                <b>{freeze.account_id}</b>
                <small>{whose(freeze)}</small>
              </Cell>
              <Cell name="Amount" amount>{money(freeze.amount)}</Cell>
              <Cell name="State"><Badge code={freeze.status} /></Cell>
              <Cell name="Kind"><Badge code={freeze.kind} /></Cell>
              <Cell name="Ends"><End freeze={freeze} /></Cell>
              <Cell name="Rule"><Rule rule={freeze.rule} open={openRule} /></Cell>
              <Cell name="Case">
                <CaseLink id={freeze.case_id} name={freeze.city_case_id} />
                {withRun && <small>Run {freeze.run}</small>}
              </Cell>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Rule({ rule, open }: { rule: Freeze["rule"]; open: (id: string) => void }) {
  if (!rule) return "–";
  const { id, title } = rule;
  return id ? <button className="link" onClick={() => open(id)}>{title}</button> : title;
}

function whose({ whose, bank_id }: Freeze): string {
  if (whose === "OUR_ACCOUNT") return "Our account";
  if (whose === "OUR_CUSTOMERS_MONEY") return `Our customer's money, at ${bankName(bank_id)}`;
  if (whose === "SAME_CASE") return `In a case of ours, at ${bankName(bank_id)}`;
  return bankName(bank_id);
}

function End({ freeze }: { freeze: Freeze }) {
  if (!freeze.expires_at) return freeze.kind === "PERMANENT" ? "Doesn't end" : "–";
  return (
    <>
      {dateAndTime(freeze.expires_at)}
      {freeze.minutes_left !== null && (
        <small className={freeze.minutes_left < 15 ? "problem" : undefined}>{timeLeft(freeze.minutes_left)}</small>
      )}
    </>
  );
}

function timeLeft(minutes: number): string {
  if (minutes <= 0) return "Ends now";
  const hours = Math.floor(minutes / 60);
  return `${hours > 0 ? `${hours} h ` : ""}${minutes % 60} min left`;
}
