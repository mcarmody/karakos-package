"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { announceWaitingFolders } from "@/app/components/useFolderNav";
import type { FolderLevel, FoldersView, SharedFolder } from "@/lib/foldersView";

const REFRESH_MS = 10000;
const LEVEL_WORDS: Record<FolderLevel, string> = { look: "Look only", change: "Look and change" };
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
  "September", "October", "November", "December"];

/** "since December 19", "since today"; the year only when it is another one. The date is the computer's. */
export function sinceText(since: string, now: Date = new Date()): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(since);
  if (!match) return "";
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])];
  if (!MONTHS[month - 1]) return "";
  if (year === now.getFullYear() && month === now.getMonth() + 1 && day === now.getDate()) return "since today";
  return `since ${MONTHS[month - 1]} ${day}${year === now.getFullYear() ? "" : `, ${year}`}`;
}

function StopSheet({ folder, assistant, busy, onKeep, onStop }: {
  folder: SharedFolder; assistant: string; busy: boolean; onKeep: () => void; onStop: () => void;
}) {
  const keep = useRef<HTMLButtonElement>(null);
  const keepRef = useRef(onKeep);
  keepRef.current = onKeep;
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    keep.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") keepRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      before?.focus?.();
    };
  }, []);
  // Portaled: a fixed element under the app shell is clipped in Safari.
  return createPortal(
    <div className="folders-page">
      <div className="folders-scrim" onClick={onKeep} />
      <div className="folders-sheet" role="dialog" aria-modal="true" aria-labelledby="folders-stop-title">
        <h2 id="folders-stop-title">Stop sharing {folder.name}?</h2>
        <p>{assistant} loses it now: the virtual machine restarts and its current work stops. Your files stay where they are.</p>
        <p>What {assistant} already copied or remembers stays with {assistant}.</p>
        <div className="folders-acts">
          <button ref={keep} type="button" className="folders-btn" onClick={onKeep}>Keep</button>
          <button type="button" className="folders-btn danger" disabled={busy} onClick={onStop}>Stop sharing</button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

export default function FoldersScreen({ assistantName = "" }: { assistantName?: string }) {
  const assistant = assistantName || "Your assistant";
  const [view, setView] = useState<FoldersView | null>(null);
  const [failed, setFailed] = useState<"" | "forbidden" | "error">("");
  const [problem, setProblem] = useState("");
  const [stopMount, setStopMount] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Not usePoll: it keeps answers in the browser's storage, where the next account would find the names.
  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/folders", { cache: "no-store" });
      if (res.status === 401) {
        window.location.href = "/login";
        return;
      }
      if (res.status === 403) {
        setView(null);
        setFailed("forbidden");
        return;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const next = (await res.json()) as FoldersView;
      setView(next);
      announceWaitingFolders(next.requests.length);
      setFailed("");
    } catch {
      setFailed("error");
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  const change = async (path: string, body: unknown) => {
    setBusy(true);
    setProblem("");
    try {
      const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        setProblem(res.status === 409 || res.status === 404 ? String(data.error) : "That did not work. Try again.");
      }
    } catch {
      setProblem("That did not work. Try again.");
    }
    await load();
    setBusy(false);
  };

  const heading = <h1>Shared folders</h1>;
  if (!view) {
    return (
      <div className="folders-page">
        {heading}
        <p className="folders-lead" role="status">
          {failed === "forbidden" ? "This account cannot see the shared folders."
            : failed ? "The shared folders could not be read. The page tries again." : "Loading."}
        </p>
      </div>
    );
  }
  if (!view.available) {
    return (
      <div className="folders-page">
        {heading}
        <p className="folders-lead">This installation shares no folders of a computer.</p>
      </div>
    );
  }

  const computer = view.computer || "the computer";
  const empty = view.folders.length === 0;
  const stopping = view.folders.find((f) => f.mount === stopMount && !f.stopping);
  return (
    <div className="folders-page">
      {heading}
      <p className="folders-lead">
        Karakos lives in a virtual machine on {computer}.{" "}
        {empty ? "It cannot open any folder of that computer." : "Of that computer, it can open only these folders."}
      </p>
      {failed === "error" ? <p className="folders-problem" role="status">This list may be old. The page tries again.</p> : null}
      {problem ? <p className="folders-problem" role="alert">{problem}</p> : null}

      {view.requests.map((r) => (
        <section className="folders-req" key={r.id}>
          <div>
            <h2>{r.agent} asks for {r.folder ?? "a folder"}</h2>
            <p>“{r.reason}”</p>
            <p>{LEVEL_WORDS[r.level]}. To answer, open Karakos on {computer}.</p>
          </div>
          <button type="button" className="folders-btn" disabled={busy}
            onClick={() => void change("/api/folders/refuse", { id: r.id })}>Refuse</button>
        </section>
      ))}

      {empty ? (
        <div className="folders-blank">
          <b>No folders shared</b>
          <span>{assistant} keeps the files that it makes in the virtual machine, and sends them to you in the chat.</span>
        </div>
      ) : (
        <ul className="folders-list">
          {view.folders.map((f) => (
            <li key={f.mount}>
              <span className="folders-icon" aria-hidden />
              <div>
                <b>{f.name}</b>
                <small>{[f.under, sinceText(f.since)].filter(Boolean).join(", ")}</small>
              </div>
              <span className={`folders-can ${f.level === "change" ? "edit" : ""}`}>{LEVEL_WORDS[f.level]}</span>
              {f.stopping ? (
                <span className="folders-stopping">Stops when the virtual machine restarts.</span>
              ) : (
                <button type="button" className="folders-btn" onClick={() => setStopMount(f.mount)}>Stop sharing</button>
              )}
            </li>
          ))}
        </ul>
      )}

      <section className="folders-note">
        <h2>To share another folder</h2>
        <p>
          Ask for it in the chat, for example: “Use my Invoices folder.” {assistant} sends you a request, and you answer
          it in the Karakos app on {computer}. There you can also choose Shared folders in the Karakos menu.
        </p>
      </section>

      {stopping ? (
        <StopSheet folder={stopping} assistant={assistant} busy={busy} onKeep={() => setStopMount(null)}
          onStop={() => {
            setStopMount(null);
            void change("/api/folders/stop", { mount: stopping.mount });
          }} />
      ) : null}
    </div>
  );
}
