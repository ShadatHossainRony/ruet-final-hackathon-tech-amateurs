import type { CaseDetail } from "../../api";
import { Badge } from "../../parts";
import { disputedMoney, dollars, money, say, statusOf, time, unknownCost } from "../../words";
import { doubtOf } from "./detail";
import { bankName, plain } from "./plain";

export function Summary({ item, showStep }: { item: CaseDetail; showStep: () => void }) {
  const doubts = item.steps.filter(doubtOf);
  return (
    <>
      <section className="summary">
        <div className="badges">
          <span>{item.city_case_id ?? "New case"}</span>
          <Badge code={statusOf(item)} />
          {item.outcome && <Badge code={item.outcome} />}
          {item.attention.map((reason) => (
            <Badge key={reason} code={reason} />
          ))}
        </div>
        <h1>{say(item.kind).text}</h1>
        <p>{item.summary ? plain(item.summary) : "The AI is still reading this case."}</p>
        <dl className="facts">
          {(item.kind === "THEFT" || item.stolen !== null) && <Fact name="Stolen">{money(item.stolen)}</Fact>}
          {item.kind === "FREEZE_COMPLAINT" ? (
            <Fact name="Disputed freeze" gold>{disputedMoney(item)}</Fact>
          ) : (
            <Fact name="Frozen now" gold>{money(item.frozen)}</Fact>
          )}
          <Fact name="How sure the AI is">{confidence(item)}</Fact>
          <Fact
            name="AI cost, estimated"
            note={item.calls_of_unknown_cost > 0 ? unknownCost(item.calls_of_unknown_cost) : undefined}
          >
            {dollars(item.cost_usd)}
          </Fact>
          <Fact name="Banks">{item.banks.map(bankName).join(", ")}</Fact>
        </dl>
      </section>
      {doubts.length > 0 && (
        <section className="doubts">
          <h2>What the AI was unsure about</h2>
          <ul>
            {doubts.map((step) => (
              <li key={step.id}>
                {doubtOf(step)}{" "}
                <a href={`#step-${step.id}`} onClick={showStep}>
                  {time(step.city_at)}, {plain(step.title)}
                </a>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

function confidence({ confidence, status, attention }: CaseDetail): string {
  // Low, but not unsure: the AI has only decided to wait for the caller's statement.
  const isWaiting = confidence === "LOW" && !attention.includes("UNSURE");
  if (confidence && !isWaiting) return say(confidence).text;
  return status === "CLOSED" ? "No decision was needed" : "Not decided yet";
}

function Fact({ name, gold, note, children }: { name: string; gold?: boolean; note?: string; children: string }) {
  return (
    <div>
      <dt>{name}</dt>
      <dd className={gold ? "gold" : undefined}>{children}</dd>
      {note && <dd className="note">{note}</dd>}
    </div>
  );
}
