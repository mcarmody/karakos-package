// Deliberately broken. If tscheck reports PASS on this file, tscheck is lying.
export function widthOf(box: { w: number }): string {
  return box.w;
}
