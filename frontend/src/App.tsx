import { Navigate, Route, Routes } from "react-router";
import { ApiError, type Me, useApi } from "./api";
import { Loaded } from "./parts";
import { Shell } from "./Shell";
import { MeContext } from "./session";
import { Activity } from "./pages/Activity";
import { AnsweredMessages } from "./pages/AnsweredMessages";
import { Banks } from "./pages/Banks";
import { CasePage } from "./pages/CasePage";
import { Cases } from "./pages/Cases";
import { Costs } from "./pages/Costs";
import { Documents } from "./pages/Documents";
import { Freezes } from "./pages/Freezes";
import { Notices } from "./pages/Notices";
import { Closed, SignIn, SignUp } from "./pages/SignIn";

export function App() {
  // Repeated, so that an approval or a suspension shows without a reload.
  const me = useApi<Me>("/auth/me", true);

  if (me.error instanceof ApiError && me.error.status === 401) {
    return (
      <Routes>
        <Route path="/signup" element={<SignUp />} />
        <Route path="*" element={<SignIn />} />
      </Routes>
    );
  }
  return (
    <Loaded query={me}>
      {(person) => (
        <MeContext value={person}>
          {person.access === "OPEN" ? (
            <Routes>
              <Route element={<Shell />}>
                <Route index element={<Navigate to="/cases" replace />} />
                <Route path="/cases" element={<Cases />} />
                <Route path="/cases/:id" element={<CasePage />} />
                <Route path="/freezes" element={<Freezes />} />
                <Route path="/messages" element={<AnsweredMessages />} />
                <Route path="/documents" element={<Documents />} />
                {person.role === "ADMIN" ? (
                  <>
                    <Route path="/activity" element={<Activity />} />
                    <Route path="/costs" element={<Costs />} />
                    <Route path="/banks" element={<Banks />} />
                  </>
                ) : (
                  <Route path="/notices" element={<Notices />} />
                )}
                <Route path="*" element={<Navigate to="/cases" replace />} />
              </Route>
            </Routes>
          ) : (
            <Closed />
          )}
        </MeContext>
      )}
    </Loaded>
  );
}
