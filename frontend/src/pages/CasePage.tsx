import { useState } from "react";
import { flushSync } from "react-dom";
import { Link, useParams, useSearchParams } from "react-router";
import { type CaseDetail, type MoneyMap, useApi } from "../api";
import "../case.css";
import { DocumentDrawer } from "../DocumentDrawer";
import { Loaded } from "../parts";
import { useRun } from "../session";
import { Money } from "./case/Money";
import { Evidence, Freezes, Links, Messages } from "./case/Panels";
import { type Filter, Steps } from "./case/Steps";
import { Summary } from "./case/Summary";

export function CasePage() {
  const { id } = useParams();
  // Another case starts with a fresh page.
  return <Case key={id} id={id ?? ""} />;
}

function Case({ id }: { id: string }) {
  const { live } = useRun();
  const [params] = useSearchParams();
  const detail = useApi<CaseDetail>(`/cases/${id}`, live);
  const moneyMap = useApi<MoneyMap>(`/cases/${id}/money`, live);
  const [openDocument, setOpenDocument] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  // The browser jumps to the step right after the click, so the step must be there by then.
  const showAllSteps = () => flushSync(() => setFilter("all"));

  return (
    <>
      <Link className="back" to={`/cases${params.has("run") ? `?run=${params.get("run")}` : ""}`}>
        ← All cases
      </Link>
      <Loaded query={detail}>
        {(item) => (
          <>
            <Summary item={item} showStep={showAllSteps} />
            {item.kind === "THEFT" && <Loaded query={moneyMap}>{(map) => <Money map={map} />}</Loaded>}
            <div className="columns">
              <Steps
                item={item}
                map={item.kind === "THEFT" ? moneyMap.data : undefined}
                filter={filter}
                setFilter={setFilter}
                openDocument={setOpenDocument}
              />
              <div>
                <Freezes item={item} openDocument={setOpenDocument} />
                <Messages item={item} />
                <Evidence item={item} />
                <Links item={item} />
              </div>
            </div>
          </>
        )}
      </Loaded>
      {openDocument && (
        <DocumentDrawer id={openDocument} run={detail.data?.run_id} close={() => setOpenDocument(null)} />
      )}
    </>
  );
}
