import { useQuery } from "@tanstack/react-query";
import type { components } from "./api-types";

type Schemas = components["schemas"];
export type Me = Schemas["Me"];
export type Run = Schemas["RunRow"];
export type CaseSummary = Schemas["CaseSummary"];
export type CaseDetail = Schemas["CaseDetail"];
export type Step = Schemas["Step"];
export type Freeze = Schemas["FreezeRow"];
export type MoneyMap = Schemas["MoneyMap"];
export type AnsweredMessage = Schemas["AnsweredMessage"];
export type DocumentRow = Schemas["DocumentRow"];
export type DocumentText = Schemas["DocumentText"];
export type BankStatus = Schemas["BankStatus"];

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 204) return undefined as T;
  const answer = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(
      response.status,
      answer?.error ?? "UNKNOWN",
      answer?.message ?? "The server didn't answer. Try again in a moment.",
    );
  }
  return answer as T;
}

/** Adds the parameters that have a value. */
export function withParams(path: string, params: Record<string, string | undefined>): string {
  const filled = Object.entries(params).filter((entry): entry is [string, string] => !!entry[1]);
  return filled.length ? `${path}?${new URLSearchParams(filled)}` : path;
}

const REFRESH_MS = 3000;

/** Reads a path, and reads it again every few seconds if `live`. */
export function useApi<T>(path: string, live = false) {
  return useQuery<T>({
    queryKey: [path],
    queryFn: () => api<T>(path),
    refetchInterval: live ? REFRESH_MS : false,
  });
}
