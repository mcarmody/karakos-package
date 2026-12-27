"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  EntityDetail,
  GraphMap,
  MapEntity,
  Observation,
  ObservationPage,
  RecallPreviewResult,
} from "@/lib/memoryBackend";
import { formatWhen } from "@/lib/memoryView";
import {
  createMap,
  GROUPS,
  type EngineHoverEvent,
  type MapController,
  type MapGroupName,
} from "./mapEngine";

export type MapPanelState =
  | { mode: "none" }
  | { mode: "entity"; entityId: number; markedPlace: number | null }
  | { mode: "read"; query: string; result: RecallPreviewResult };

export interface MemoryMapProps {
  mapData: GraphMap | null;
  loading: boolean;
  error: number | null;
  onRetry: () => void;
  /** Optional initial panel state for tests/screenshots. */
  initialPanel?: MapPanelState;
  /** Optional initial entity detail when preloading state. */
  initialEntityDetail?: EntityDetail | null;
  /** Optional initial entity observations when preloading state. */
  initialEntityObs?: Observation[];
  /** Optional initial search text. */
  initialQuery?: string;
}

function fmtDate(raw: string | null | undefined): string {
  return formatWhen(raw) || "Date unknown";
}

function dotClass(group: string): string {
  const g = group.toLowerCase();
  if (g === "people") return "mnem-dot mnem-dot--people";
  if (g === "work") return "mnem-dot mnem-dot--work";
  if (g === "places") return "mnem-dot mnem-dot--places";
  return "mnem-dot mnem-dot--things";
}

export default function MemoryMap({
  mapData,
  loading,
  error,
  onRetry,
  initialPanel = { mode: "none" },
  initialEntityDetail = null,
  initialEntityObs = [],
  initialQuery = "",
}: MemoryMapProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const ctrlRef = useRef<MapController | null>(null);

  const [query, setQuery] = useState(initialQuery);
  const [menuOpen, setMenuOpen] = useState(false);
  const [activeIdx, setActiveIdx] = useState(0);
  const [activeGroup, setActiveGroup] = useState<MapGroupName | null>(null);
  const [panel, setPanel] = useState<MapPanelState>(initialPanel);
  const [hover, setHover] = useState<EngineHoverEvent | null>(null);
  const [reading, setReading] = useState(false);
  const [readError, setReadError] = useState<string | null>(null);
  const [showAllConns, setShowAllConns] = useState(false);

  const [entityDetail, setEntityDetail] = useState<EntityDetail | null>(initialEntityDetail);
  const [entityObs, setEntityObs] = useState<Observation[]>(initialEntityObs);
  const [entityLoading, setEntityLoading] = useState(false);
  const [expandedFactId, setExpandedFactId] = useState<number | null>(null);

  const isFresh = useMemo(
    () => !!mapData && mapData.total_facts <= 25 && mapData.entities.length <= 12,
    [mapData]
  );

  const entitiesById = useMemo(() => {
    const m = new Map<number, MapEntity>();
    if (mapData) for (const e of mapData.entities) m.set(e.id, e);
    return m;
  }, [mapData]);

  const matches = useMemo(() => {
    if (!mapData) return [];
    const q = query.trim().toLowerCase();
    if (!q) return [];
    return mapData.entities
      .filter((e) => e.name.toLowerCase().includes(q))
      .sort((a, b) => b.facts - a.facts || a.name.localeCompare(b.name))
      .slice(0, 6);
  }, [mapData, query]);

  const loadEntity = useCallback(async (id: number, markedPlace: number | null = null) => {
    setPanel({ mode: "entity", entityId: id, markedPlace });
    setShowAllConns(false);
    setExpandedFactId(null);
    setReadError(null);
    setEntityLoading(true);
    try {
      const [detRes, obsRes] = await Promise.all([
        fetch(`/api/memory/entities/${id}`, { cache: "no-store" }),
        fetch(`/api/memory/observations?entity=${id}&limit=50`, { cache: "no-store" }),
      ]);
      if (detRes.ok) setEntityDetail((await detRes.json()) as EntityDetail);
      else setEntityDetail(null);
      if (obsRes.ok) {
        const page = (await obsRes.json()) as ObservationPage;
        setEntityObs(page.observations);
        if (markedPlace !== null && page.observations[markedPlace]) {
          setExpandedFactId(page.observations[markedPlace].id);
        }
      } else {
        setEntityObs([]);
      }
    } catch {
      setEntityDetail(null);
      setEntityObs([]);
    } finally {
      setEntityLoading(false);
    }
  }, []);

  const runRecallPreview = useCallback(async (msg: string) => {
    const trimmed = msg.trim();
    if (!trimmed) return;
    setReading(true);
    setReadError(null);
    setMenuOpen(false);
    try {
      const res = await fetch("/api/memory/recall-preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: trimmed }),
        cache: "no-store",
      });
      if (!res.ok) {
        setReadError("Could not run recall preview.");
        return;
      }
      const result = (await res.json()) as RecallPreviewResult;
      setPanel({ mode: "read", query: trimmed, result });
    } catch {
      setReadError("Could not run recall preview.");
    } finally {
      setReading(false);
    }
  }, []);

  const openEntityRef = useRef(loadEntity);
  openEntityRef.current = loadEntity;

  // Mount canvas engine once map data is ready
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !mapData || mapData.entities.length === 0) return;
    const ctrl = createMap(
      canvas,
      {
        nodes: mapData.entities.map((e) => ({
          id: e.id,
          name: e.name,
          kind: e.kind,
          group: e.group,
          facts: e.facts,
          x: e.x,
          y: e.y,
          radius: e.radius,
        })),
        links: mapData.links,
      },
      {
        select(id) {
          if (id === null) {
            setPanel({ mode: "none" });
            return;
          }
          void openEntityRef.current(id, null);
        },
        fact(entityId, place) {
          void openEntityRef.current(entityId, place);
        },
        hover(ev) {
          setHover(ev);
        },
      }
    );
    ctrlRef.current = ctrl;
    return () => {
      ctrl.destroy();
      ctrlRef.current = null;
    };
  }, [mapData]);

  // Sync panel state & insets with canvas engine
  useEffect(() => {
    const ctrl = ctrlRef.current;
    if (!ctrl) return;
    const open = panel.mode !== "none";
    const narrow = typeof window !== "undefined" && window.innerWidth < 1024;
    ctrl.setInsets({
      top: 72,
      right: open && !narrow ? 380 : 0,
      bottom: open && narrow ? 280 : 72,
      left: 0,
    });
    if (panel.mode === "entity") {
      ctrl.light(null);
      ctrl.select(panel.entityId);
      if (panel.markedPlace !== null) ctrl.mark(panel.entityId, panel.markedPlace);
    } else if (panel.mode === "read") {
      ctrl.select(null, false);
      const entScores = new Map<number, number>();
      for (const r of panel.result.results) {
        if (r.entity_id !== null) {
          entScores.set(r.entity_id, Math.max(entScores.get(r.entity_id) ?? 0, r.score));
        }
      }
      for (const e of panel.result.entities) {
        entScores.set(e.id, Math.max(entScores.get(e.id) ?? 0, e.signal));
      }
      const litIds = new Set(entScores.keys());
      const links: [number, number][] = [];
      if (mapData) {
        for (const lk of mapData.links) {
          if (litIds.has(lk.source) && litIds.has(lk.target)) links.push([lk.source, lk.target]);
        }
      }
      ctrl.light({
        entities: [...entScores.entries()],
        facts: panel.result.results.map((r) => ({
          entity: r.entity_id,
          place: r.place,
          relevance: r.score,
        })),
        links,
      });
    } else {
      ctrl.light(null);
      ctrl.select(null, false);
    }
  }, [panel, mapData]);

  useEffect(() => {
    ctrlRef.current?.only(activeGroup);
  }, [activeGroup]);

  const closePanel = useCallback(() => {
    setPanel({ mode: "none" });
    ctrlRef.current?.light(null);
    ctrlRef.current?.select(null, false);
  }, []);

  const menuItems = useMemo(() => {
    const trimmed = query.trim();
    if (!trimmed) return [];
    const items: ({ type: "read"; label: string } | { type: "entity"; entity: MapEntity })[] = [
      { type: "read", label: `Try as a message: “${trimmed}”` },
    ];
    for (const e of matches) items.push({ type: "entity", entity: e });
    return items;
  }, [query, matches]);

  const onSearchKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setMenuOpen(true);
      setActiveIdx((i) => Math.min(i + 1, Math.max(0, menuItems.length - 1)));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIdx((i) => Math.max(0, i - 1));
    } else if (e.key === "Escape") {
      setMenuOpen(false);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const trimmed = query.trim();
      if (!trimmed) return;
      const chosen = menuOpen ? menuItems[activeIdx] : undefined;
      if (chosen?.type === "entity") {
        setMenuOpen(false);
        void loadEntity(chosen.entity.id, null);
      } else {
        void runRecallPreview(trimmed);
      }
    }
  };

  if (loading) {
    return (
      <div className="mnem" role="status" aria-live="polite">
        <div className="mnem-center">
          <p>Loading memory map…</p>
        </div>
      </div>
    );
  }

  if (error !== null) {
    return (
      <div className="mnem" role="alert">
        <div className="mnem-center">
          <p>
            {error === 503
              ? "The memory graph is not set up yet. Run karakos migrate."
              : error === 403
                ? "Memory is not available to this account."
                : "Could not load the memory map."}
          </p>
          <button type="button" className="mnem-retry-btn" onClick={onRetry}>
            Try again
          </button>
        </div>
      </div>
    );
  }

  if (!mapData || mapData.entities.length === 0) {
    return (
      <div className="mnem">
        <div className="mnem-center">
          <p>No facts yet. The map grows as you talk.</p>
        </div>
      </div>
    );
  }

  const hoveredEntity = hover ? entitiesById.get(hover.entity) : null;
  const openEntity = panel.mode === "entity" ? entitiesById.get(panel.entityId) : null;
  const neighbors = entityDetail?.neighbors ?? [];
  const visibleNeighbors = showAllConns ? neighbors : neighbors.slice(0, 4);
  const panelOpen = panel.mode !== "none";

  return (
    <div className="mnem">
      <canvas
        ref={canvasRef}
        className="mnem-canvas"
        aria-hidden="true"
      />

      {/* Screen-reader and keyboard index of every entity on the map */}
      <nav aria-label="Entities on the map" className="sr-only">
        <ul>
          {mapData.entities.map((e) => (
            <li key={e.id}>
              <button type="button" onClick={() => void loadEntity(e.id, null)}>
                {e.name}, {e.group}, {e.facts} facts
              </button>
            </li>
          ))}
        </ul>
      </nav>

      {/* Search box */}
      <div className="mnem-search-wrap">
        <div className="mnem-search-box">
          <input
            type="search"
            className="mnem-search-input"
            role="combobox"
            aria-label="Find a name, or try a message"
            aria-expanded={menuOpen && menuItems.length > 0}
            aria-controls="mnem-search-menu"
            placeholder="Find a name, or try a message"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveIdx(0);
              setMenuOpen(true);
              setReadError(null);
            }}
            onFocus={() => query.trim() && setMenuOpen(true)}
            onKeyDown={onSearchKeyDown}
          />
          {query && (
            <button
              type="button"
              className="mnem-clear-btn"
              aria-label="Clear search"
              onClick={() => {
                setQuery("");
                setMenuOpen(false);
                if (panel.mode === "read") closePanel();
              }}
            >
              ×
            </button>
          )}
        </div>
        {reading && (
          <div className="mnem-progress" role="status" aria-label="Checking recall">
            <div className="mnem-progress-bar" />
          </div>
        )}
        {readError && (
          <p className="mnem-hint" role="alert" style={{ marginTop: 6 }}>
            {readError}
          </p>
        )}
        {menuOpen && menuItems.length > 0 && (
          <ul id="mnem-search-menu" className="mnem-menu" role="listbox">
            {menuItems.map((item, idx) => (
              <li key={item.type === "read" ? "read" : item.entity.id} role="none">
                <button
                  type="button"
                  role="option"
                  aria-selected={idx === activeIdx}
                  className={`mnem-menu-item${item.type === "read" ? " mnem-menu-read" : ""}`}
                  onClick={() => {
                    if (item.type === "read") {
                      void runRecallPreview(query);
                    } else {
                      setMenuOpen(false);
                      void loadEntity(item.entity.id, null);
                    }
                  }}
                >
                  {item.type === "entity" && <span className={dotClass(item.entity.group)} aria-hidden="true" />}
                  <span className="mnem-menu-name">
                    {item.type === "read" ? item.label : item.entity.name}
                  </span>
                  {item.type === "entity" && (
                    <span className="mnem-menu-count">{item.entity.facts}</span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Hover card */}
      {hover && hoveredEntity && (
        <div
          className="mnem-hover"
          style={{ left: Math.min(hover.x + 14, 900), top: Math.max(12, hover.y - 12) }}
          aria-hidden="true"
        >
          <div className="mnem-hover-title">{hoveredEntity.name}</div>
          <div className="mnem-hover-sub">
            {hoveredEntity.group}, {hoveredEntity.facts} facts
          </div>
        </div>
      )}

      {/* Bottom-left hint & group filter pills */}
      <div className="mnem-bottom-left">
        {panel.mode === "none" && (
          <p className="mnem-hint">
            {isFresh
              ? "Each dot is one fact that you gave in setup. The map grows as you talk."
              : "Each dot is one fact. The newest is in the center."}
            {mapData.omitted > 0 && ` Showing the ${mapData.entities.length} largest (${mapData.omitted} left out).`}
          </p>
        )}
        <div className="mnem-groups-row">
          <div className="mnem-groups" role="group" aria-label="Filter by group">
            {GROUPS.map((g) => {
              const pressed = activeGroup === g.name;
              return (
                <button
                  key={g.name}
                  type="button"
                  className="mnem-pill-wrap"
                  aria-pressed={pressed}
                  onClick={() => setActiveGroup((cur) => (cur === g.name ? null : g.name))}
                >
                  <span className="mnem-pill">
                    <span className={dotClass(g.name)} aria-hidden="true" />
                    {g.name}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* Zoom controls */}
      <div className={`mnem-zoom${panelOpen ? " mnem-zoom--shifted" : ""}`}>
        <button
          type="button"
          className="mnem-ctrl-btn"
          aria-label="Zoom in"
          onClick={() => ctrlRef.current?.zoom(1.35)}
        >
          +
        </button>
        <button
          type="button"
          className="mnem-ctrl-btn"
          aria-label="Zoom out"
          onClick={() => ctrlRef.current?.zoom(1 / 1.35)}
        >
          −
        </button>
        <button
          type="button"
          className="mnem-ctrl-btn"
          onClick={() => ctrlRef.current?.fit()}
        >
          Whole map
        </button>
      </div>

      {/* Entity panel */}
      {panel.mode === "entity" && (
        <aside className="mnem-panel" aria-label="Entity details">
          <div className="mnem-panel-head">
            <div className="mnem-panel-head-left">
              <h2 className="mnem-title">{entityDetail?.entity.name ?? openEntity?.name ?? "Loading…"}</h2>
              <p className="mnem-subtitle">
                {entityDetail?.entity.kind ?? openEntity?.kind ?? "Thing"},{" "}
                {openEntity?.facts ?? entityDetail?.counts.fact ?? 0} facts, {neighbors.length} connections
              </p>
            </div>
            <button type="button" className="mnem-close-btn" aria-label="Close" onClick={closePanel}>
              ×
            </button>
          </div>
          <div className="mnem-panel-body">
            {entityLoading && <p className="mnem-subtitle">Loading…</p>}
            {!entityLoading && neighbors.length > 0 && (
              <section>
                <h3 className="mnem-section-label">Connections</h3>
                <ul className="mnem-links">
                  {visibleNeighbors.map((n) => (
                    <li key={`${n.direction}-${n.id}-${n.relation}`} className="mnem-link-row">
                      <span className="mnem-rel">{n.relation}</span>
                      <button
                        type="button"
                        className="mnem-link-btn"
                        onClick={() => void loadEntity(n.id, null)}
                      >
                        {n.name}
                      </button>
                    </li>
                  ))}
                  {neighbors.length > 4 && !showAllConns && (
                    <li className="mnem-link-row">
                      <button
                        type="button"
                        className="mnem-link-btn"
                        onClick={() => setShowAllConns(true)}
                      >
                        All {neighbors.length} connections
                      </button>
                    </li>
                  )}
                </ul>
              </section>
            )}
            {!entityLoading && (
              <section>
                <h3 className="mnem-section-label">Facts, newest first</h3>
                {entityObs.length === 0 ? (
                  <p className="mnem-subtitle">No facts stored for this entity yet.</p>
                ) : (
                  entityObs.map((obs, idx) => {
                    const marked = panel.markedPlace === idx || expandedFactId === obs.id;
                    return (
                      <button
                        key={obs.id}
                        type="button"
                        className={`mnem-fact${marked ? " mnem-fact--marked" : ""}`}
                        aria-expanded={marked}
                        onClick={() => {
                          setExpandedFactId(obs.id);
                          setPanel({ mode: "entity", entityId: panel.entityId, markedPlace: idx });
                          ctrlRef.current?.mark(panel.entityId, idx, true);
                        }}
                      >
                        {obs.content}
                        <small>
                          {fmtDate(obs.created_at)}
                          {obs.channel ? `, from #${obs.channel}` : obs.source === "migrated" ? ", from setup" : ""}
                        </small>
                      </button>
                    );
                  })
                )}
              </section>
            )}
          </div>
        </aside>
      )}

      {/* Recall preview panel */}
      {panel.mode === "read" && (
        <aside className="mnem-panel" aria-label="Recall preview">
          <div className="mnem-panel-head">
            <div className="mnem-panel-head-left">
              <h2 className="mnem-title">What your assistant would recall</h2>
              <p className="mnem-subtitle">
                {panel.result.results.length === 0
                  ? "No matching facts for this message."
                  : `${panel.result.results.length} ${panel.result.results.length === 1 ? "fact" : "facts"} for this message, strongest first`}
              </p>
            </div>
            <button type="button" className="mnem-close-btn" aria-label="Close" onClick={closePanel}>
              ×
            </button>
          </div>
          <div className="mnem-panel-body">
            <section>
              {panel.result.results.length === 0 ? (
                <p className="mnem-subtitle">
                  Small talk and unmatched messages bring back nothing, so they do not crowd the context.
                </p>
              ) : (
                panel.result.results.map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    className="mnem-fact"
                    onClick={() => {
                      if (r.entity_id !== null) void loadEntity(r.entity_id, r.place);
                    }}
                  >
                    <span
                      className="w"
                      style={{ width: `${Math.max(8, Math.min(100, Math.round(r.score * 100)))}%` }}
                      aria-hidden="true"
                    />
                    {r.content}
                    <small>
                      {r.subject ? `${r.subject}, ` : ""}
                      {fmtDate(r.created_at)}
                    </small>
                  </button>
                ))
              )}
            </section>
          </div>
        </aside>
      )}
    </div>
  );
}
