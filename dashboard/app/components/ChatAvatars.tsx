import React from "react";

const RAYS = [
  "M135 610L457 530L510 615L162 710Z",
  "M60 967L552 685L604 770L112 1055Z",
  "M397 1092L644 838L698 922L467 1162Z",
];
const BRACE = "M278 72H705A154 154 0 0 1 859 226V238H760A60 60 0 0 0 705 178H460L552 332H859V435H495Z";
const FLIP = "translate(1826 0) scale(-1 1)";

/** The Karakos mark, as in docs/design/round-two. */
export function KarakosMark() {
  return (
    <svg className="chat-mark" viewBox="40 50 1746 1134" aria-hidden="true">
      <path d={BRACE} />
      <path d={BRACE} transform={FLIP} />
      <path fillRule="evenodd" d="M546 515H1280L913 1116ZM728 616L913 922L1098 616Z" />
      {RAYS.map((d) => (
        <path key={d} className="ray" d={d} />
      ))}
      {RAYS.map((d) => (
        <path key={`flip-${d}`} className="ray" d={d} transform={FLIP} />
      ))}
    </svg>
  );
}

export function AgentAvatar() {
  return (
    <span className="chat-av agent" aria-hidden="true">
      <KarakosMark />
    </span>
  );
}

/** A person's picture: their initial. The reader's own is plum, others teal. */
export function PersonAvatar({ name, own }: { name: string; own: boolean }) {
  return (
    <span className={own ? "chat-av" : "chat-av alt"} aria-hidden="true">
      {(name.trim().charAt(0) || "?").toUpperCase()}
    </span>
  );
}
