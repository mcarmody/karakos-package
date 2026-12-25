"use client";

import { useEffect, useRef, useState } from "react";
import { TRY_GIVE_UP_SECONDS, elapsedLabel, statusTone, toneColor, tryResultLine, tryStepLines } from "./lib/logins";
import { getTry, startTry, type TryState } from "./lib/loginsClient";
import { ERROR, NOTE } from "./fieldStyles";

export interface TryPanelProps {
  loginId: string;
  /** The login ask this Try answers: the server resolves it when the run starts. */
  askId?: string | null;
  /** The site's display name, for "Waiting for <site>" and "<Site> didn't answer". */
  name: string;
  /** What a signed-in result says, in place of the default line (a save that answers an ask). */
  signedInLine?: string;
  /** Called once when the run ends, with the final state. */
  onDone: (state: string) => void;
}

const POLL_MS = 1000;

/**
 * One Try: starts a run on mount, polls it every second and ends it with a
 * sentence. Mount it with a new `key` to run again. At 45 s it gives up and
 * says the site did not answer. Nothing here logs or keeps a password.
 */
export default function TryPanel({ loginId, askId = null, name, signedInLine, onDone }: TryPanelProps) {
  const [run, setRun] = useState<string | null>(null);
  const [progress, setProgress] = useState<TryState | null>(null);
  const [startError, setStartError] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [final, setFinal] = useState<{ state: string; message: string } | null>(null);
  const startedAt = useRef(Date.now());
  const doneRef = useRef(onDone);
  doneRef.current = onDone;

  // One POST per mount, even where React runs an effect twice (dev StrictMode).
  const started = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    startedAt.current = Date.now();
    void startTry(loginId, askId).then((res) => {
      if (!mounted.current) return;
      if (res.ok) setRun(res.data.run);
      else setStartError(true);
    });
  }, [loginId]);

  useEffect(() => {
    if (!run || final) return;
    let alive = true;
    const finish = (state: string, message: string) => {
      if (!alive) return;
      alive = false;
      setFinal({ state, message });
      doneRef.current(state);
    };
    const tick = window.setInterval(async () => {
      if (!alive) return;
      const ms = Date.now() - startedAt.current;
      setElapsed(ms);
      if (ms >= TRY_GIVE_UP_SECONDS * 1000) return finish("timeout", "");
      const res = await getTry(loginId, run);
      if (!alive) return;
      if (!res.ok) {
        // A run the server no longer knows (restart) or an unreachable server ends the same way: no answer.
        if (res.status === 404) finish("timeout", "");
        return;
      }
      setProgress(res.data);
      if (res.data.done && res.data.state) finish(res.data.state, res.data.site_message);
    }, POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(tick);
    };
  }, [run, final, loginId]);

  if (startError) {
    return <p role="alert" style={ERROR}>Could not start. Try again.</p>;
  }

  const clock = { fontVariantNumeric: "tabular-nums" as const };

  if (final) {
    return (
      <div role="status" aria-label="Try result" style={{ display: "grid", gap: 4 }}>
        <p style={{ margin: 0, fontWeight: 600, color: toneColor(statusTone(final.state)), overflowWrap: "anywhere" }}>
          {final.state === "signed_in" && signedInLine ? signedInLine : tryResultLine(final.state, name)}
        </p>
        {final.message && <p style={{ ...NOTE, overflowWrap: "anywhere" }}>{final.message.slice(0, 200)}</p>}
        <p style={{ ...NOTE, ...clock }}>{`Took ${elapsedLabel(elapsed)}`}</p>
      </div>
    );
  }

  return (
    <div role="status" aria-label="Trying the saved login" style={{ display: "grid", gap: 4 }}>
      <p style={{ margin: 0, overflowWrap: "anywhere" }}>{tryStepLines(progress?.step, name).join(" · ")}</p>
      <p style={{ ...NOTE, ...clock }}>{elapsedLabel(elapsed)}</p>
    </div>
  );
}
