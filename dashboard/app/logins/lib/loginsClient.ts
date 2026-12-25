/**
 * Thin fetch wrappers for the login routes. Each
 * call returns a result and never throws on an HTTP error. Nothing here logs,
 * and no response body is kept beyond the call: a password goes out in a
 * request body and is never read back.
 */

import type { AskLanding, Login, LoginEvent, LoginRequest } from "./logins";

export type Result<T> =
  | { ok: true; data: T }
  | { ok: false; status: number; error?: string; reason?: string; id?: string };

const HEADERS = { Accept: "application/json" };

async function call<T>(method: string, path: string, body?: Record<string, unknown>): Promise<Result<T>> {
  try {
    const res = await fetch(path, {
      method,
      credentials: "same-origin",
      headers: body === undefined ? HEADERS : { ...HEADERS, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    type Parsed = { error?: unknown; reason?: unknown; id?: unknown };
    // Typed once from a helper: assigning inside try/catch lets TS narrow `parsed` to `never`.
    const parsed: Parsed | null = await res.json().then((v) => v as Parsed, () => null);
    if (!res.ok) {
      return {
        ok: false,
        status: res.status,
        error: typeof parsed?.error === "string" ? parsed.error : undefined,
        reason: typeof parsed?.reason === "string" ? parsed.reason : undefined,
        id: typeof parsed?.id === "string" ? parsed.id : undefined,
      };
    }
    return { ok: true, data: parsed as T };
  } catch {
    return { ok: false, status: 0 };
  }
}

export interface Me {
  principal: string;
  /** The accounts that can own a login. */
  accounts: string[];
  /** Whether the browser service answers, so Try can be offered. */
  browser: boolean;
}

export const getMe = () => call<Me>("GET", "/api/logins/me");

export const getLogins = () => call<{ logins: Login[] }>("GET", "/api/logins");

export const getActivity = (days: number) =>
  call<{ events: LoginEvent[] }>("GET", `/api/logins/activity?days=${encodeURIComponent(String(days))}`);

export const getEvents = (id: string) => call<{ events: LoginEvent[] }>("GET", `/api/logins/${encodeURIComponent(id)}/events`);

export const createLogin = (body: Record<string, unknown>) => call<{ login: Login }>("POST", "/api/logins", body);

export const patchLogin = (id: string, body: Record<string, unknown>) =>
  call<{ login: Login }>("PATCH", `/api/logins/${encodeURIComponent(id)}`, body);

export const deleteLogin = (id: string) => call<{ ok: true }>("DELETE", `/api/logins/${encodeURIComponent(id)}`);

export interface TryState {
  state: string | null;
  step: string;
  site_message: string;
  done: boolean;
}

export const startTry = (id: string, askId?: string | null) =>
  call<{ run: string }>("POST", `/api/logins/${encodeURIComponent(id)}/try`, askId ? { ask_id: askId } : {});

export const getTry = (id: string, run: string) =>
  call<TryState>("GET", `/api/logins/${encodeURIComponent(id)}/try/${encodeURIComponent(run)}`);

export const showChallenge = (id: string) =>
  call<{ handle: string; options: Record<string, unknown> }>("POST", `/api/logins/${encodeURIComponent(id)}/show/challenge`, {});

/** The password comes back once, in this result, and is never kept here. */
export const showPassword = (id: string, handle: string, response: unknown) =>
  call<{ password: string }>("POST", `/api/logins/${encodeURIComponent(id)}/show`, { handle, response: response as Record<string, unknown> });

/** How many login asks wait on the caller. A failure is a failure result, never a count of zero. */
export const getAskCount = () => call<{ count: number }>("GET", "/api/logins/asks");

/** The login requests that wait on the caller. A failure is a failure result, never an empty list. */
export const getRequests = () => call<{ count: number; requests: LoginRequest[] }>("GET", "/api/logins/asks?list=1");

/** What the link /logins/save/<askId> finds for the caller. */
export const getAskLanding = (askId: string) =>
  call<AskLanding>("GET", `/api/logins/asks/${encodeURIComponent(askId)}`);
