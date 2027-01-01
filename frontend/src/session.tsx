import { useQueryClient } from "@tanstack/react-query";
import { createContext, useContext } from "react";
import { type Me, type Run, api, useApi } from "./api";

export const MeContext = createContext<Me | null>(null);

/** The signed-in person. Only for pages inside the shell. */
export function useMe(): Me {
  const me = useContext(MeContext);
  if (!me) throw new Error("useMe needs a signed-in person");
  return me;
}

export function useSignOut() {
  const queries = useQueryClient();
  return async () => {
    await api("/auth/logout", {});
    // Nothing of this bank may stay in memory for the next person.
    queries.clear();
    window.location.assign("/");
  };
}

/** The run that the person chose. "all" means every run, and the newest one is the default. */
export const RunContext = createContext<{ run: Run | null; runs: Run[]; live: boolean }>({
  run: null,
  runs: [],
  live: false,
});
export const useRun = () => useContext(RunContext);

export function useRuns() {
  return useApi<Run[]>("/runs", true);
}
