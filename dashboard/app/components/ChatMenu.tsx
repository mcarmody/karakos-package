"use client";

/** A menu with keyboard control: arrows, Home, End, Escape. */

import React, { useEffect, useRef } from "react";

export function ChatMenu({
  label,
  className,
  onClose,
  children,
}: {
  label: string;
  className?: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const items = () =>
    Array.from(ref.current?.querySelectorAll<HTMLButtonElement>("button[role='menuitem']") ?? []);

  useEffect(() => {
    items()[0]?.focus();
  }, []);

  return (
    <div
      ref={ref}
      className={`chat-menu ${className ?? ""}`}
      role="menu"
      aria-label={label}
      onKeyDown={(e) => {
        const buttons = items();
        const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
        const to: Record<string, number> = {
          ArrowDown: at + 1,
          ArrowUp: at - 1,
          Home: 0,
          End: buttons.length - 1,
        };
        if (e.key === "Escape") {
          e.preventDefault();
          onClose();
        } else if (e.key in to && buttons.length) {
          e.preventDefault();
          buttons[(to[e.key] + buttons.length) % buttons.length].focus();
        }
      }}
    >
      {children}
    </div>
  );
}
