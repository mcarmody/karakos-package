"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { GraphMap, GraphStatus } from "@/lib/memoryBackend";
import type { MemoryView } from "@/lib/memoryView";
import MemoryClient from "./MemoryClient";
import MemoryHowItWorks from "./MemoryHowItWorks";
import MemoryMap from "./MemoryMap";
import { LIST_PARAMS, TABS, type MemoryTab } from "./tabs";
import "./memory.css";

/** One GET of a same-origin /api/memory route, with loading and retry. */
export interface Loaded<T> {
  data: T | null;
  loading: boolean;
  /** HTTP status of the failure; 0 when the request never got an answer. */
  error: number | null;
  reload: () => void;
}

function useLoaded<T>(url: string): Loaded<T> {
  const [state, setState] = useState<Omit<Loaded<T>, "reload">>({ data: null, loading: true, error: null });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setState({ data: null, loading: true, error: null });
    fetch(url, { cache: "no-store" })
      .then(async (res) => {
        const next = res.ok
          ? { data: (await res.json()) as T, loading: false, error: null }
          : { data: null, loading: false, error: res.status };
        if (live) setState(next);
      })
      .catch(() => live && setState({ data: null, loading: false, error: 0 }));
    return () => {
      live = false;
    };
  }, [url, attempt]);
  const reload = useCallback(() => setAttempt((n) => n + 1), []);
  return { ...state, reload };
}

/** A graph this small is what setup alone leaves behind. */
export function isFresh(map: GraphMap): boolean {
  return map.total_facts <= 25 && map.total_entities <= 12;
}

export function summaryText(map: GraphMap | null): string {
  if (!map) return "";
  const n = (v: number) => v.toLocaleString("en-US");
  if (isFresh(map)) return `${n(map.total_facts)} ${map.total_facts === 1 ? "fact" : "facts"} so far`;
  return `${n(map.total_facts)} facts about ${n(map.total_entities)} people, places and things`;
}

export default function MemoryShell({
  initialView,
  initialTab = "map",
  assistantName = "",
}: {
  initialView: MemoryView;
  initialTab?: MemoryTab;
  assistantName?: string;
}) {
  const [tab, setTab] = useState<MemoryTab>(initialTab);
  // A tab is built when first opened and then kept, so it holds its place.
  const [opened, setOpened] = useState<Set<MemoryTab>>(() => new Set([initialTab]));
  const map = useLoaded<GraphMap>("/api/memory/map");
  const status = useLoaded<GraphStatus>("/api/memory/status");
  const tabRefs = useRef<Partial<Record<MemoryTab, HTMLButtonElement | null>>>({});

  const open = (next: MemoryTab) => {
    setTab(next);
    setOpened((o) => new Set(o).add(next));
    const url = new URL(window.location.href);
    url.searchParams.set("tab", next);
    if (next === "map") {
      url.searchParams.delete("tab");
      LIST_PARAMS.forEach((p) => url.searchParams.delete(p));
    }
    window.history.replaceState(null, "", url.pathname + url.search);
  };

  const onTabKey = (e: React.KeyboardEvent) => {
    const at = TABS.findIndex((t) => t.id === tab);
    const to =
      e.key === "ArrowRight" ? (at + 1) % TABS.length
      : e.key === "ArrowLeft" ? (at + TABS.length - 1) % TABS.length
      : e.key === "Home" ? 0
      : e.key === "End" ? TABS.length - 1
      : null;
    if (to === null) return;
    e.preventDefault();
    open(TABS[to].id);
    tabRefs.current[TABS[to].id]?.focus();
  };

  const sum = summaryText(map.data);
  const name = assistantName || "your assistant";

  return (
    <div className="mem">
      <header className="bar">
        <h1>Memory</h1>
        <div className="mem-tabs" role="tablist" aria-label="Memory views" onKeyDown={onTabKey}>
          {TABS.map((t) => (
            <button
              key={t.id}
              ref={(el) => {
                tabRefs.current[t.id] = el;
              }}
              type="button"
              role="tab"
              id={`tab-${t.id}`}
              aria-selected={tab === t.id}
              aria-controls={`panel-${t.id}`}
              tabIndex={tab === t.id ? 0 : -1}
              className="mem-tab"
              onClick={() => open(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>
        {sum && <span className="sum">{sum}</span>}
      </header>

      {TABS.map(
        (t) =>
          opened.has(t.id) && (
            <div
              key={t.id}
              role="tabpanel"
              id={`panel-${t.id}`}
              aria-labelledby={`tab-${t.id}`}
              hidden={tab !== t.id}
              className={t.id === "list" ? "mem-list-wrap" : "mem-panel"}
            >
              {t.id === "map" && <MemoryMap map={map} assistantName={name} />}
              {t.id === "list" && <MemoryClient initial={initialView} />}
              {t.id === "how" && <MemoryHowItWorks status={status} assistantName={name} />}
            </div>
          )
      )}
    </div>
  );
}
