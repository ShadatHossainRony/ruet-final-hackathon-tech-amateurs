import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { type BankStatus, api, useApi } from "../api";
import { AskFirst, Badge, Loaded, PageTitle, Panel } from "../parts";
import { dateAndTime, say } from "../words";

type Officer = BankStatus["officers"][number];
type Change = { path: string; done: string };
type Act = (path: string, done: string) => void;

const number = (count: number, name: string) => `${count} ${name}${count === 1 ? "" : "s"}`;

export function Banks() {
  const banks = useApi<BankStatus[]>("/admin/banks", true);
  const queries = useQueryClient();
  const [message, setMessage] = useState("");
  const change = useMutation({
    mutationFn: ({ path }: Change) => api(path, {}),
    onMutate: () => setMessage(""),
    onSuccess: (_, { done }) => setMessage(done),
    onSettled: () => queries.invalidateQueries({ queryKey: ["/admin/banks"] }),
  });
  const act: Act = (path, done) => change.mutate({ path, done });

  return (
    <>
      <PageTitle title="Banks and people">
        <p className="soft">This opens and closes the portal. The AI handles the cases of every bank anyway.</p>
      </PageTitle>
      <div role="status">{message && <p className="banner good">{message}</p>}</div>
      {change.error && <p className="banner bad" role="alert">{change.error.message}</p>}
      <Loaded query={banks}>
        {(list) => (
          <>
            <WaitingPeople banks={list} busy={change.isPending} act={act} />
            <div className="banks">
              {[...list].sort(waitingFirst).map((bank) => (
                <BankPanel key={bank.id} bank={bank} busy={change.isPending} act={act} />
              ))}
            </div>
          </>
        )}
      </Loaded>
    </>
  );
}

const waitingFirst = (a: BankStatus, b: BankStatus) =>
  Number(b.portal_status === "PENDING") - Number(a.portal_status === "PENDING");

function WaitingPeople({ banks, busy, act }: { banks: BankStatus[]; busy: boolean; act: Act }) {
  const waiting = banks.flatMap((bank) =>
    bank.officers.filter((officer) => officer.status === "PENDING").map((officer) => ({ bank, officer })),
  );
  if (waiting.length === 0) return null;
  return (
    <Panel title="Waiting sign-ups" note={number(waiting.length, "person").replace("persons", "people")}>
      <ul className="rows">
        {waiting.map(({ bank, officer }) => (
          <OfficerRow key={officer.id} bank={bank} officer={officer} busy={busy} act={act} />
        ))}
      </ul>
    </Panel>
  );
}

function BankPanel({ bank, busy, act }: { bank: BankStatus; busy: boolean; act: Act }) {
  const decided = bank.officers.filter((officer) => officer.status !== "PENDING");
  const waiting = bank.officers.length - decided.length;
  return (
    <section className="panel">
      <header>
        <h2>{bank.name}</h2>
        <Badge code={bank.portal_status} />
      </header>
      <p className="soft">
        {bank.portal_status_at && `Since ${dateAndTime(bank.portal_status_at)}. `}
        {number(bank.officers.length, "officer")}, {number(bank.cases, "case")}, {bank.open_cases} open.{" "}
        {say(bank.connection).text}.
      </p>
      {bank.portal_status === "SUSPENDED" && (
        <p>The portal is closed for its officers. The AI keeps handling the cases.</p>
      )}
      <div className="chips">
        {bank.portal_status === "APPROVED" ? (
          <AskFirst
            name="Suspend"
            target={bank.name}
            question={`Nobody from ${bank.name} can open the portal then. The AI keeps handling its cases.`}
            busy={busy}
            act={() => act(`/admin/banks/${bank.id}/suspend`, `The portal is closed for ${bank.name}.`)}
          />
        ) : (
          <button
            disabled={busy}
            aria-label={`Approve ${bank.name}`}
            onClick={() => act(`/admin/banks/${bank.id}/approve`, `The portal is open for ${bank.name}.`)}
          >
            Approve
          </button>
        )}
      </div>
      {bank.officers.length === 0 && <p className="state">No officers yet.</p>}
      {waiting > 0 && <p className="state">{waiting} {waiting === 1 ? "waits" : "wait"} for approval, see above.</p>}
      <ul className="rows spaced">
        {decided.map((officer) => (
          <OfficerRow key={officer.id} bank={bank} officer={officer} busy={busy} act={act} />
        ))}
      </ul>
    </section>
  );
}

function OfficerRow({ bank, officer, busy, act }: {
  bank: BankStatus;
  officer: Officer;
  busy: boolean;
  act: Act;
}) {
  const stillClosed = bank.portal_status !== "APPROVED";
  const closedNote = `${officer.name} still can't enter, because ${bank.name} is not approved.`;
  const isPending = officer.status === "PENDING";
  return (
    <li className="officer">
      <div>
        <b>{officer.name}</b>
        <small>
          {isPending && `${bank.name}, `}{officer.email}, signed up {dateAndTime(officer.created_at)}
        </small>
        {officer.status === "APPROVED" && stillClosed && <small className="problem">{closedNote}</small>}
      </div>
      <Badge code={officer.status} />
      {officer.status !== "APPROVED" && (
        <button
          disabled={busy}
          aria-label={`Approve ${officer.name}`}
          onClick={() =>
            act(
              `/admin/users/${officer.id}/approve`,
              stillClosed ? `${officer.name} is approved. ${closedNote}` : `${officer.name} can use the portal now.`,
            )
          }
        >
          Approve
        </button>
      )}
      {officer.status !== "REJECTED" && (
        <AskFirst
          name="Reject"
          target={officer.name}
          question={`${officer.name} can't open the portal then.`}
          busy={busy}
          act={() => act(`/admin/users/${officer.id}/reject`, `${officer.name} was rejected.`)}
        />
      )}
    </li>
  );
}
