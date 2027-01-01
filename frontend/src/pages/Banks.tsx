import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type BankStatus, api, useApi } from "../api";
import { Badge, Loaded, PageTitle } from "../parts";
import { dateAndTime, say } from "../words";

export function Banks() {
  const banks = useApi<BankStatus[]>("/admin/banks", true);
  const queries = useQueryClient();
  const change = useMutation({
    mutationFn: (path: string) => api(path, {}),
    onSettled: () => queries.invalidateQueries({ queryKey: ["/admin/banks"] }),
  });
  const button = (name: string, path: string) => (
    <button disabled={change.isPending} onClick={() => change.mutate(path)}>
      {name}
    </button>
  );

  return (
    <>
      <PageTitle title="Banks and people">
        <p className="soft">This opens and closes the portal. The AI handles the cases of every bank anyway.</p>
      </PageTitle>
      {change.error && <p className="banner" role="alert">{change.error.message}</p>}
      <Loaded query={banks}>
        {(list) => (
          <div className="banks">
            {list.map((bank) => (
              <section key={bank.id} className="panel">
                <header>
                  <h2>{bank.name}</h2>
                  <Badge code={bank.portal_status} />
                  {bank.portal_status === "APPROVED"
                    ? button("Suspend", `/admin/banks/${bank.id}/suspend`)
                    : button("Approve", `/admin/banks/${bank.id}/approve`)}
                </header>
                <p className="soft">
                  {say(bank.connection).text}, {bank.open_cases} open {bank.open_cases === 1 ? "case" : "cases"}
                </p>
                {bank.officers.length === 0 && <p className="state">No officers yet.</p>}
                <ul className="rows">
                  {bank.officers.map((officer) => (
                    <li key={officer.id} className="officer">
                      <div>
                        <b>{officer.name}</b>
                        <small>{officer.email}, since {dateAndTime(officer.created_at)}</small>
                      </div>
                      <Badge code={officer.status} />
                      {officer.status !== "APPROVED" && button("Approve", `/admin/users/${officer.id}/approve`)}
                      {officer.status !== "REJECTED" && button("Reject", `/admin/users/${officer.id}/reject`)}
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
        )}
      </Loaded>
    </>
  );
}
