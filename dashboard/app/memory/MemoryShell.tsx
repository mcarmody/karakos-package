"use client";

import { useCallback, useEffect, useState } from "react";
import type { GraphMap, GraphStatus } from "@/lib/memoryBackend";
import type { MemoryView } from "@/lib/memoryView";
import MemoryClient from "./MemoryClient";
import MemoryHowItWorks from "./MemoryHowItWorks";
import MemoryMap, { type MapPanelState } from "./MemoryMap";
import "./memory.css";

export type MemoryTab = "map" | "list" | "how";

export interface MemoryShellProps {
  initialView: MemoryView;
  initialTab?: MemoryTab;
  initialMap?: GraphMap | null;
  initialStatus?: GraphStatus | null;
  initialPanel?: MapPanelState;
  initialQuery?: string;
}

function summaryText(mapData: GraphMap | null, status: GraphStatus | null): string {
  const facts = mapData?.total_facts ?? status?.observations.fact ?? null;
  const entities = mapData?.total_entities ?? status?.entities ?? null;
  if (facts === null || entities === null) return "";
  if (facts <= 25 && entities <= 12) return `${facts} facts so far`;
  return `${facts.toLocaleString("en-US")} facts about ${entities.toLocaleString("en-US")} people, places and things`;
}

export default function MemoryShell({
  initialView,
  initialTab = "map",
  initialMap = null,
  initialStatus = null,
  initialPanel,
  initialQuery,
}: MemoryShellProps) {
  const [tab, setTab] = useState<MemoryTab>(initialTab);
  const [mapData, setMapData] = useState<GraphMap | null>(initialMap);
  const [mapLoading, setMapLoading] = useState<boolean>(initialMap === null);
  const [mapError, setMapError] = useState<number | null>(null);
  const [status, setStatus] = useState<GraphStatus | null>(initialStatus);

  const loadMap = useCallback(async () => {
    setMapLoading(true);
    setMapError(null);
    try {
      const res = await fetch("/api/memory/map", { cache: "no-store" });
      if (!res.ok) {
        setMapError(res.status);
        setMapData(null);
      } else {
        setMapData((await res.json()) as GraphMap);
      }
    } catch {
      setMapError(502);
      setMapData(null);
    } finally {
      setMapLoading(false);
    }
  }, []);

  const loadStatus = useCallback(async () => {
    try {
      const res = await fetch("/api/memory/status", { cache: "no-store" });
      if (res.ok) setStatus((await res.json()) as GraphStatus);
    } catch {
      // Status is supplemental on Map/How it works.
    }
  }, []);

  useEffect(() => {
    if (initialMap === null) void loadMap();
    if (initialStatus === null) void loadStatus();
  }, [initialMap, initialStatus, loadMap, loadStatus]);

  const switchTab = (next: MemoryTab) => {
    setTab(next);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      if (next === "map") url.searchParams.delete("tab");
      else url.searchParams.set("tab", next);
      window.history.replaceState(null, "", url.pathname + url.search);
    }
  };

  const sum = summaryText(mapData, status);

  return (
    <div className="mem">
      <header className="bar">
        <h1>Memory</h1>
        <div className="mem-tabs" role="tablist" aria-label="Memory views">
          <button
            type="button"
            role="tab"
            id="tab-map"
            aria-selected={tab === "map"}
            aria-controls="panel-map"
            className={`mem-tab${tab === "map" ? " on" : ""}`}
            onClick={() => switchTab("map")}
          >
            Map
          </button>
          <button
            type="button"
            role="tab"
            id="tab-list"
            aria-selected={tab === "list"}
            aria-controls="panel-list"
            className={`mem-tab${tab === "list" ? " on" : ""}`}
            onClick={() => switchTab("list")}
          >
            List
          </button>
          <button
            type="button"
            role="tab"
            id="tab-how"
            aria-selected={tab === "how"}
            aria-controls="panel-how"
            className={`mem-tab${tab === "how" ? " on" : ""}`}
            onClick={() => switchTab("how")}
          >
            How it works
          </button>
        </div>
        {sum && <span className="sum">{sum}</span>}
      </header>

      {tab === "map" && (
        <div role="tabpanel" id="panel-map" aria-labelledby="tab-map" className="flex flex-1 min-h-0 flex-col">
          <MemoryMap
            mapData={mapData}
            loading={mapLoading}
            error={mapError}
            onRetry={() => void loadMap()}
            initialPanel={initialPanel}
            initialQuery={initialQuery}
          />
        </div>
      )}

      {tab === "list" && (
        <div role="tabpanel" id="panel-list" aria-labelledby="tab-list" className="mem-list-wrap">
          <MemoryClient initial={initialView} />
        </div>
      )}

      {tab === "how" && (
        <div role="tabpanel" id="panel-how" aria-labelledby="tab-how" className="flex flex-1 min-h-0 flex-col">
          <MemoryHowItWorks status={status} />
        </div>
      )}
    </div>
  );
}
