import { Link } from "react-router";
import { type Freeze, useApi, withParams } from "../api";
import { Badge, Loaded, PageTitle } from "../parts";
import { useRun } from "../session";
import { BANKS, dateAndTime, money } from "../words";

export function Freezes() {
  const { run, live } = useRun();
  const freezes = useApi<Freeze[]>(withParams("/freezes", { run: run?.id }), live);
  return (
    <>
      <PageTitle title="Freezes" />
      <Loaded query={freezes} empty="No money is frozen in this run.">
        {(list) => (
          <div className="table">
            <table>
              <thead>
                <tr>
                  <th>Account</th>
                  <th className="amount">Amount</th>
                  <th>State</th>
                  <th>Kind</th>
                  <th>Ends</th>
                  <th>Rule</th>
                  <th>Case</th>
                </tr>
              </thead>
              <tbody>
                {list.map((freeze) => (
                  <tr key={freeze.id}>
                    <td>
                      <b>{freeze.account_id}</b>
                      <small>{BANKS[freeze.bank_id] ?? freeze.bank_id}</small>
                    </td>
                    <td className="amount">{money(freeze.amount)}</td>
                    <td><Badge code={freeze.status} /></td>
                    <td><Badge code={freeze.kind} /></td>
                    <td>{freeze.expires_at ? dateAndTime(freeze.expires_at) : "–"}</td>
                    <td>{freeze.basis ?? "–"}</td>
                    <td>{freeze.case_id ? <Link to={`/cases/${freeze.case_id}`}>Open</Link> : "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Loaded>
    </>
  );
}
