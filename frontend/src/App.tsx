import { Navigate, Route, Routes } from "react-router";
import { DownContext, Loaded } from "./parts";
import { Shell } from "./Shell";
import { MeContext, useWhoIsSignedIn } from "./session";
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
  const me = useWhoIsSignedIn();

  if (me.data === null) {
    return (
      <Routes>
        <Route path="/signup" element={<SignUp />} />
        <Route path="*" element={<SignIn />} />
      </Routes>
    );
  }
  return (
    // The frame of the pages tells when something is down, so this one stays quiet.
    <DownContext value={true}>
      <Loaded query={me}>
        {(person) =>
          person && (
            <MeContext value={person}>{person.access === "OPEN" ? <Pages isAdmin={person.role === "ADMIN"} /> : <Closed />}</MeContext>
          )
        }
      </Loaded>
    </DownContext>
  );
}

function Pages({ isAdmin }: { isAdmin: boolean }) {
  const home = isAdmin ? "/activity" : "/cases";
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={<Navigate to={home} replace />} />
        <Route path="/cases" element={<Cases />} />
        <Route path="/cases/:id" element={<CasePage />} />
        <Route path="/freezes" element={<Freezes />} />
        <Route path="/messages" element={<AnsweredMessages />} />
        <Route path="/documents" element={<Documents />} />
        {isAdmin ? (
          <>
            <Route path="/activity" element={<Activity />} />
            <Route path="/costs" element={<Costs />} />
            <Route path="/banks" element={<Banks />} />
          </>
        ) : (
          <Route path="/notices" element={<Notices />} />
        )}
        <Route path="*" element={<Navigate to={home} replace />} />
      </Route>
    </Routes>
  );
}
