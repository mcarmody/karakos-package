import type { NextRequest } from "next/server";

/** The check of every changing route against requests from other sites: the browser's Origin must name this host. */
export function sameOrigin(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  if (!origin) return false;
  try {
    const host = request.headers.get("x-forwarded-host") || request.headers.get("host");
    return !!host && new URL(origin).host === host;
  } catch {
    return false;
  }
}
