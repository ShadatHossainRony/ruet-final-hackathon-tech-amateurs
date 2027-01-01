import { Link } from "react-router";
import type { CaseDetail } from "../../api";
import { Badge, Panel } from "../../parts";
import { dateAndTime, money, say, time } from "../../words";
import { bankName, isCode, plain } from "./plain";
import { DocumentButton, type OpenDocument } from "./Steps";

export function Freezes({ item, openDocument }: { item: CaseDetail; openDocument: OpenDocument }) {
  const isComplaint = item.kind === "FREEZE_COMPLAINT";
  const nothing = !isComplaint
    ? "Nothing is frozen in this case."
    : item.status === "CLOSED"
      ? "We don't know which freeze this was about."
      : "We have not found the freeze yet.";
  return (
    <Panel title={isComplaint ? "The disputed freeze" : "Freezes"}>
      {item.freezes.length === 0 && <p className="state">{nothing}</p>}
      <ul className="rows">
        {item.freezes.map((freeze) => (
          <li key={freeze.id}>
            <div className="badges">
              <b>{money(freeze.amount)}</b>
              <Badge code={freeze.status} />
              <Badge code={freeze.kind} />
            </div>
            <p className="soft">
              {freeze.account_id} at {bankName(freeze.bank_id)}
              {freeze.expires_at && freeze.status === "ACTIVE" && `, ends at ${time(freeze.expires_at)}`}
            </p>
            {freeze.rule && <DocumentButton document={freeze.rule} open={openDocument} />}
          </li>
        ))}
      </ul>
    </Panel>
  );
}

type Message = CaseDetail["messages"][number];

function FileChip({ file }: { file: NonNullable<Message["files"]>[number] }) {
  return file.has_pdf ? (
    <a className="chip" href={`/api/files/${file.id}/pdf`} target="_blank" rel="noreferrer">
      {file.name}
    </a>
  ) : (
    <span className="chip">{file.name}, not downloaded yet</span>
  );
}

export function Messages({ item }: { item: CaseDetail }) {
  return (
    <Panel title="Messages">
      <ul className="rows">
        {item.messages.map((message) =>
          message.hidden ? (
            <li key={message.id} className="soft">
              {time(message.city_at)}: a customer of {bankName(message.bank_id)} wrote. Only their bank can read it.
            </li>
          ) : (
            <li key={message.id}>
              <p className="soft">
                {message.customer_name}, {time(message.city_at)}
              </p>
              <blockquote>{message.text}</blockquote>
              <div className="chips">
                {message.files?.map((file) => <FileChip key={file.id} file={file} />)}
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
            <blockquote className="ours">{plain(item.report_to_bank)}</blockquote>
          </li>
        )}
      </ul>
    </Panel>
  );
}

export function Evidence({ item }: { item: CaseDetail }) {
  return (
    <Panel title="Evidence">
      {item.evidence.length === 0 && <p className="state">No evidence yet.</p>}
      {item.evidence.some((proof) => proof.hidden) && (
        <p className="soft who-sees">Only the caller's own bank sees what they wrote.</p>
      )}
      <ul className="rows">
        {item.evidence.map((proof, index) => (
          <li key={`${proof.evidence_id} ${index}`} id={`proof-${proof.evidence_id}`}>
            <div className="badges">
              <b>{say(proof.kind).text}</b>
              <span className="soft">
                {proof.evidence_id}, {dateAndTime(proof.city_at)}
              </span>
            </div>
            {isCode(proof.info) && <p className="soft">{say(proof.info).text}</p>}
            {proof.hidden ? (
              <p className="soft">From a customer of {proof.bank_id ? bankName(proof.bank_id) : "another bank"}.</p>
            ) : (
              <p>{proof.text ?? "No text."}</p>
            )}
          </li>
        ))}
      </ul>
    </Panel>
  );
}

export function Links({ item }: { item: CaseDetail }) {
  if (item.links.length === 0 && item.links_at_other_banks === 0) return null;
  return (
    <Panel title="Connected cases">
      <ul className="rows">
        {item.links.map((link) => (
          <li key={`${link.case_id} ${link.account_id}`}>
            <Link to={`/cases/${link.case_id}`}>{link.city_case_id ?? "New case"}</Link>, {link.account_id}:{" "}
            {plain(link.reason)}
          </li>
        ))}
        {item.links_at_other_banks > 0 && (
          <li className="soft">{item.links_at_other_banks} more at other banks. Their banks see them.</li>
        )}
      </ul>
    </Panel>
  );
}
