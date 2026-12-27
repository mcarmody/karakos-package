export type MemoryTab = "map" | "list" | "how";

export const TABS: { id: MemoryTab; label: string }[] = [
  { id: "map", label: "Map" },
  { id: "list", label: "List" },
  { id: "how", label: "How it works" },
];

/** The list page keeps its view in these, so a link or reload carrying one is for the list. */
export const LIST_PARAMS = ["q", "kind", "state", "entity", "domain"] as const;

export function initialTabFor(params: { get(name: string): string | null }): MemoryTab {
  const tab = params.get("tab");
  if (tab === "map" || tab === "list" || tab === "how") return tab;
  return LIST_PARAMS.some((p) => params.get(p)) ? "list" : "map";
}
