/**
 * The one place sign-in may send someone back to: the secrets page, with at most
 * a valid name. An exact pattern, so `?next=` can never leave this site.
 */
const NEXT_RE = /^\/settings\/secrets(\?name=[a-z0-9][a-z0-9._-]{1,63})?$/;

export function safeNext(value: string | null | undefined): string | null {
  return value && NEXT_RE.test(value) ? value : null;
}
