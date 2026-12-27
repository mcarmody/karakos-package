"use client";

import { useEffect, useState } from "react";

const REFRESH_MS = 30000;

/** How many folder requests wait, for the number beside "Shared folders". Nothing is read unless the entry shows,
 * and nothing is kept in the browser's storage. */
export function useWaitingFolders(enabled: boolean): number {
  const [count, setCount] = useState(0);
  useEffect(() => {
    if (!enabled) {
      setCount(0);
      return;
    }
    let live = true;
    const read = () =>
      void fetch("/api/folders", { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => { if (live) setCount(Array.isArray(d?.requests) ? d.requests.length : 0); })
        .catch(() => {});
    read();
    const timer = setInterval(read, REFRESH_MS);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [enabled]);
  return count;
}
