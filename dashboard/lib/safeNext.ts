/**
 * The only places sign-in may send someone back to: the secrets page with at most
 * a valid name, and the links a login ask carries. Exact patterns, so `?next=`
 * can never leave this site.
 */
const NEXT_RE =
  /^(\/settings\/secrets(\?name=[a-z0-9][a-z0-9._-]{1,63})?|\/logins(\/save\/ask-[0-9a-f]{6,32}|\/[0-9a-f]{24}(\?ask=ask-[0-9a-f]{6,32})?)?)$/;

export function safeNext(value: string | null | undefined): string | null {
  return value && NEXT_RE.test(value) ? value : null;
}
