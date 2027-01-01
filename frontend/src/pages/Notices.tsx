import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { type Notice, api, useApi } from "../api";
import { AskFirst, Loaded, PageTitle } from "../parts";
import { dateAndTime } from "../words";

type Form = { title: string; text: string };
type Edit = { id: string; form: Form };

const EMPTY: Form = { title: "", text: "" };

export function Notices() {
  const notices = useApi<Notice[]>("/notices", true);
  const queries = useQueryClient();
  // The texts live here and not in the forms, so that no refresh can lose them.
  const [draft, setDraft] = useState(EMPTY);
  const [edit, setEdit] = useState<Edit | null>(null);
  const [message, setMessage] = useState("");
  const change = useMutation({
    mutationFn: ({ run }: { run: () => Promise<unknown>; done: () => void; message: string }) => run(),
    onMutate: () => setMessage(""),
    onSuccess: (_, { done, message }) => {
      done();
      setMessage(message);
    },
    onSettled: () => queries.invalidateQueries({ queryKey: ["/notices"] }),
  });

  const publish = (form: Form, done: () => void) =>
    change.mutate({ run: () => api("/notices", form), done, message: "Published. The AI uses it from its next answer on." });
  const replace = ({ id, form }: Edit) =>
    change.mutate({
      run: () => api(`/notices/${id}`, form, "PUT"),
      done: () => setEdit(null),
      message: "Changed. The AI uses the new text from its next answer on.",
    });
  const remove = (id: string) =>
    change.mutate({
      run: () => api(`/notices/${id}`, {}, "DELETE"),
      done: () => undefined,
      message: "Removed. The AI doesn't use it any more.",
    });

  const wasReplaced = edit && notices.data && !notices.data.some((notice) => notice.id === edit.id);

  return (
    <>
      <PageTitle title="Notices">
        <p className="soft">
          The AI uses them from its next answer on, to answer your customers' questions. A notice never allows a
          freeze.
        </p>
      </PageTitle>
      <div role="status">{message && <p className="banner good">{message}</p>}</div>
      {change.error && <p className="banner bad" role="alert">{change.error.message}</p>}
      {edit && wasReplaced && (
        <section className="panel narrow">
          <h2>Somebody changed or removed this notice in the meantime</h2>
          <NoticeForm
            form={edit.form}
            type={(form) => setEdit({ ...edit, form })}
            busy={change.isPending}
            save={() => publish(edit.form, () => setEdit(null))}
            button="Publish as a new notice"
            cancel={() => setEdit(null)}
          />
        </section>
      )}
      <section className="panel narrow">
        <h2>New notice</h2>
        <NoticeForm
          form={draft}
          type={setDraft}
          busy={change.isPending}
          save={() => publish(draft, () => setDraft(EMPTY))}
          button="Publish"
        />
      </section>
      <Loaded query={notices} empty="Your bank has no notices yet.">
        {(list) => (
          <ul className="talks">
            {list.map((notice) => (
              <li key={notice.id} className="panel">
                {edit?.id === notice.id ? (
                  <NoticeForm
                    form={edit.form}
                    type={(form) => setEdit({ ...edit, form })}
                    busy={change.isPending}
                    save={() => replace(edit)}
                    button="Replace"
                    cancel={() => setEdit(null)}
                  />
                ) : (
                  <>
                    <h2>{notice.title}</h2>
                    <p className="written">{notice.text}</p>
                    <p className="soft">
                      {notice.replaced_another ? "Last changed" : "Written"} by {notice.written_by},{" "}
                      {dateAndTime(notice.created_at)}
                    </p>
                    <div className="chips">
                      <button
                        aria-label={`Change ${notice.title}`}
                        onClick={() => setEdit({ id: notice.id, form: { title: notice.title, text: notice.text } })}
                      >
                        Change
                      </button>
                      <AskFirst
                        name="Remove"
                        target={notice.title}
                        question="The AI can't use this notice any more then."
                        busy={change.isPending}
                        act={() => remove(notice.id)}
                      />
                    </div>
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
      </Loaded>
    </>
  );
}

function NoticeForm({ form, type, busy, save, button, cancel }: {
  form: Form;
  type: (form: Form) => void;
  busy: boolean;
  save: () => void;
  button: string;
  cancel?: () => void;
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    save();
  }
  return (
    <form className="notice-form" onSubmit={submit}>
      <label>
        Title{" "}
        <input
          value={form.title}
          onChange={(event) => type({ ...form, title: event.target.value })}
          maxLength={200}
          required
          autoFocus={cancel !== undefined}
        />
      </label>
      <label>
        Text{" "}
        <textarea
          value={form.text}
          onChange={(event) => type({ ...form, text: event.target.value })}
          rows={3}
          maxLength={4000}
          required
        />
      </label>
      <div className="chips">
        <button className="main" disabled={busy}>{button}</button>
        {cancel && <button type="button" onClick={cancel}>Keep it as it was</button>}
      </div>
    </form>
  );
}
