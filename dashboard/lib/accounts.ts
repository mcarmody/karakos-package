/**
 * The dashboard's own accounts, as the sign-in route reads them: DASHBOARD_USER
 * (default "admin") and the `user:password` pairs in DASHBOARD_USERS. Names are
 * lowercased. Only names leave this module, never a password.
 */
export function dashboardAccounts(): string[] {
  const names = [(process.env.DASHBOARD_USER || "admin").trim().toLowerCase()];
  for (const pair of (process.env.DASHBOARD_USERS || "").split(",")) {
    const trimmed = pair.trim();
    const i = trimmed.indexOf(":");
    if (i === -1 || !trimmed.slice(i + 1)) continue;
    names.push(trimmed.slice(0, i).trim().toLowerCase());
  }
  return Array.from(new Set(names.filter(Boolean)));
}
