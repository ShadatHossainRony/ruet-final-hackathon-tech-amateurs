import type { CaseDetail, MoneyMap, Step } from "../../api";
import { Badge, Panel } from "../../parts";
import { say, time } from "../../words";
import { Corrections } from "./Corrections";
import { comparisonOf, doubtOf, readDetail } from "./detail";
import { bankName, plain, reasonInWords } from "./plain";

export type OpenDocument = (id: string) => void;

const FILTERS = { all: "All", decisions: "Decisions", problems: "Unsure or failed" };
export type Filter = keyof typeof FILTERS;

const isProblem = (step: Step) => step.status === "FAILED" || !!doubtOf(step);

const SHOWN: Record<Filter, (step: Step) => boolean> = {
  all: () => true,
  decisions: (step) => step.kind === "DECISION",
  problems: isProblem,
};

export function Steps({ item, map, filter, setFilter, openDocument }: {
  item: CaseDetail;
  map?: MoneyMap;
  filter: Filter;
  setFilter: (filter: Filter) => void;
  openDocument: OpenDocument;
}) {
  const steps = item.steps.filter(SHOWN[filter]);
  return (
    <Panel title="What happened" note="In city time">
      <div className="choices step-filter" role="group" aria-label="Which steps to show">
        {(Object.keys(FILTERS) as Filter[]).map((name) => (
          <button key={name} aria-pressed={filter === name} onClick={() => setFilter(name)}>
            {FILTERS[name]} ({item.steps.filter(SHOWN[name]).length})
          </button>
        ))}
      </div>
      {steps.length === 0 && <p className="state">{item.steps.length ? "No steps like this." : "No steps yet."}</p>}
      <ol className="steps">
        {steps.map((step) => (
          <StepRow key={step.id} step={step} item={item} map={map} openDocument={openDocument} />
        ))}
      </ol>
    </Panel>
  );
}

function StepRow({ step, item, map, openDocument }: {
  step: Step;
  item: CaseDetail;
  map?: MoneyMap;
  openDocument: OpenDocument;
}) {
  const { action } = step;
  const doubt = doubtOf(step);
  const comparison = comparisonOf(step);
  const mark = step.status === "DONE" && doubt ? "unsure" : step.status.toLowerCase();
  return (
    <li id={`step-${step.id}`} className={`step ${mark} kind-${step.kind.toLowerCase()}`}>
      <time dateTime={step.city_at}>{time(step.city_at)}</time>
      <div>
        <div className="badges">
          <span className="kind">{say(step.kind).text}</span>
          {(step.bank_id ?? action?.bank_id) && (
            <span className="soft">{bankName(step.bank_id ?? action?.bank_id ?? "")}</span>
          )}
          <StepStatus step={step} />
        </div>
        <h3>{plain(step.title)}</h3>
        {step.reason && <p>{plain(step.reason)}</p>}
        {comparison && <p>{comparison}</p>}
        <Result step={step} item={item} />
        {doubt && (
          <p className="doubt">
            <b>Unsure about:</b> {doubt}
          </p>
        )}
        {step.detail && <Detail detail={step.detail} />}
        <Sources step={step} item={item} map={map} openDocument={openDocument} />
        <Corrections step={step} caseId={item.id} />
      </div>
    </li>
  );
}

function StepStatus({ step }: { step: Step }) {
  if (step.status === "FAILED") return <span className="badge bad">✕ Failed</span>;
  if (step.status === "WAITING") return <span className="badge wait">… Waiting</span>;
  return (
    <>
      {doubtOf(step) && <span className="badge wait">? Unsure</span>}
      {step.action && step.action.status !== "DONE" && <Badge code={step.action.status} />}
    </>
  );
}

/** What came back, or when we expect it. */
function Result({ step, item }: { step: Step; item: CaseDetail }) {
  const { action } = step;
  if (!action) return null;
  const others = item.steps.filter((other) => other.id !== step.id && other.action?.id === action.id);
  const isRequest = others.every((other) => other.id > step.id);
  const result = others.find((other) => other.id > step.id);
  const isWaiting = step.status === "WAITING";
  // The step with the result has the reason in its own text.
  const problem = action.status === "FAILED" && (isRequest || !step.reason) ? action.reason : null;
  return (
    <>
      {isWaiting && (
        <p className="soft">
          {action.ready_at
            ? `A result is expected at ${time(action.ready_at)}.`
            : "We don't know yet when the result will come."}
        </p>
      )}
      {!isWaiting && result && (
        <p>
          Result at {time(result.city_at)}: {plain(result.title)}
        </p>
      )}
      {problem && <p className="problem">Why it failed: {reasonInWords(problem)}</p>}
      {isRequest && action.attempts > 1 && <p className="soft">Sent {action.attempts} times</p>}
    </>
  );
}

export function DocumentButton({ document, open }: { document: Step["documents"][number]; open: OpenDocument }) {
  const { id, title } = document;
  return id ? (
    <button className="chip" onClick={() => open(id)}>
      Rule: {title}
    </button>
  ) : (
    <span className="chip">Rule: {title}</span>
  );
}

function Sources({ step, item, map, openDocument }: {
  step: Step;
  item: CaseDetail;
  map?: MoneyMap;
  openDocument: OpenDocument;
}) {
  if (step.documents.length === 0 && step.evidence_ids.length === 0) return null;
  const proofs = new Map(item.evidence.map((proof) => [proof.evidence_id, proof]));
  const transfers = new Set(map?.moves.map((move) => move.ref));
  return (
    <div className="chips">
      {step.documents.map((document) => (
        <DocumentButton key={document.document_id} document={document} open={openDocument} />
      ))}
      {step.evidence_ids.map((id, index) => {
        const kind = proofs.get(id)?.kind ?? (transfers.has(id) ? "TRANSFER" : null);
        const target = proofs.has(id) ? `#proof-${id}` : transfers.has(id) ? `#move-${id}` : null;
        const text = kind ? `${say(kind).text} ${id}` : id;
        const key = `${id} ${index}`; // two hidden accounts can look the same
        return target ? (
          <a key={key} className="chip" href={target}>{text}</a>
        ) : (
          <span key={key} className="chip">{text}</span>
        );
      })}
    </div>
  );
}

function Detail({ detail }: { detail: Record<string, unknown> }) {
  const { rows, sentences } = readDetail(detail);
  return (
    <>
      {rows.length > 0 && (
        <dl className="detail">
          {rows.map(([name, value]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      )}
      {sentences.map((sentence) => <p key={sentence}>{sentence}</p>)}
    </>
  );
}
