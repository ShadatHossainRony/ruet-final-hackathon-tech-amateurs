import { useState } from "react";
import { type DocumentRow, useApi, withParams } from "../api";
import { DocumentDrawer } from "../DocumentDrawer";
import { Loaded, PageTitle } from "../parts";
import { useRun } from "../session";
import { BANKS, date } from "../words";

export function Documents() {
  const { run, live } = useRun();
  const [words, setWords] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const documents = useApi<DocumentRow[]>(withParams("/documents", { run: run?.id, q: words.trim() }), live);
  return (
    <>
      <PageTitle title="Bank documents">
        <label className="search">
          Search <input type="search" value={words} onChange={(event) => setWords(event.target.value)} />
        </label>
      </PageTitle>
      <Loaded query={documents} empty={words ? "No document contains that." : "The library is not loaded yet."}>
        {(list) => (
          <ul className="documents">
            {list.map((item) => (
              <li key={item.id}>
                <button onClick={() => setOpen(item.id)}>
                  <b>{item.title}</b>
                  <span className="soft">
                    {BANKS[item.issuer] ?? item.issuer}, {item.document_id}, valid from {date(item.effective)}
                    {item.replaces && `, replaces ${item.replaces}`}
                  </span>
                  {item.withdrawn_at && <span className="badge bad">Withdrawn in this run</span>}
                  {item.only_in_this_run && <span className="badge wait">New in this run</span>}
                </button>
              </li>
            ))}
          </ul>
        )}
      </Loaded>
      {open && <DocumentDrawer id={open} close={() => setOpen(null)} />}
    </>
  );
}
