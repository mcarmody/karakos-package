// Shared Discord message-flag helper (JS side of lib/discord_flags.py — keep
// the two in sync).
//
// Link previews are never wanted: every Karakos poster must suppress Discord's
// auto-generated URL unfurl on both message create and message edit.
//
// SUPPRESS_EMBEDS (Discord message flag bit 2, value 4) is defined by
// Discord's API reference as "do not include any embeds when serializing
// this message" — it hides EVERY embed on the message, including a
// caller-supplied `embeds` array (a rich embed built on purpose), not just
// the auto-generated URL unfurl. So this helper only sets the flag when the
// payload carries no non-empty `embeds` array; a payload with rich embeds
// is returned unchanged so those embeds keep rendering.
//
// That also means the flag must never be added on an edit of a message that
// already carries embeds, even if that particular PATCH body omits
// `embeds` — the flag applies to the whole message as Discord
// re-serializes it, not just to the fields present in the PATCH body.
// Callers editing an embed message should not call this helper at all for
// that request.
//
// Always OR this into any existing `flags` value already on the payload
// (e.g. SUPPRESS_NOTIFICATIONS = 4096) — never overwrite it.
//
// For discord.js send/edit calls, prefer `flags: MessageFlags.SuppressEmbeds`
// (ORed the same way) instead of this helper when already on discord.js,
// and only on calls that pass no embeds. This helper is for posters that
// talk to the Discord REST API directly (fetch/axios/etc), where there is
// no library enum to reach for.

export const SUPPRESS_EMBEDS = 1 << 2; // 4

export function withSuppressEmbeds(payload) {
  if (payload.embeds && payload.embeds.length > 0) {
    return payload;
  }
  payload.flags = (payload.flags || 0) | SUPPRESS_EMBEDS;
  return payload;
}
