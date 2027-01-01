import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { type Correction, type Step, api } from "../../api";
import { useMe } from "../../session";
import { dateAndTime } from "../../words";
import { bankName, plain } from "./plain";

type Answer = Correction["right_answer"];

const ANSWERS: Record<Answer, string> = {
  FREEZE: "The money should be frozen",
  NO_FREEZE: "The money should not be frozen",
  RELEASE: "The money should be released",
  REFUSE_RELEASE: "The freeze should stay",
};
const OPPOSITE: Record<Answer, Answer> = {
  FREEZE: "NO_FREEZE",
  NO_FREEZE: "FREEZE",
  RELEASE: "REFUSE_RELEASE",
  REFUSE_RELEASE: "RELEASE",
};

/** What officers said about a decision, and what the AI learned from earlier ones. */
export function Corrections({ step, caseId }: { step: Step; caseId: string }) {
  const { bank } = useMe();
  const [writing, setWriting] = useState(false);
  const queries = useQueryClient();
  const refresh = () => queries.invalidateQueries({ queryKey: [`/cases/${caseId}`] });

  return (
    <>
      {step.uses.map((use, index) => (
        <p key={index} className="learned">
          <b>Learned from a correction:</b> {plain(use.effect)}
          {use.reason && ` An officer wrote: “${use.reason}”`}
          {use.source && (
            <>
              {" "}
              <Link to={`/cases/${use.source.id}`}>From case {use.source.city_case_id ?? "without a number"}</Link>
            </>
          )}
        </p>
      ))}
      {step.corrections.map((correction) => (
        <CorrectionNote key={correction.id} correction={correction} mine={correction.bank_id === bank?.id} refresh={refresh} />
      ))}
      {writing && step.decision ? (
        <CorrectionForm
          stepId={step.id}
          answer={OPPOSITE[step.decision]}
          close={() => setWriting(false)}
          refresh={refresh}
        />
      ) : (
        bank &&
        step.decision &&
        step.corrections.length === 0 && (
          <button className="wrong" onClick={() => setWriting(true)}>
            This decision is wrong
          </button>
        )
      )}
    </>
  );
}

function CorrectionNote({ correction, mine, refresh }: {
  correction: Correction;
  mine: boolean;
  refresh: () => Promise<unknown>;
}) {
  const remove = useMutation({
    mutationFn: () => api(`/corrections/${correction.id}`, {}, "DELETE"),
    onSettled: refresh,
  });
  return (
    <div className="correction">
      <p>
        <b>Marked as wrong.</b> {ANSWERS[correction.right_answer]}.
      </p>
      <p className="written">{correction.reason}</p>
      <p className="soft">
        {correction.officer}, {bankName(correction.bank_id)}, {dateAndTime(correction.created_at)}
      </p>
      {mine && (
        <button disabled={remove.isPending} onClick={() => remove.mutate()}>
          Remove
        </button>
      )}
      {remove.error && <p className="problem" role="alert">{remove.error.message}</p>}
    </div>
  );
}

function CorrectionForm({ stepId, answer, close, refresh }: {
  stepId: number;
  answer: Answer;
  close: () => void;
  refresh: () => Promise<unknown>;
}) {
  const save = useMutation({
    mutationFn: (reason: string) => api(`/steps/${stepId}/corrections`, { right_answer: answer, reason }),
    onSuccess: () => refresh().then(close),
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    save.mutate(String(new FormData(event.currentTarget).get("reason")));
  }
  return (
    <form className="correction" onSubmit={submit}>
      <p>
        <b>Right answer:</b> {ANSWERS[answer]}.
      </p>
      <label>
        Why? <textarea name="reason" rows={3} maxLength={1000} required autoFocus />
      </label>
      <p className="soft">
        This guides later, similar cases. It never replaces a bank's rule or missing evidence.
      </p>
      {save.error && <p className="problem" role="alert">{save.error.message}</p>}
      <div className="chips">
        <button disabled={save.isPending}>Save</button>
        <button type="button" onClick={close}>Cancel</button>
      </div>
    </form>
  );
}
