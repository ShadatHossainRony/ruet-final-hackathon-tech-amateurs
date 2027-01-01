import { keepPreviousData, useQuery } from "@tanstack/react-query";
import type { components } from "./api-types";

type Schemas = components["schemas"];
export type Me = Schemas["Me"];
export type Run = Schemas["RunRow"];
export type CaseSummary = Schemas["CaseSummary"];
export type CaseDetail = Schemas["CaseDetail"];
export type Step = Schemas["Step"];
export type Freeze = Schemas["ListedFreeze"];
export type MoneyMap = Schemas["MoneyMap"];
export type Place = Schemas["Place"];
export type Move = Schemas["Move"];
export type Correction = Schemas["CorrectionRow"];
export type AnsweredMessage = Schemas["AnsweredMessage"];
export type DocumentRow = Schemas["DocumentRow"];
export type DocumentText = Schemas["DocumentText"];
export type BankStatus = Schemas["BankStatus"];
export type Notice = Schemas["NoticeRow"];
export type Overview = Schemas["Overview"];
export type Failure = Schemas["Failure"];
export type Activity = Schemas["Activity"];
export type Health = Schemas["Health"];
export type CostReport = Schemas["Costs"];

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

type Method = "GET" | "POST" | "PUT" | "DELETE";

/** With a body it is a POST, unless the caller names another method. */
export async function api<T>(path: string, body?: unknown, method: Method = body === undefined ? "GET" : "POST"): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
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

/** A list of the server stops here. */
export const MOST_ROWS = 200;

export const REFRESH_MS = 3000;

/**
 * Reads a path, and reads it again every few seconds if `live`. With `keepOld`, the data of
 * the last path stays until the new one is here, for example after a change of the filter.
 */
export function useApi<T>(path: string, live = false, keepOld = false) {
  return useQuery<T>({
    queryKey: [path],
    queryFn: () => api<T>(path),
    refetchInterval: live ? REFRESH_MS : false,
    placeholderData: keepOld ? keepPreviousData : undefined,
  });
}
