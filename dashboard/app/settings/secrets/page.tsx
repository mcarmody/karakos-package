"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";

const NAME_RE = /^[a-z0-9][a-z0-9._-]{1,63}$/;

type Row = {
  name: string;
  modified: string;
  note?: string;
};

const field: React.CSSProperties = {
  width: "100%",
  padding: "0.55rem 0.7rem",
  borderRadius: 6,
  border: "1px solid var(--border)",
  background: "var(--bg-elevated)",
  color: "var(--text-primary)",
  fontSize: 14,
};

/** `?name=` pre-fills the name (only a valid one). A value is never read from the URL. */
export default function SecretsPage() {
  return (
    <Suspense>
      <SecretsForm />
    </Suspense>
  );
}

function SecretsForm() {
  const linked = useSearchParams().get("name") ?? "";
  const [rows, setRows] = useState<Row[] | null>(null);
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [note, setNote] = useState("");
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(() => {
    fetch("/api/settings/secrets", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => d && setRows(d.secrets))
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (!NAME_RE.test(linked)) return;
    setName(linked);
    setOverwrite(false);
  }, [linked]);
  useEffect(() => {
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, [load]);

  const exists = !!rows?.some((r) => r.name === name);
  const nameOk = NAME_RE.test(name);
  const canSave = nameOk && value.length > 0 && !busy && (!exists || overwrite);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!canSave) return;
    setBusy(true);
    setMsg(null);
    const body = { name, value, note, confirmOverwrite: exists && overwrite };
    // The value leaves component state as soon as it is handed to fetch.
    setValue("");
    try {
      const r = await fetch("/api/settings/secrets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok) {
        setMsg({ ok: true, text: `Saved ${name}` });
        setName("");
        setNote("");
        setOverwrite(false);
        load();
      } else {
        setMsg({ ok: false, text: d.error || "Save failed" });
      }
    } catch {
      setMsg({ ok: false, text: "Network error" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="p-4 max-w-2xl mx-auto">
      <h1 className="text-lg font-semibold mb-1" style={{ color: "var(--text-primary)" }}>
        Secrets
      </h1>
      <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
        Paste here, not in chat. Write-only.
      </p>

      <form
        onSubmit={save}
        autoComplete="off"
        className="rounded-lg border p-4 mb-4 flex flex-col gap-3"
        style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border)" }}
      >
        <label className="text-xs" style={{ color: "var(--text-secondary)" }}>
          Name
          <input
            style={{ ...field, marginTop: 4 }}
            value={name}
            onChange={(e) => {
              setName(e.target.value.trim());
              setOverwrite(false);
            }}
            placeholder="ai-gateway-key"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            aria-invalid={name !== "" && !nameOk}
          />
          {name !== "" && !nameOk && (
            <span style={{ color: "#ef4444" }}>Lowercase letters, digits, . _ - (2 to 64)</span>
          )}
        </label>
        <label className="text-xs" style={{ color: "var(--text-secondary)" }}>
          Value
          <input
            style={{ ...field, marginTop: 4 }}
            type="password"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            autoComplete="new-password"
            data-lpignore="true"
          />
        </label>
        <label className="text-xs" style={{ color: "var(--text-secondary)" }}>
          Note (optional)
          <input
            style={{ ...field, marginTop: 4 }}
            value={note}
            maxLength={200}
            onChange={(e) => setNote(e.target.value)}
          />
        </label>
        {exists && (
          <label className="text-xs flex items-center gap-2" style={{ color: "#f59e0b", overflowWrap: "anywhere" }}>
            <input type="checkbox" checked={overwrite} onChange={(e) => setOverwrite(e.target.checked)} />
            {name} exists. Overwrite it.
          </label>
        )}
        <div className="flex items-center gap-3">
          <button
            type="submit"
            disabled={!canSave}
            className="text-sm px-4 py-2 rounded"
            style={{
              background: "var(--accent)",
              color: "var(--on-accent)",
              opacity: canSave ? 1 : 0.4,
              cursor: canSave ? "pointer" : "not-allowed",
            }}
          >
            {busy ? "Saving" : "Save"}
          </button>
          {msg && (
            <span
              className="text-xs min-w-0"
              role="status"
              style={{ color: msg.ok ? "#22c55e" : "#ef4444", overflowWrap: "anywhere" }}
            >
              {msg.text}
            </span>
          )}
        </div>
      </form>

      <div
        className="rounded-lg border p-4"
        style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border)" }}
      >
        <h2 className="text-sm font-semibold mb-2" style={{ color: "var(--text-secondary)" }}>
          Stored
        </h2>
        {rows === null ? (
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>Loading</p>
        ) : rows.length === 0 ? (
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>None</p>
        ) : (
          rows.map((r, i) => (
            <div
              key={r.name}
              className="py-2 flex flex-col gap-0.5"
              style={{ borderTop: i ? "1px solid var(--border)" : "none" }}
            >
              <span className="text-sm" style={{ color: "var(--text-primary)", wordBreak: "break-all" }}>
                {r.name}
              </span>
              <span className="text-xs flex gap-3 flex-wrap">
                <span style={{ color: "var(--text-muted)" }}>{new Date(r.modified).toLocaleString()}</span>
              </span>
              {r.note && (
                <span className="text-xs" style={{ color: "var(--text-muted)", overflowWrap: "anywhere" }}>
                  {r.note}
                </span>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
}
