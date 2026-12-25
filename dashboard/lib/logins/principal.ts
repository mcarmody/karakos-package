/**
 * Which principal a dashboard session user is, for the login store: the account
 * itself, when it is one of the configured dashboard accounts and may reach
 * every page. Anyone else is not a principal and every /api/logins route answers
 * them 404.
 */

import { dashboardAccounts } from "@/lib/accounts";
import { permissionsFor } from "@/lib/permissions";

export type Principal = string;
/** An account name, or "shared". */
export type Owner = string;

export const SHARED = "shared";

/** Every account that can own logins. */
export function principals(): Principal[] {
  return dashboardAccounts().filter((a) => a !== SHARED && permissionsFor(a).pages === "*");
}

export function principalFor(user: string): Principal | null {
  const account = user.trim().toLowerCase();
  return principals().includes(account) ? account : null;
}

export function isOwner(value: unknown): value is Owner {
  return value === SHARED || (typeof value === "string" && principals().includes(value));
}
