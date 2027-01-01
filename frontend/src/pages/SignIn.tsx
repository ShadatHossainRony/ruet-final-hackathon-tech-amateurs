import { useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../api";
import { useMe, useSignOut } from "../session";
import { BANKS } from "../words";

function Front({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="front">
      <div className="card">
        <img src="/icon.svg" alt="" width="44" height="44" />
        <h1>{title}</h1>
        {children}
      </div>
    </div>
  );
}

/** Sends a form to a path under /auth. On success, the app opens for this person. */
function useAuthForm(path: string) {
  const queries = useQueryClient();
  const navigate = useNavigate();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api(path, Object.fromEntries(new FormData(event.currentTarget)));
      await queries.resetQueries();
      navigate("/", { replace: true });
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "That didn't work.");
    } finally {
      setBusy(false);
    }
  }
  return { submit, error, busy };
}

export function SignIn() {
  const { submit, error, busy } = useAuthForm("/auth/login");
  return (
    <Front title="Golden Hour">
      <p className="soft">Follow every fraud case of your bank, step by step.</p>
      <form onSubmit={submit}>
        <label>
          Email <input name="email" type="email" autoComplete="username" required />
        </label>
        <label>
          Password <input name="password" type="password" autoComplete="current-password" required />
        </label>
        {error && <p className="problem" role="alert">{error}</p>}
        <button className="main" disabled={busy}>Sign in</button>
      </form>
      <p>
        New here? <Link to="/signup">Sign up for your bank</Link>
      </p>
    </Front>
  );
}

export function SignUp() {
  const { submit, error, busy } = useAuthForm("/auth/signup");
  return (
    <Front title="Sign up for your bank">
      <p className="soft">An admin checks every new account before it opens.</p>
      <form onSubmit={submit}>
        <label>
          Name <input name="name" autoComplete="name" maxLength={100} required />
        </label>
        <label>
          Bank
          <select name="bank_id" required defaultValue="">
            <option value="" disabled>Choose your bank</option>
            {Object.entries(BANKS).map(([id, name]) => (
              <option key={id} value={id}>{name}</option>
            ))}
          </select>
        </label>
        <label>
          Email <input name="email" type="email" autoComplete="username" required />
        </label>
        <label>
          Password, at least 10 characters
          <input name="password" type="password" autoComplete="new-password" minLength={10} maxLength={128} required />
        </label>
        {error && <p className="problem" role="alert">{error}</p>}
        <button className="main" disabled={busy}>Sign up</button>
      </form>
      <p>
        Already have an account? <Link to="/">Sign in</Link>
      </p>
    </Front>
  );
}

const CLOSED: Record<string, [string, string]> = {
  WAITING_FOR_APPROVAL: ["Almost there", "An admin has to approve your account. This page opens by itself after that."],
  REJECTED: ["Not approved", "An admin didn't approve this account."],
  BANK_SUSPENDED: ["The portal is closed", "An admin closed the portal for your bank. Your customers' cases are still handled."],
};

export function Closed() {
  const me = useMe();
  const signOut = useSignOut();
  const [title, text] = CLOSED[me.access] ?? ["No access", "You can't open the portal at the moment."];
  return (
    <Front title={title}>
      <p>{text}</p>
      <p className="soft">{me.name}, {me.bank?.name}</p>
      <button onClick={signOut}>Sign out</button>
    </Front>
  );
}
