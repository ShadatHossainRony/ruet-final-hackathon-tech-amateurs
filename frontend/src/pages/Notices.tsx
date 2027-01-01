import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { type Notice, api, useApi } from "../api";
import { Loaded, PageTitle } from "../parts";
import { dateAndTime } from "../words";

type Form = { title: string; text: string };

export function Notices() {
  const notices = useApi<Notice[]>("/notices", true);
  const queries = useQueryClient();
  const [editing, setEditing] = useState<string | null>(null);
  const done = {
    onSuccess: () => setEditing(null),
    onSettled: () => queries.invalidateQueries({ queryKey: ["/notices"] }),
  };
  const save = useMutation({
    mutationFn: ({ id, form }: { id?: string; form: Form }) =>
      id ? api(`/notices/${id}`, form, "PUT") : api("/notices", form),
    ...done,
  });
  const remove = useMutation({ mutationFn: (id: string) => api(`/notices/${id}`, {}, "DELETE"), ...done });
  const error = save.error ?? remove.error;

  return (
    <>
      <PageTitle title="Notices">
        <p className="soft">The AI uses these to answer your customers' questions. They can never allow a freeze.</p>
      </PageTitle>
      {error && <p className="banner" role="alert">{error.message}</p>}
      <section className="panel narrow">
        <h2>New notice</h2>
        <NoticeForm busy={save.isPending} save={(form) => save.mutateAsync({ form })} button="Publish" />
      </section>
      <Loaded query={notices} empty="Your bank has no notices yet.">
        {(list) => (
          <ul className="talks">
            {list.map((notice) => (
              <li key={notice.id} className="panel">
                {editing === notice.id ? (
                  <>
                    <NoticeForm
                      start={notice}
                      busy={save.isPending}
                      save={(form) => save.mutateAsync({ id: notice.id, form })}
                      button="Replace"
                    />
                    <button className="link" onClick={() => setEditing(null)}>Keep it as it was</button>
                  </>
                ) : (
                  <>
                    <h2>{notice.title}</h2>
                    <p className="written">{notice.text}</p>
                    <p className="soft">{notice.written_by}, {dateAndTime(notice.created_at)}</p>
                    <div className="chips">
                      <button onClick={() => setEditing(notice.id)}>Change</button>
                      <button disabled={remove.isPending} onClick={() => remove.mutate(notice.id)}>Remove</button>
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

function NoticeForm({ start, busy, save, button }: {
  start?: Form;
  busy: boolean;
  save: (form: Form) => Promise<unknown>;
  button: string;
}) {
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const element = event.currentTarget;
    const values = new FormData(element);
    await save({ title: String(values.get("title")), text: String(values.get("text")) }).then(
      () => element.reset(),
      () => undefined, // the page shows the error, and the text stays in the form
    );
  }
  return (
    <form className="notice-form" onSubmit={submit}>
      <label>
        Title <input name="title" defaultValue={start?.title} maxLength={200} required />
      </label>
      <label>
        Text <textarea name="text" defaultValue={start?.text} rows={3} maxLength={4000} required />
      </label>
      <button className="main" disabled={busy}>{button}</button>
    </form>
  );
}
