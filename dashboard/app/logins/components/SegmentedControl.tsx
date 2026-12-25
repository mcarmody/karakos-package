"use client";

import { useRef, type KeyboardEvent } from "react";

export interface SegmentOption {
  value: string;
  label: string;
}

export interface SegmentedControlProps {
  label: string;
  options: SegmentOption[];
  value: string;
  onChange: (value: string) => void;
  /** "compact" is smaller, same touch-safe layout. */
  size?: "regular" | "compact";
}

export default function SegmentedControl({ label, options, value, onChange, size = "regular" }: SegmentedControlProps) {
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const compact = size === "compact";

  const onKeyDown = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const j = (i + step + options.length) % options.length;
    onChange(options[j].value);
    refs.current[j]?.focus();
  };

  return (
    <div
      role="tablist"
      aria-label={label}
      style={{
        display: "flex",
        flexWrap: "wrap",
        gap: 2,
        padding: compact ? 2 : 3,
        borderRadius: compact ? 10 : 14,
        background: "var(--surface-2)",
      }}
    >
      {options.map((o, i) => {
        const selected = o.value === value;
        return (
          <button
            key={o.value}
            ref={(el) => { refs.current[i] = el; }}
            type="button"
            role="tab"
            aria-selected={selected}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(o.value)}
            onKeyDown={(e) => onKeyDown(e, i)}
            style={{
              font: "inherit",
              ...(compact
                ? { flex: "0 0 auto", minHeight: 30, padding: "0 12px", fontSize: "0.8em", borderRadius: 8 }
                : { flex: "1 1 auto", minWidth: "min-content", minHeight: 44, padding: "0 8px", borderRadius: 11 }),
              overflowWrap: "normal", wordBreak: "normal", hyphens: "manual",
              border: 0,
              background: selected ? "var(--surface)" : "transparent",
              color: selected ? "var(--ink)" : "var(--ink-2)",
              fontWeight: selected ? 600 : 400,
              boxShadow: selected ? "0 1px 2px rgba(0, 0, 0, 0.15)" : "none",
            }}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}
