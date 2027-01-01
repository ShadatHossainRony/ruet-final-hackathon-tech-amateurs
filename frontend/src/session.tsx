import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useContext } from "react";
import { useSearchParams } from "react-router";
import { ApiError, type Me, REFRESH_MS, type Run, api, useApi } from "./api";

export const MeContext = createContext<Me | null>(null);

/** The signed-in person. Only for pages inside the shell. */
export function useMe(): Me {
  const me = useContext(MeContext);
  if (!me) throw new Error("useMe needs a signed-in person");
  return me;
}

/**
 * Who is signed in, or null for nobody. Read again and again, so that an approval or a
 * suspension shows without a reload.
 */
export function useWhoIsSignedIn() {
  return useQuery<Me | null>({
    queryKey: ["/auth/me"],
    queryFn: () =>
      api<Me>("/auth/me").catch((error) => {
        // An answer, not a failure: after a failure the next try would empty the sign-in form.
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }),
    refetchInterval: REFRESH_MS,
  });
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

/** For links, so that the chosen run stays chosen on the next page. */
export function useRunSearch(): string {
  const [params] = useSearchParams();
  const run = params.get("run");
  return run ? `?run=${run}` : "";
}

export function useRuns() {
  return useApi<Run[]>("/runs", true);
}
