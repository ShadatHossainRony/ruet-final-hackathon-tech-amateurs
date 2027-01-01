import { useState } from "react";
import {
  type Activity as Happened,
  type Failure,
  type Overview,
  useApi,
  withParams,
} from "../api";
import { Badge, CaseLink, Cell, Choices, Fact, Loaded, PageTitle, Panel } from "../parts";
import { useRun } from "../session";
import { bankName, dateAndTime, inPlainWords, money, say, sayReason, time } from "../words";

export function Activity() {
  const { run, live } = useRun();
  const params = { run: run?.id };
  const overview = useApi<Overview>(withParams("/admin/overview", params), live, true);
  const activity = useApi<Happened>(withParams("/admin/activity", params), live, true);
  const failures = useApi<Failure[]>(withParams("/admin/failures", params), live, true);
  return (
    <>
      <PageTitle title="Activity">
        <p className="soft">All five banks</p>
      </PageTitle>
      <Loaded query={overview}>
        {(now) => (
          <dl className="facts">
            <Fact name="Messages" value={now.messages} />
            <Fact name="Answered without a case" value={now.answered_without_case} />
            <Fact name="Reported stolen" value={money(now.stolen)} />
            <Fact name="Frozen now" value={money(now.frozen)} gold />
            <Fact name="Events that wait" value={now.waiting_events} />
            <Fact name="Failures" value={now.failures} />
          </dl>
        )}
      </Loaded>
      <div className="spaced" />
      <Loaded query={activity}>
        {({ banks, steps, waiting }) => (
          <>
            <Banks banks={banks} />
            {waiting.length > 0 && <Waiting messages={waiting} />}
            <Steps steps={steps} withRun={run === null} />
          </>
        )}
      </Loaded>
      <Loaded query={failures}>{(list) => <Failures failures={list} />}</Loaded>
      <Loaded query={overview}>
        {(now) => (
          <div className="halves">
            <Counts title="Cases by state" counts={now.cases_by_status} />
            <Counts title="Cases by result" counts={now.cases_by_outcome} />
          </div>
        )}
      </Loaded>
    </>
  );
}

function Banks({ banks }: { banks: Happened["banks"] }) {
  return (
    <Panel title="Each bank">
      <table className="stack">
        <thead>
          <tr>
            <th>Bank</th>
            <th className="amount">Cases</th>
            <th className="amount">Open</th>
            <th className="amount">Money frozen there</th>
            <th className="amount">Failures</th>
          </tr>
        </thead>
        <tbody>
          {banks.map((bank) => (
            <tr key={bank.bank_id}>
              <Cell name="Bank"><b>{bankName(bank.bank_id)}</b></Cell>
              <Cell name="Cases" amount>{bank.cases}</Cell>
              <Cell name="Open" amount>{bank.open_cases}</Cell>
              <Cell name="Money frozen there" amount>{money(bank.frozen)}</Cell>
              <Cell name="Failures" amount>{bank.failures}</Cell>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}

function Waiting({ messages }: { messages: Happened["waiting"] }) {
  return (
    <Panel title="No answer yet" note={`${messages.length} ${messages.length === 1 ? "message" : "messages"}`}>
      <ul className="rows long">
        {messages.map((message) => (
          <li key={message.id}>
            <p className="soft">
              {message.customer_name}, {bankName(message.bank_id)}, {time(message.city_at)}.{" "}
              {message.case_id ? (
                <>The answer comes at the end of <CaseLink id={message.case_id} name={message.city_case_id} />.</>
              ) : (
                "The AI has not dealt with it yet."
              )}
            </p>
            <p className="one-line">{message.text}</p>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

const RESULTS: Record<string, string> = { WAITING: "STARTED" };

function Steps({ steps, withRun }: { steps: Happened["steps"]; withRun: boolean }) {
  return (
    <Panel title="Latest steps" note="Across all banks, in city time">
      {steps.length === 0 ? (
        <p className="state">Nothing has happened yet.</p>
      ) : (
        <div className="long">
          <table className="stack">
            <thead>
              <tr><th>Time</th><th>Bank</th><th>Case</th><th>What</th><th>Result</th></tr>
            </thead>
            <tbody>
              {steps.map((step) => (
                <tr key={step.id}>
                  <Cell name="Time">{time(step.city_at)}{withRun && <small>Run {step.run}</small>}</Cell>
                  <Cell name="Bank">{step.bank_id ? bankName(step.bank_id) : "–"}</Cell>
                  <Cell name="Case"><CaseLink id={step.case_id} name={step.city_case_id} /></Cell>
                  <Cell name="What">{inPlainWords(step.title)}<small>{say(step.kind).text}</small></Cell>
                  <Cell name="Result"><Badge code={RESULTS[step.status] ?? step.status} /></Cell>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

const KINDS = {
  EVENT: "Event of the city",
  ACTION: "Action at a bank",
  MODEL_CALL: "Call to the AI model",
  CASE_WORK: "Work on a case",
};

function Failures({ failures }: { failures: Failure[] }) {
  const [kind, setKind] = useState("");
  const found = failures.filter((failure) => !kind || failure.kind === kind);
  const count = (code: string) => failures.filter((failure) => failure.kind === code).length;
  return (
    <Panel title="What failed">
      <Choices
        label="Kind of failure"
        chosen={kind}
        choose={setKind}
        options={[
          ["", "All", failures.length],
          ["EVENT", "Events", count("EVENT")],
          ["ACTION", "Actions", count("ACTION")],
          ["MODEL_CALL", "AI model", count("MODEL_CALL")],
          ["CASE_WORK", "Work on a case", count("CASE_WORK")],
        ]}
      />
      {found.length === 0 ? (
        <p className="state">Nothing of this kind failed.</p>
      ) : (
        <div className="long">
          <table className="stack">
            <thead>
              <tr><th>When</th><th>Bank</th><th>Case</th><th>What</th><th>Why</th><th>State</th></tr>
            </thead>
            <tbody>
              {found.map((failure, index) => (
                <tr key={`${failure.kind} ${failure.at} ${index}`}>
                  <Cell name="When">{dateAndTime(failure.at)}{failure.run && <small>Run {failure.run}</small>}</Cell>
                  <Cell name="Bank">{failure.bank_id ? bankName(failure.bank_id) : "–"}</Cell>
                  <Cell name="Case"><CaseLink id={failure.case_id} name={failure.city_case_id} /></Cell>
                  <Cell name="What">
                    {failure.kind === "CASE_WORK" ? inPlainWords(failure.what) : say(failure.what).text}
                    <small>{KINDS[failure.kind]}{failure.model && `, ${failure.model}`}</small>
                  </Cell>
                  <Cell name="Why">
                    {why(failure)}
                    {failure.attempts > 1 && <small>Tried {failure.attempts} times</small>}
                  </Cell>
                  <Cell name="State"><Badge code={failure.repaired ? "REPAIRED" : failure.kind === "MODEL_CALL" ? "FAILED" : failure.status} /></Cell>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {failures.some((failure) => failure.repaired) && (
        <p className="soft">
          Repaired means that a later try worked, or that the work on the case went on. It does not count as a failure.
        </p>
      )}
    </Panel>
  );
}

function why(failure: Failure): string {
  if (failure.kind === "MODEL_CALL") return say(`MODEL_${failure.status}`).text;
  return failure.reason ? sayReason(failure.reason) : "No reason was given";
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
