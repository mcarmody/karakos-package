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
import { errorMessage } from "@/lib/memoryView";
import { createMap, GROUPS, type EngineHoverEvent, type MapController, type MapGroupName } from "./mapEngine";
import { isFresh, type Loaded } from "./MemoryShell";

const FACT_PAGE = 50;
const SHOWN_CONNECTIONS = 4;
const NARROW = 1024;

type Panel =
  | { mode: "none" }
  | { mode: "entity"; id: number; marked: number | null }
  | { mode: "read"; message: string; result: RecallPreviewResult | null; error: boolean };

interface Entity {
  id: number;
  detail: EntityDetail | null;
  facts: Observation[];
  next: string | null;
  loading: boolean;
  error: boolean;
}

/** "December 23", with the year once it is not this one. */
export function factDate(raw: string | null | undefined, now: Date = new Date()): string {
  const at = raw ? new Date(raw.includes("T") ? raw : `${raw.replace(" ", "T")}Z`) : null;
  if (!at || Number.isNaN(at.getTime())) return "Date unknown";
  const year = at.getFullYear() === now.getFullYear() ? undefined : ("numeric" as const);
  return at.toLocaleDateString("en-US", { month: "long", day: "numeric", year });
}

const plural = (n: number, one: string) => `${n.toLocaleString("en-US")} ${n === 1 ? one : `${one}s`}`;
const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const dot = (group: string) => `mnem-dot mnem-dot--${group.toLowerCase()}`;

async function getJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, { cache: "no-store", ...init });
  if (!res.ok) throw new Error(String(res.status));
  return (await res.json()) as T;
}

/** Pages of an entity's facts, newest first, until dot `place` is among them. */
async function loadFacts(id: number, place: number, cursor: string | null) {
  const facts: Observation[] = [];
  let next = cursor;
  do {
    const after = next ? `&cursor=${encodeURIComponent(next)}` : "";
    const page = await getJson<ObservationPage>(`/api/memory/observations?entity=${id}&limit=${FACT_PAGE}${after}`);
    facts.push(...page.observations);
    next = page.next;
  } while (next && facts.length <= place);
  return { facts, next };
}

export default function MemoryMap({ map, assistantName }: { map: Loaded<GraphMap>; assistantName: string }) {
  const data = map.data;
  const stageRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const ctrlRef = useRef<MapController | null>(null);
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const flownRef = useRef<number | null>(null);
  const requestRef = useRef(0);

  const [panel, setPanel] = useState<Panel>({ mode: "none" });
  const [entity, setEntity] = useState<Entity | null>(null);
  const [query, setQuery] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const [choice, setChoice] = useState(0);
  const [group, setGroup] = useState<MapGroupName | null>(null);
  const [hover, setHover] = useState<EngineHoverEvent | null>(null);
  const [allLinks, setAllLinks] = useState(false);
  const [cursorId, setCursorId] = useState<number | null>(null);

  const byId = useMemo(() => new Map((data?.entities ?? []).map((e) => [e.id, e])), [data]);
  const linkCount = useMemo(() => {
    const n = new Map<number, number>();
    for (const l of data?.links ?? []) {
      n.set(l.source, (n.get(l.source) ?? 0) + 1);
      n.set(l.target, (n.get(l.target) ?? 0) + 1);
    }
    return n;
  }, [data]);
  // the order of the keyboard list: most facts first, as the eye finds them
  const listed = useMemo(
    () => [...(data?.entities ?? [])].sort((a, b) => b.facts - a.facts || a.name.localeCompare(b.name)),
    [data]
  );

  const openEntity = useCallback(async (id: number, place: number | null = null) => {
    const request = ++requestRef.current;
    setPanel({ mode: "entity", id, marked: place });
    setAllLinks(false);
    setMenuOpen(false);
    setEntity({ id, detail: null, facts: [], next: null, loading: true, error: false });
    try {
      const [detail, page] = await Promise.all([
        getJson<EntityDetail>(`/api/memory/entities/${id}`),
        loadFacts(id, place ?? 0, null),
      ]);
      if (request === requestRef.current) setEntity({ id, detail, ...page, loading: false, error: false });
    } catch {
      if (request === requestRef.current) {
        setEntity({ id, detail: null, facts: [], next: null, loading: false, error: true });
      }
    }
  }, []);

  const olderFacts = async () => {
    if (!entity?.next) return;
    const request = requestRef.current;
    const page = await loadFacts(entity.id, 0, entity.next).catch(() => null);
    if (page && request === requestRef.current) {
      setEntity((e) => e && { ...e, facts: [...e.facts, ...page.facts], next: page.next });
    }
  };

  const recall = useCallback(async (message: string) => {
    const text = message.trim();
    if (!text) return;
    const request = ++requestRef.current;
    setMenuOpen(false);
    setPanel({ mode: "read", message: text, result: null, error: false });
    try {
      const result = await getJson<RecallPreviewResult>("/api/memory/recall-preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      });
      if (request === requestRef.current) setPanel({ mode: "read", message: text, result, error: false });
    } catch {
      if (request === requestRef.current) setPanel({ mode: "read", message: text, result: null, error: true });
    }
  }, []);

  const close = useCallback(() => {
    requestRef.current++;
    setPanel({ mode: "none" });
    setEntity(null);
    const opener = openerRef.current;
    openerRef.current = null;
    if (opener?.isConnected) opener.focus();
  }, []);

  const openerIsHere = () => {
    const active = document.activeElement;
    if (panel.mode === "none" && active instanceof HTMLElement) openerRef.current = active;
  };

  // The canvas engine lives as long as the data it draws.
  const hasNodes = !!data?.entities.length;
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !data || !data.entities.length) return;
    const ctrl = createMap(
      canvas,
      {
        nodes: data.entities,
        links: data.links,
        homeZoom: isFresh(data) ? (window.innerWidth < NARROW ? 3 : 4.2) : undefined,
      },
      {
        select: (id) => (id === null ? close() : void openEntity(id)),
        fact: (id, place) => void openEntity(id, place),
        hover: setHover,
      }
    );
    ctrlRef.current = ctrl;
    flownRef.current = null;
    return () => {
      ctrl.destroy();
      ctrlRef.current = null;
    };
  }, [data, close, openEntity]);

  // Show on the canvas what the panel is about.
  useEffect(() => {
    const ctrl = ctrlRef.current;
    if (!ctrl || !data) return;
    const open = panel.mode !== "none";
    const narrow = window.innerWidth < NARROW;
    const height = canvasRef.current?.clientHeight ?? 0;
    ctrl.setInsets({ top: 70, right: open && !narrow ? 380 : 0, bottom: open && narrow ? height * 0.56 : 70, left: 0 });
    if (panel.mode === "entity") {
      ctrl.light(null);
      // fly once per entity; marking a fact of the same one must not undo its own flight
      ctrl.select(panel.id, flownRef.current !== panel.id);
      flownRef.current = panel.id;
      if (panel.marked !== null) ctrl.mark(panel.id, panel.marked, true);
      return;
    }
    flownRef.current = null;
    ctrl.select(null, false);
    if (panel.mode !== "read" || !panel.result) {
      ctrl.light(null);
      return;
    }
    const lit = new Map<number, number>();
    for (const r of panel.result.results) {
      if (r.map_entity !== null) lit.set(r.map_entity, Math.max(lit.get(r.map_entity) ?? 0, r.score));
    }
    ctrl.light({
      entities: [...lit],
      facts: panel.result.results.map((r) => ({ entity: r.map_entity, place: r.place, relevance: r.score })),
      links: data.links.filter((l) => lit.has(l.source) && lit.has(l.target)).map((l) => [l.source, l.target]),
    });
  }, [panel, data]);

  useEffect(() => {
    ctrlRef.current?.only(group);
  }, [group, data]);

  // A panel that opened takes the keyboard with it.
  const panelKey = panel.mode === "entity" ? `e${panel.id}` : panel.mode === "read" ? `r${panel.message}` : "";
  useEffect(() => {
    if (panelKey) headingRef.current?.focus({ preventScroll: true });
  }, [panelKey]);

  const names = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? listed.filter((e) => e.name.toLowerCase().includes(q)).slice(0, 6) : [];
  }, [listed, query]);

  // names first, so Enter on a name opens it; anything else is tried as a message
  const options: ({ entity: MapEntity } | { entity: null })[] = query.trim()
    ? [...names.map((e) => ({ entity: e })), { entity: null }]
    : [];

  const pick = (option: (typeof options)[number] | undefined) => {
    setMenuOpen(false);
    if (option?.entity) void openEntity(option.entity.id);
    else void recall(query);
  };

  const onSearchKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setMenuOpen(true);
      const by = e.key === "ArrowDown" ? 1 : -1;
      setChoice((i) => (options.length ? (i + by + options.length) % options.length : 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      openerIsHere();
      if (query.trim()) pick(options[choice]);
    } else if (e.key === "Escape" && menuOpen) {
      e.stopPropagation();
      setMenuOpen(false);
    }
  };

  const onListKey = (e: React.KeyboardEvent<HTMLUListElement>) => {
    const at = Math.max(0, listed.findIndex((x) => x.id === cursorId));
    const to =
      e.key === "ArrowDown" ? Math.min(at + 1, listed.length - 1)
      : e.key === "ArrowUp" ? Math.max(at - 1, 0)
      : e.key === "Home" ? 0
      : e.key === "End" ? listed.length - 1
      : null;
    if (to === null) return;
    e.preventDefault();
    e.currentTarget.querySelectorAll("button")[to]?.focus();
  };

  if (map.loading) {
    return (
      <div className="mnem">
        <div className="mnem-center" role="status">
          <p>Loading the map…</p>
          <div className="mnem-progress mnem-progress--center" aria-hidden="true">
            <div className="mnem-progress-bar" />
          </div>
        </div>
      </div>
    );
  }

  if (map.error !== null || !data) {
    return (
      <div className="mnem">
        <div className="mnem-center" role="alert">
          <p>{map.error === 503 || map.error === 403 ? errorMessage(map.error) : "The map did not load."}</p>
          <button type="button" className="mnem-retry-btn mnem-center-action" onClick={map.reload}>
            Try again
          </button>
        </div>
      </div>
    );
  }

  const tabStop = cursorId !== null && byId.has(cursorId) ? cursorId : listed[0]?.id;
  const open = panel.mode !== "none";
  const hovered = hover ? byId.get(hover.entity) : undefined;
  const shownFacts = panel.mode === "entity" && entity?.id === panel.id ? entity : null;
  const subject = panel.mode === "entity" ? byId.get(panel.id) : undefined;
  const links = shownFacts?.detail?.neighbors ?? [];
  const entityName = shownFacts?.detail?.entity.name ?? subject?.name ?? "";

  return (
    <div
      ref={stageRef}
      className={`mnem${open ? " mnem--open" : ""}`}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) close();
      }}
    >
      <canvas ref={canvasRef} className="mnem-canvas" aria-hidden="true" />

      {!hasNodes && (
        <div className="mnem-center">
          <p>No facts yet. The map grows as you talk.</p>
        </div>
      )}

      <div className="mnem-search-wrap">
        <div className="mnem-search-box">
          <input
            type="text"
            className="mnem-search-input"
            role="combobox"
            aria-label="Find a name, or try a message"
            aria-autocomplete="list"
            aria-expanded={menuOpen && options.length > 0}
            aria-controls="mnem-options"
            aria-activedescendant={menuOpen && options.length ? `mnem-option-${choice}` : undefined}
            placeholder="Find a name, or try a message"
            maxLength={2000}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setChoice(0);
              setMenuOpen(true);
            }}
            onBlur={() => setMenuOpen(false)}
            onKeyDown={onSearchKey}
          />
          {query && (
            <button
              type="button"
              className="mnem-clear-btn"
              aria-label="Clear search"
              onClick={() => {
                setQuery("");
                setMenuOpen(false);
                if (panel.mode === "read") close();
              }}
            >
              ×
            </button>
          )}
        </div>
        <ul id="mnem-options" className="mnem-menu" role="listbox" hidden={!menuOpen || !options.length}>
          {options.map((option, i) => (
            <li
              key={option.entity?.id ?? "message"}
              id={`mnem-option-${i}`}
              role="option"
              aria-selected={i === choice}
              className={`mnem-menu-item${option.entity ? "" : " mnem-menu-read"}`}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => pick(option)}
            >
              {option.entity ? (
                <>
                  <span className={dot(option.entity.group)} aria-hidden="true" />
                  <span className="mnem-menu-name">{option.entity.name}</span>
                  <span className="mnem-menu-count">{plural(option.entity.facts, "fact")}</span>
                </>
              ) : (
                <span className="mnem-menu-name">What would {assistantName} recall for this?</span>
              )}
            </li>
          ))}
        </ul>
      </div>

      {/* The map as text: one tab stop, arrows move, Enter opens. Shown while it has the keyboard. */}
      {hasNodes && (
        <nav className="mnem-names" aria-label="Names on the map">
          <p>
            {plural(data.total_entities, "name")} and {plural(data.total_facts, "fact")}. Arrow keys move, Enter
            opens.
          </p>
          <ul onKeyDown={onListKey}>
            {listed.map((e) => (
              <li key={e.id}>
                <button
                  type="button"
                  tabIndex={e.id === tabStop ? 0 : -1}
                  onFocus={() => {
                    setCursorId(e.id);
                    if (panel.mode === "none") ctrlRef.current?.select(e.id);
                  }}
                  onBlur={() => {
                    if (panel.mode === "none") ctrlRef.current?.select(null, false);
                  }}
                  onClick={(event) => {
                    openerRef.current = event.currentTarget;
                    void openEntity(e.id);
                  }}
                >
                  <span className={dot(e.group)} aria-hidden="true" />
                  <span className="mnem-menu-name">{e.name}</span>
                  <span className="mnem-menu-count">
                    <span className="sr-only">{e.group}, </span>
                    {plural(e.facts, "fact")}
                    <span className="sr-only">, {plural(linkCount.get(e.id) ?? 0, "connection")}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </nav>
      )}

      {hover && hovered && !open && (
        <div
          className="mnem-hover"
          style={{ left: Math.min(hover.x + 14, (stageRef.current?.clientWidth ?? 900) - 200), top: Math.max(12, hover.y - 12) }}
          aria-hidden="true"
        >
          <div className="mnem-hover-title">{hovered.name}</div>
          <div className="mnem-hover-sub">
            {hovered.group}, {plural(hovered.facts, "fact")}
          </div>
        </div>
      )}

      <div className="mnem-bottom-left">
        {!open && hasNodes && (
          <p className="mnem-hint">
            {isFresh(data)
              ? "Each dot is one fact that you gave in setup. The map grows as you talk."
              : "Each dot is one fact. The newest is in the center."}
            {data.omitted > 0 &&
              ` The map shows the ${data.entities.length.toLocaleString("en-US")} with the most facts; ${data.omitted.toLocaleString("en-US")} are left out.`}
          </p>
        )}
        <div className="mnem-groups-row">
          <div className="mnem-groups" role="group" aria-label="Show one group">
            {GROUPS.map((g) => (
              <button
                key={g.name}
                type="button"
                className="mnem-pill-wrap"
                aria-pressed={group === g.name}
                onClick={() => setGroup((cur) => (cur === g.name ? null : g.name))}
              >
                <span className="mnem-pill">
                  <span className={dot(g.name)} aria-hidden="true" />
                  {g.name}
                </span>
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className={`mnem-zoom${open ? " mnem-zoom--shifted" : ""}`}>
        <button type="button" className="mnem-ctrl-btn mnem-zoom-step" aria-label="Zoom in" onClick={() => ctrlRef.current?.zoom(1.35)}>
          +
        </button>
        <button type="button" className="mnem-ctrl-btn mnem-zoom-step" aria-label="Zoom out" onClick={() => ctrlRef.current?.zoom(1 / 1.35)}>
          −
        </button>
        <button type="button" className="mnem-ctrl-btn" onClick={() => ctrlRef.current?.fit()}>
          Whole map
        </button>
      </div>

      {panel.mode === "entity" && (
        <aside className="mnem-panel" aria-label={entityName}>
          <div className="mnem-panel-head">
            <div className="mnem-panel-head-left">
              <h2 ref={headingRef} tabIndex={-1} className="mnem-title">
                {entityName || "Loading…"}
              </h2>
              <p className="mnem-subtitle">
                {capital(shownFacts?.detail?.entity.kind ?? subject?.kind ?? "thing")}
                {subject && `, ${plural(subject.facts, "fact")}`}
                {shownFacts?.detail && `, ${plural(links.length, "connection")}`}
              </p>
            </div>
            <button type="button" className="mnem-close-btn" aria-label="Close" onClick={close}>
              ×
            </button>
          </div>
          <div className="mnem-panel-body">
            {(!shownFacts || shownFacts.loading) && (
              <p className="mnem-subtitle" role="status">
                Loading…
              </p>
            )}
            {shownFacts?.error && (
              <div role="alert">
                <p className="mnem-subtitle">The facts did not load.</p>
                <button type="button" className="mnem-retry-btn" onClick={() => void openEntity(panel.id, panel.marked)}>
                  Try again
                </button>
              </div>
            )}
            {links.length > 0 && (
              <section>
                <h3 className="mnem-section-label">Connections</h3>
                <ul className="mnem-links">
                  {(allLinks ? links : links.slice(0, SHOWN_CONNECTIONS)).map((n) => {
                    const other = (
                      <button type="button" className="mnem-link-btn" onClick={() => void openEntity(n.id)}>
                        {n.name}
                      </button>
                    );
                    const relation = n.relation.replace(/_/g, " ");
                    return (
                      <li key={`${n.direction}-${n.id}-${n.relation}`} className="mnem-link-row">
                        {n.direction === "out" ? (
                          <>
                            <span className="mnem-rel">{relation}</span>
                            {other}
                          </>
                        ) : (
                          <>
                            {other}
                            <span className="mnem-rel">
                              {relation} {entityName}
                            </span>
                          </>
                        )}
                      </li>
                    );
                  })}
                  {links.length > SHOWN_CONNECTIONS && !allLinks && (
                    <li className="mnem-link-row">
                      <button type="button" className="mnem-link-btn" onClick={() => setAllLinks(true)}>
                        All {links.length} connections
                      </button>
                    </li>
                  )}
                </ul>
              </section>
            )}
            {shownFacts && !shownFacts.loading && !shownFacts.error && (
              <section>
                <h3 className="mnem-section-label">Facts, newest first</h3>
                {shownFacts.facts.length === 0 && <p className="mnem-subtitle">No facts yet.</p>}
                {shownFacts.facts.map((fact, i) => {
                  const marked = panel.marked === i;
                  return (
                    <button
                      key={fact.id}
                      type="button"
                      className={`mnem-fact${marked ? " mnem-fact--marked" : ""}`}
                      aria-pressed={marked}
                      ref={(el) => {
                        if (marked) el?.scrollIntoView?.({ block: "nearest" });
                      }}
                      onClick={() => setPanel({ mode: "entity", id: panel.id, marked: marked ? null : i })}
                    >
                      {fact.content}
                      <small>
                        {factDate(fact.created_at)}
                        {fact.channel ? `, from #${fact.channel}` : ""}
                        {marked && fact.agent ? `, noted by ${fact.agent}` : ""}
                      </small>
                    </button>
                  );
                })}
                {shownFacts.next && (
                  <button type="button" className="mnem-retry-btn" onClick={() => void olderFacts()}>
                    Older facts
                  </button>
                )}
              </section>
            )}
          </div>
        </aside>
      )}

      {panel.mode === "read" && (
        <aside className="mnem-panel" aria-label="Recall preview">
          <div className="mnem-panel-head">
            <div className="mnem-panel-head-left">
              <h2 ref={headingRef} tabIndex={-1} className="mnem-title">
                What {assistantName} would recall
              </h2>
              <p className="mnem-subtitle" role="status">
                {panel.error
                  ? "That did not work."
                  : !panel.result
                    ? "Looking…"
                    : panel.result.override
                      ? "This install has its own recall source."
                      : panel.result.results.length === 0
                        ? "Nothing for this message"
                        : `${plural(panel.result.results.length, "fact")} for this message, strongest first`}
              </p>
            </div>
            <button type="button" className="mnem-close-btn" aria-label="Close" onClick={close}>
              ×
            </button>
          </div>
          <div className="mnem-panel-body">
            {panel.error && (
              <button type="button" className="mnem-retry-btn" onClick={() => void recall(panel.message)}>
                Try again
              </button>
            )}
            {panel.result && (
              <section>
                {panel.result.results.map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    className="mnem-fact"
                    disabled={r.map_entity === null}
                    onClick={() => r.map_entity !== null && void openEntity(r.map_entity, r.place)}
                  >
                    <span className="w" style={{ width: `${Math.max(8, Math.round(r.score * 100))}%` }} aria-hidden="true" />
                    {r.content}
                    <small>
                      {r.subject ? `${r.subject}, ` : ""}
                      {factDate(r.created_at)}
                      {r.private ? ". Private: only in private channels" : ""}
                    </small>
                  </button>
                ))}
              </section>
            )}
          </div>
        </aside>
      )}
    </div>
  );
}
