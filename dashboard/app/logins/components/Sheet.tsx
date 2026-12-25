"use client";

import { createPortal } from "react-dom";
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";

/** Drag the handle down past this many pixels to dismiss. */
export const SHEET_DISMISS_PX = 80;

export interface SheetProps {
  open: boolean;
  onClose: () => void;
  label: string;
  children?: ReactNode;
  /** Pinned under the body. The body scrolls and the footer stays in view. */
  footer?: ReactNode;
  /**
   * "auto" (default) is a bottom sheet, drawn where it is called. "full" runs from just below the
   * top safe area to the keyboard (or the bottom edge) and above 700 px wide becomes a centred card.
   * Both sizes are drawn through a portal to the body, so the dashboard's shell never clips or covers them.
   */
  size?: "auto" | "full";
  /** Pinned above the body, in place of the handle row. The grabber sits inside it. */
  header?: ReactNode;
}

export default function Sheet({ open, onClose, label, children, footer, size = "auto", header }: SheetProps) {
  const full = size === "full";
  const [dy, setDy] = useState(0);
  // A full sheet draws only once mounted on the client, so the portal target exists. Auto sheets never wait.
  const [mounted, setMounted] = useState(() => !full);
  // Height of the on-screen keyboard, from the visual viewport. Only a full sheet uses it.
  const [kb, setKb] = useState(0);
  const start = useRef<number | null>(null);
  const dialog = useRef<HTMLDivElement>(null);
  // The latest onClose. A parent that passes a new function each render must not re-run the focus effect below:
  // that would move focus off a textarea inside the sheet on every keystroke (the keyboard closes).
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    if (full) setMounted(true);
  }, [full]);

  useEffect(() => {
    if (!open || !full) return;
    const vv = window.visualViewport;
    if (!vv) return;
    const read = () => setKb(Math.max(0, Math.round(window.innerHeight - (vv.height + vv.offsetTop))));
    read();
    vv.addEventListener("resize", read);
    vv.addEventListener("scroll", read);
    return () => {
      vv.removeEventListener("resize", read);
      vv.removeEventListener("scroll", read);
    };
  }, [open, full]);

  useEffect(() => {
    if (!open || !mounted) return;
    const before = document.activeElement as HTMLElement | null;
    dialog.current?.focus();
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") closeRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      before?.focus?.();
    };
  }, [open, mounted]);

  if (!open) return null;

  const trapTab = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "Tab") return;
    const items = Array.from(
      dialog.current!.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], [role="slider"], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ),
    );
    if (items.length === 0) {
      e.preventDefault();
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement;
    if (e.shiftKey && (active === first || active === dialog.current)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && active === last) {
      e.preventDefault();
      first.focus();
    }
  };

  const down = (e: PointerEvent<HTMLDivElement>) => {
    start.current = e.clientY;
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    if (start.current !== null) setDy(Math.max(0, e.clientY - start.current));
  };
  const end = () => {
    if (start.current === null) return;
    start.current = null;
    if (dy > SHEET_DISMISS_PX) onClose();
    setDy(0);
  };
  // A header drag starts only off its controls, so Cancel and Add still tap.
  const headerDown = (e: PointerEvent<HTMLDivElement>) => {
    if ((e.target as Element).closest("button, a, input")) return;
    down(e);
  };

  const panel = full ? (
    <div
      ref={dialog}
      className="logins-sheet-full"
      role="dialog"
      aria-modal="true"
      aria-label={label}
      tabIndex={-1}
      onKeyDown={trapTab}
      style={{
        display: "flex", flexDirection: "column",
        ...(kb > 0 ? { bottom: kb, paddingBottom: 16 } : {}),
        transform: `translateY(${dy}px)`,
        transition: start.current === null ? "transform 0.2s" : "none",
      }}
    >
      {header ? (
        <div
          data-testid="sheet-header"
          onPointerDown={headerDown}
          onPointerMove={move}
          onPointerUp={end}
          onPointerCancel={end}
          style={{ position: "relative", flex: "none", margin: "0 -16px", touchAction: "none" }}
        >
          <span aria-hidden="true" style={{ position: "absolute", top: 5, left: "50%", transform: "translateX(-50%)", width: 36, height: 5, borderRadius: 999, background: "var(--line)" }} />
          {header}
        </div>
      ) : (
        <div
          data-testid="sheet-handle"
          onPointerDown={down}
          onPointerMove={move}
          onPointerUp={end}
          onPointerCancel={end}
          style={{ flex: "none", minHeight: 44, display: "flex", alignItems: "center", justifyContent: "center", touchAction: "none", cursor: "grab" }}
        >
          <span aria-hidden="true" style={{ width: 40, height: 5, borderRadius: 999, background: "var(--line)" }} />
        </div>
      )}
      <div
        data-testid="sheet-body"
        style={{ flex: "1 1 auto", minHeight: 0, overflowY: "auto", overscrollBehavior: "contain" }}
      >
        {children}
      </div>
    </div>
  ) : (
    <div
      ref={dialog}
      role="dialog"
      aria-modal="true"
      aria-label={label}
      tabIndex={-1}
      onKeyDown={trapTab}
      style={{
        position: "absolute", left: 0, right: 0, bottom: 0,
        maxHeight: "85%", overflowY: footer ? "hidden" : "auto",
        ...(footer ? { display: "flex", flexDirection: "column" as const } : {}),
        padding: "0 16px calc(var(--safe-bottom, 0px) + 16px)",
        background: "var(--surface)", color: "var(--ink)",
        borderRadius: "20px 20px 0 0",
        boxShadow: "0 -4px 24px rgba(0, 0, 0, 0.25)",
        transform: `translateY(${dy}px)`,
        transition: start.current === null ? "transform 0.2s" : "none",
        outline: "none",
      }}
    >
      <div
        data-testid="sheet-handle"
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={end}
        onPointerCancel={end}
        style={{ minHeight: 44, display: "flex", alignItems: "center", justifyContent: "center", touchAction: "none", cursor: "grab" }}
      >
        <span aria-hidden="true" style={{ width: 40, height: 5, borderRadius: 999, background: "var(--line)" }} />
      </div>
      {footer ? (
        <>
          <div data-testid="sheet-body" style={{ flex: "1 1 auto", minHeight: 0, overflowY: "auto" }}>
            {children}
          </div>
          <div data-testid="sheet-footer" style={{ flex: "none", background: "var(--surface)" }}>
            {footer}
          </div>
        </>
      ) : (
        children
      )}
    </div>
  );

  const node = (
    <div className="logins-scope" style={{ position: "fixed", inset: 0, zIndex: 100 }}>
      <div
        data-testid="sheet-backdrop"
        aria-hidden="true"
        onClick={onClose}
        style={{ position: "absolute", inset: 0, background: "rgba(0, 0, 0, 0.45)" }}
      />
      {panel}
    </div>
  );

  if (!mounted || typeof document === "undefined") return null;
  return createPortal(node, document.body);
}
