import { useEffect, useRef } from "react";
import { type DocumentText, useApi } from "./api";
import { Loaded } from "./parts";
import { BANKS, date } from "./words";

/** A bank document next to the page that used it. */
export function DocumentDrawer({ id, close }: { id: string; close: () => void }) {
  const document = useApi<DocumentText>(`/documents/${id}`);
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
