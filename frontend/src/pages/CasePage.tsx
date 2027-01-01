import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { type CaseDetail, type MoneyMap, type Step, useApi } from "../api";
import { DocumentDrawer } from "../DocumentDrawer";
import { Badge, Loaded, Panel } from "../parts";
import { useRun } from "../session";
import { BANKS, dateAndTime, money, say, time } from "../words";

export function CasePage() {
  const { id } = useParams();
  const { live } = useRun();
  const [params] = useSearchParams();
  const detail = useApi<CaseDetail>(`/cases/${id}`, live);
  const moneyMap = useApi<MoneyMap>(`/cases/${id}/money`, live);
  const [openDocument, setOpenDocument] = useState<string | null>(null);

  return (
    <>
      <Link className="back" to={`/cases${params.has("run") ? `?run=${params.get("run")}` : ""}`}>
        ← All cases
      </Link>
      <Loaded query={detail}>
        {(item) => (
          <>
            <Summary item={item} />
            <div className="columns">
              <Panel title="What happened" note={`${item.steps.length} steps, in city time`}>
                {item.steps.length === 0 && <p className="state">No steps yet.</p>}
                <ol className="steps">
                  {item.steps.map((step) => (
                    <StepRow key={step.id} step={step} item={item} openDocument={setOpenDocument} />
                  ))}
                </ol>
              </Panel>
              <div>
                <Loaded query={moneyMap}>{(map) => <Money map={map} />}</Loaded>
                <Freezes item={item} openDocument={setOpenDocument} />
                <Messages item={item} />
                <Evidence item={item} />
                <Links item={item} />
              </div>
            </div>
          </>
        )}
      </Loaded>
      {openDocument && <DocumentDrawer id={openDocument} close={() => setOpenDocument(null)} />}
    </>
  );
}

function Summary({ item }: { item: CaseDetail }) {
  const doubts = item.steps.filter((step) => step.uncertainty);
  return (
    <>
      <section className="summary">
        <div className="badges">
          <span>{item.city_case_id ?? "New case"}</span>
          <Badge code={item.status} />
          {item.outcome && <Badge code={item.outcome} />}
          {item.attention.map((reason) => (
            <Badge key={reason} code={reason} />
          ))}
        </div>
        <h1>{say(item.kind).text}</h1>
        <p>{item.summary ?? "The AI is still reading this case."}</p>
        <dl className="facts">
          <div>
            <dt>Stolen</dt>
            <dd>{money(item.stolen)}</dd>
          </div>
          <div>
            <dt>Frozen now</dt>
            <dd className="gold">{money(item.frozen)}</dd>
          </div>
          <div>
            <dt>How sure the AI is</dt>
            <dd>{item.confidence ? say(item.confidence).text : "Not decided yet"}</dd>
          </div>
          <div>
            <dt>Banks</dt>
            <dd>{item.banks.map((bank) => BANKS[bank] ?? bank).join(", ")}</dd>
          </div>
        </dl>
      </section>
      {doubts.length > 0 && (
        <section className="doubts">
          <h2>What the AI was unsure about</h2>
          <ul>
            {doubts.map((step) => (
              <li key={step.id}>
                {step.uncertainty} <a href={`#step-${step.id}`}>{time(step.city_at)}, {step.title}</a>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

type OpenDocument = (id: string) => void;

function DocumentButton({ document, open }: { document: Step["documents"][number]; open: OpenDocument }) {
  const { id, title } = document;
  return id ? (
    <button className="chip" onClick={() => open(id)}>
      Rule: {title}
    </button>
  ) : (
    <span className="chip">Rule: {title}</span>
  );
}

function StepRow({ step, item, openDocument }: { step: Step; item: CaseDetail; openDocument: OpenDocument }) {
  const known = new Set(item.evidence.map((proof) => proof.evidence_id));
  return (
    <li id={`step-${step.id}`} className={`step ${step.status.toLowerCase()} kind-${step.kind.toLowerCase()}`}>
      <time dateTime={step.city_at}>{time(step.city_at)}</time>
      <div>
        <div className="badges">
          <span className="kind">{say(step.kind).text}</span>
          {step.bank_id && <span className="soft">{BANKS[step.bank_id] ?? step.bank_id}</span>}
          {step.status === "WAITING" && <span className="badge wait">Waiting</span>}
          {step.status === "FAILED" && <Badge code="FAILED" />}
          {step.action && <Badge code={step.action.status} />}
        </div>
        <h3>{step.title}</h3>
        {step.reason && <p>{step.reason}</p>}
        {step.action?.reason && <p>The bank's answer: {step.action.reason}</p>}
        {step.uncertainty && <p className="doubt">Unsure: {step.uncertainty}</p>}
        {step.detail && <Detail detail={step.detail} />}
        {(step.documents.length > 0 || step.evidence_ids.length > 0) && (
          <div className="chips">
            {step.documents.map((document) => (
              <DocumentButton key={document.document_id} document={document} open={openDocument} />
            ))}
            {step.evidence_ids.map((id) =>
              known.has(id) ? (
                <a key={id} className="chip" href={`#proof-${id}`}>{id}</a>
              ) : (
                <span key={id} className="chip">{id}</span>
              ),
            )}
          </div>
        )}
      </div>
    </li>
  );
}

function Detail({ detail }: { detail: Record<string, unknown> }) {
  return (
    <dl className="detail">
      {Object.entries(detail)
        .filter(([, value]) => !isEmpty(value))
        .map(([name, value]) => (
          <div key={name}>
            <dt>{say(name).text}</dt>
            <dd>{inWords(value)}</dd>
          </div>
        ))}
    </dl>
  );
}

const isEmpty = (value: unknown) =>
  value === null ||
  value === "" ||
  value === "NONE" ||
  (Array.isArray(value) && value.length === 0);

/** The engine decides what a detail contains, so this must work for any value. */
function inWords(value: unknown): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString("en-US");
  if (Array.isArray(value)) return value.map(inWords).join(", ");
  if (typeof value === "object" && value !== null)
    return Object.entries(value)
      .filter(([, part]) => !isEmpty(part))
      .map(([name, part]) => `${say(name).text}: ${isCode(part) ? say(part).text : inWords(part)}`)
      .join("\n");
  return String(value); // may be a customer's own words, so it stays as it is
}

const isCode = (value: unknown): value is string =>
  typeof value === "string" && /^[A-Z]+(_[A-Z]+)+$|^[A-Z]{4,}$/.test(value);

function Money({ map }: { map: MoneyMap }) {
  const places = new Map(map.places.map((place) => [place.id, place]));
  const name = (id: number) => {
    const place = places.get(id);
    if (place?.kind === "CASH") return "Taken out as cash";
    return place?.account ?? "Unknown";
  };
  return (
    <Panel title="Where the money went">
      {map.moves.length === 0 ? (
        <p className="state">No transfers found yet.</p>
      ) : (
        <ol className="moves">
          {map.moves.map((move) => (
            <li key={`${move.ref} ${move.from_place} ${move.to_place}`}>
              <time dateTime={move.city_at}>{time(move.city_at)}</time>
              <span>
                <b>{name(move.from_place)}</b> → <b>{name(move.to_place)}</b>
                <small>{move.ref}</small>
              </span>
              <span className="amount">
                {money(move.stolen)}
                {move.stolen !== move.amount && <small>of {money(move.amount)}</small>}
              </span>
            </li>
          ))}
        </ol>
      )}
      {map.cashed_out > 0 && <p className="problem">{money(map.cashed_out)} left as cash and can't be frozen.</p>}
    </Panel>
  );
}

function Freezes({ item, openDocument }: { item: CaseDetail; openDocument: OpenDocument }) {
  const documents = new Map(item.steps.flatMap((step) => step.documents).map((doc) => [doc.document_id, doc]));
  return (
    <Panel title="Freezes">
      {item.freezes.length === 0 && <p className="state">Nothing is frozen in this case.</p>}
      <ul className="rows">
        {item.freezes.map((freeze) => {
          const document = freeze.basis ? documents.get(freeze.basis) : undefined;
          return (
            <li key={freeze.id}>
              <div className="badges">
                <b>{money(freeze.amount)}</b>
                <Badge code={freeze.status} />
                <Badge code={freeze.kind} />
              </div>
              <p className="soft">
                {freeze.account_id} at {BANKS[freeze.bank_id] ?? freeze.bank_id}
                {freeze.expires_at && freeze.status === "ACTIVE" && `, ends at ${time(freeze.expires_at)}`}
              </p>
              {document && <DocumentButton document={document} open={openDocument} />}
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}

function Messages({ item }: { item: CaseDetail }) {
  return (
    <Panel title="Messages">
      <ul className="rows">
        {item.messages.map((message) =>
          message.hidden ? (
            <li key={message.id} className="soft">
              {time(message.city_at)}: a customer of {BANKS[message.bank_id] ?? message.bank_id} wrote. Only their bank can read it.
            </li>
          ) : (
            <li key={message.id}>
              <p className="soft">
                {message.customer_name}, {time(message.city_at)}
              </p>
              <blockquote>{message.text}</blockquote>
              <div className="chips">
                {message.files?.map((file) => (
                  <a key={file.id} className="chip" href={`/api/files/${file.id}/pdf`} target="_blank" rel="noreferrer">
                    {file.name}
                  </a>
                ))}
              </div>
            </li>
          ),
        )}
        {item.message_to_caller && (
          <li>
            <p className="soft">Our answer to the customer</p>
            <blockquote className="ours">{item.message_to_caller}</blockquote>
          </li>
        )}
        {item.report_to_bank && (
          <li>
            <p className="soft">Report to the bank</p>
            <blockquote className="ours">{item.report_to_bank}</blockquote>
          </li>
        )}
      </ul>
    </Panel>
  );
}

function Evidence({ item }: { item: CaseDetail }) {
  return (
    <Panel title="Evidence">
      {item.evidence.length === 0 && <p className="state">No evidence yet.</p>}
      <ul className="rows">
        {item.evidence.map((proof) => (
          <li key={proof.evidence_id} id={`proof-${proof.evidence_id}`}>
            <div className="badges">
              <b>{proof.evidence_id}</b>
              <span className="soft">
                {say(proof.kind).text}, {dateAndTime(proof.city_at)}
              </span>
            </div>
            <p>
              {proof.hidden
                ? `Belongs to ${proof.bank_id ? (BANKS[proof.bank_id] ?? proof.bank_id) : "another bank"}. You see only that it exists.`
                : proof.text}
            </p>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Links({ item }: { item: CaseDetail }) {
  if (item.links.length === 0 && item.links_at_other_banks === 0) return null;
  return (
    <Panel title="Connected cases">
      <ul className="rows">
        {item.links.map((link) => (
          <li key={`${link.case_id} ${link.account_id}`}>
            <Link to={`/cases/${link.case_id}`}>{link.city_case_id ?? "New case"}</Link>, {link.account_id}: {link.reason}
          </li>
        ))}
        {item.links_at_other_banks > 0 && (
          <li className="soft">{item.links_at_other_banks} more at other banks. Their banks see them.</li>
        )}
      </ul>
    </Panel>
  );
}
