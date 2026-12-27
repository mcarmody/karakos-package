"use client";

import { useEffect, useState } from "react";

const REFRESH_MS = 30000;
const CHANGED = "karakos:folder-requests";

/** The folders page read the list: the number in the menu follows at once, not at its next read. */
export function announceWaitingFolders(count: number): void {
  window.dispatchEvent(new CustomEvent<number>(CHANGED, { detail: count }));
}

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
    const onChanged = (e: Event) => setCount((e as CustomEvent<number>).detail);
    window.addEventListener(CHANGED, onChanged);
    read();
    const timer = setInterval(read, REFRESH_MS);
    return () => {
      live = false;
      clearInterval(timer);
      window.removeEventListener(CHANGED, onChanged);
    };
  }, [enabled]);
  return count;
}
