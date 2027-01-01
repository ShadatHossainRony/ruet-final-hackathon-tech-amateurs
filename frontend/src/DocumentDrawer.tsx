import { useEffect, useRef } from "react";
import { type DocumentText, useApi, withParams } from "./api";
import { Loaded } from "./parts";
import { BANKS, date, dateAndTime } from "./words";

/** A bank document next to the page that used it. With a run, also whether it was withdrawn there. */
export function DocumentDrawer({ id, run, close }: { id: string; run?: string; close: () => void }) {
  const document = useApi<DocumentText>(withParams(`/documents/${id}`, { run }));
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  return (
    <dialog
      ref={dialog}
      className="drawer"
      onClose={close}
      // A click on the dark area around the drawer reaches the dialog itself.
      onClick={(event) => event.target === event.currentTarget && dialog.current?.close()}
    >
      <div>
        <button className="link" onClick={() => dialog.current?.close()}>
          Close
        </button>
        <Loaded query={document}>
          {(item) => (
            <>
              <h2>{item.title}</h2>
              <p className="soft">
                {BANKS[item.issuer] ?? item.issuer}, {item.document_id}. Valid from {date(item.effective)}.
              </p>
              {item.withdrawn_at && (
                <p className="banner">This document was withdrawn on {dateAndTime(item.withdrawn_at)}. It counts no more.</p>
              )}
              {item.has_pdf && (
                <a href={`/api/documents/${item.id}/pdf`} target="_blank" rel="noreferrer">
                  Open the original PDF
                </a>
              )}
              <pre>{item.text || "This document has no text that we could read."}</pre>
            </>
          )}
        </Loaded>
      </div>
    </dialog>
  );
}
