/** Time words for the login screens, in the browser's own time zone. */

/** How long ago, from a unix time in seconds or milliseconds. */
export function ageLabel(createdAt: number, nowMs: number = Date.now()): string {
  const createdMs = createdAt > 1e12 ? createdAt : createdAt * 1000;
  const diff = Math.max(0, Math.floor((nowMs - createdMs) / 1000));
  if (diff < 60) return "just now";
  if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} h ago`;
  return `${Math.floor(diff / 86400)} d ago`;
}

/** "4:12 PM". */
export function clockLabel(d: Date): string {
  if (Number.isNaN(d.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", hour12: true }).formatToParts(d);
  const get = (type: Intl.DateTimeFormatPartTypes): string => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("hour")}:${get("minute")} ${get("dayPeriod").toUpperCase()}`;
}

/** The calendar day of a time, for "is this today". */
export function dayKey(d: Date): string {
  return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
}
