import { Link } from "react-router";
import { type CostReport, useApi, withParams } from "../api";
import { Loaded, PageTitle, Panel } from "../parts";
import { useRun } from "../session";
import { dollars, say } from "../words";
import { Fact } from "./Activity";

export function Costs() {
  const { run, live } = useRun();
  const costs = useApi<CostReport>(withParams("/admin/costs", { run: run?.id }), live);
  return (
    <>
      <PageTitle title="Cost of the AI model">
        <p className="soft">An estimate from the tokens of each call and the provider's price list</p>
      </PageTitle>
      <Loaded query={costs}>
        {(report) => (
          <>
            <dl className="facts">
              <Fact name="Total" value={dollars(report.total_usd)} />
              <Fact name="Calls" value={report.calls} />
              <Fact
                name="Average of a case"
                value={
                  report.by_case.length
                    ? dollars((Number(report.total_usd) - Number(report.without_case_usd)) / report.by_case.length)
                    : "–"
                }
              />
            </dl>
            {report.calls_of_unknown_cost > 0 && (
              <p className="banner spaced">
                {report.calls_of_unknown_cost} {report.calls_of_unknown_cost === 1 ? "call" : "calls"} got no answer.
                The provider may still charge for that, so the real cost can be a little higher.
              </p>
            )}
            <div className="halves">
              <Panel title="By case">
                <table>
                  <thead>
                    <tr><th>Case</th><th className="amount">Calls</th><th className="amount">Cost</th></tr>
                  </thead>
                  <tbody>
                    {report.by_case.map((row) => (
                      <tr key={row.case_id}>
                        <td>
                          <Link to={`/cases/${row.case_id}`}>{row.city_case_id ?? "New case"}</Link>
                          <small>{row.summary ?? row.run}</small>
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
                    <tr className="total">
                      <td>Total</td>
                      <td className="amount">{report.calls}</td>
                      <td className="amount">{dollars(report.total_usd)}</td>
                    </tr>
                  </tbody>
                </table>
              </Panel>
              <Panel title="By purpose">
                <table>
                  <thead>
                    <tr><th>Purpose</th><th className="amount">Calls</th><th className="amount">Cost</th></tr>
                  </thead>
                  <tbody>
                    {report.by_purpose.map((row) => (
                      <tr key={`${row.purpose} ${row.model}`}>
                        <td>
                          {say(row.purpose).text}
                          <small>{row.model}, {row.input_tokens + row.output_tokens} tokens</small>
                        </td>
                        <td className="amount">{row.calls}</td>
                        <td className="amount">{dollars(row.cost_usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Panel>
            </div>
          </>
        )}
      </Loaded>
    </>
  );
}
