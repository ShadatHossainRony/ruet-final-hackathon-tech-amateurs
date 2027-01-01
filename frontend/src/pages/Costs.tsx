import { useState } from "react";
import { type CostReport, useApi, withParams } from "../api";
import { CaseLink, Fact, Loaded, PageTitle, Panel } from "../parts";
import { useRun } from "../session";
import { dollars, inPlainWords, say } from "../words";

export function Costs() {
  const { run, live } = useRun();
  const costs = useApi<CostReport>(withParams("/admin/costs", { run: run?.id }), live, true);
  return (
    <>
      <PageTitle title="Cost of the AI model">
        <p className="soft">An estimate from the length of each call and the provider's price list</p>
      </PageTitle>
      <Loaded query={costs}>
        {(report) => (
          <>
            <dl className="facts">
              <Fact name="Total" value={dollars(report.total_usd)} />
              <Fact name="Calls" value={report.calls} />
              <Fact name="Cases" value={report.by_case.length} />
              <Fact name="Average of a case" value={averageOfACase(report)} />
            </dl>
            {report.calls_of_unknown_cost > 0 && (
              <p className="banner spaced">
                {report.calls_of_unknown_cost} {report.calls_of_unknown_cost === 1 ? "call" : "calls"} got no answer.
                The provider may still charge for that, so the real cost can be a little higher.
              </p>
            )}
            <div className="halves">
              <CostOfCases report={report} isOneRun={run !== null} />
              <div>
                <SmallTable title="By purpose" first="Purpose" rows={sumBy(report, (row) => say(row.purpose).text)} />
                <SmallTable title="By model" first="Model" rows={sumBy(report, (row) => row.model)} />
              </div>
            </div>
          </>
        )}
      </Loaded>
    </>
  );
}

function averageOfACase({ by_case }: CostReport): string {
  const sum = by_case.reduce((total, row) => total + Number(row.cost_usd), 0);
  return by_case.length ? dollars(sum / by_case.length) : "–";
}

type CaseCost = CostReport["by_case"][number];
const ORDERS: Record<string, (a: CaseCost, b: CaseCost) => number> = {
  Case: (a, b) => (a.city_case_id ?? "").localeCompare(b.city_case_id ?? "", "en", { numeric: true }),
  Calls: (a, b) => b.calls - a.calls,
  Cost: (a, b) => Number(b.cost_usd) - Number(a.cost_usd),
};

function CostOfCases({ report, isOneRun }: { report: CostReport; isOneRun: boolean }) {
  const [order, setOrder] = useState("Cost");
  const heading = (name: string, amount = false) => (
    <th
      className={amount ? "amount" : undefined}
      aria-sort={order !== name ? undefined : name === "Case" ? "ascending" : "descending"}
    >
      <button className="sort" onClick={() => setOrder(name)}>
        {name}
        {order === name && <span aria-hidden="true"> {name === "Case" ? "↑" : "↓"}</span>}
      </button>
    </th>
  );
  return (
    <Panel title="By case">
      <table>
        <thead>
          <tr>{heading("Case")}{heading("Calls", true)}{heading("Cost", true)}</tr>
        </thead>
        <tbody>
          {[...report.by_case].sort(ORDERS[order]).map((row) => (
            <tr key={row.case_id}>
              <td>
                <CaseLink id={row.case_id} name={row.city_case_id} />
                {!isOneRun && <span className="soft"> in run {row.run}</span>}
                {row.summary && <small>{inPlainWords(row.summary)}</small>}
              </td>
              <td className="amount">{row.calls}</td>
              <td className="amount">{dollars(row.cost_usd)}</td>
            </tr>
          ))}
          <tr>
            <td>Messages without a case</td>
            <td className="amount">{report.calls_without_case}</td>
            <td className="amount">{dollars(report.without_case_usd)}</td>
          </tr>
          <tr>
            <td>
              Work for all cases, such as reading the banks' rules
              {isOneRun && <small>What was read before this run is only part of "All runs".</small>}
            </td>
            <td className="amount">{report.calls_shared}</td>
            <td className="amount">{dollars(report.shared_usd)}</td>
          </tr>
          <tr className="total">
            <td>Total</td>
            <td className="amount">{report.calls}</td>
            <td className="amount">{dollars(report.total_usd)}</td>
          </tr>
        </tbody>
      </table>
    </Panel>
  );
}

type PurposeCost = CostReport["by_purpose"][number];
type Row = { name: string; calls: number; tokens: number; cost: number };

/** One row for each name, the most expensive first. */
function sumBy(report: CostReport, nameOf: (row: PurposeCost) => string): Row[] {
  const rows = new Map<string, Row>();
  for (const part of report.by_purpose) {
    const name = nameOf(part);
    const row = rows.get(name) ?? { name, calls: 0, tokens: 0, cost: 0 };
    row.calls += part.calls;
    row.tokens += part.input_tokens + part.output_tokens;
    row.cost += Number(part.cost_usd);
    rows.set(name, row);
  }
  return [...rows.values()].sort((a, b) => b.cost - a.cost);
}

function SmallTable({ title, first, rows }: { title: string; first: string; rows: Row[] }) {
  return (
    <Panel title={title}>
      {rows.length === 0 && <p className="state">No calls yet.</p>}
      {rows.length > 0 && (
        <table>
          <thead>
            <tr><th>{first}</th><th className="amount">Calls</th><th className="amount">Cost</th></tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.name}>
                <td className="long-word">{row.name}<small>{row.tokens.toLocaleString("en-IN")} tokens</small></td>
                <td className="amount">{row.calls}</td>
                <td className="amount">{dollars(row.cost)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}
