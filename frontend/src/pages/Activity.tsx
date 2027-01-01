import { Link } from "react-router";
import { type Failure, type Overview, useApi, withParams } from "../api";
import { Badge, Loaded, PageTitle, Panel } from "../parts";
import { useRun } from "../session";
import { dateAndTime, money, say } from "../words";

const KINDS = { EVENT: "Event of the city", ACTION: "Action at a bank", MODEL_CALL: "Call to the AI model" };

export function Activity() {
  const { run, live } = useRun();
  const overview = useApi<Overview>(withParams("/admin/overview", { run: run?.id }), live);
  const failures = useApi<Failure[]>(withParams("/admin/failures", { run: run?.id }), live);
  return (
    <>
      <PageTitle title="Activity" />
      <Loaded query={overview}>
        {(now) => (
          <>
            <dl className="facts">
              <Fact name="Messages" value={now.messages} />
              <Fact name="Answered without a case" value={now.answered_without_case} />
              <Fact name="Reported stolen" value={money(now.stolen)} />
              <Fact name="Frozen now" value={money(now.frozen)} />
              <Fact name="Events that wait" value={now.waiting_events} />
              <Fact name="Failures" value={now.failures} />
            </dl>
            <div className="halves">
              <Counts title="Cases by state" counts={now.cases_by_status} />
              <Counts title="Cases by result" counts={now.cases_by_outcome} />
            </div>
          </>
        )}
      </Loaded>
      <Panel title="What went wrong">
        <Loaded query={failures} empty="Nothing failed in this run.">
          {(list) => (
            <div className="scroll">
              <table>
                <thead>
                  <tr><th>When</th><th>What</th><th>State</th><th>Reason</th><th>Tries</th><th>Case</th></tr>
                </thead>
                <tbody>
                  {list.map((failure, index) => (
                    <tr key={`${failure.at} ${index}`}>
                      <td>{dateAndTime(failure.at)}<small>{failure.run}</small></td>
                      <td>{say(failure.what).text}<small>{KINDS[failure.kind]}</small></td>
                      <td><Badge code={failure.status} /></td>
                      <td>{failure.reason ?? "–"}</td>
                      <td>{failure.attempts}</td>
                      <td>{failure.case_id ? <Link to={`/cases/${failure.case_id}`}>Open</Link> : "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Loaded>
      </Panel>
    </>
  );
}

export function Fact({ name, value }: { name: string; value: string | number }) {
  return (
    <div>
      <dt>{name}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function Counts({ title, counts }: { title: string; counts: Record<string, number> }) {
  const rows = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  return (
    <Panel title={title}>
      {rows.length === 0 && <p className="state">None yet.</p>}
      <ul className="rows">
        {rows.map(([code, count]) => (
          <li key={code} className="officer">
            <div><Badge code={code} /></div>
            <b>{count}</b>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
