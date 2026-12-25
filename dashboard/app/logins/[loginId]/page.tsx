import { ASK_ID_RE } from "@/lib/logins/asks";
import LoginsScreen from "../LoginsScreen";

const ID_RE = /^[0-9a-f]{24}$/;

/** /logins/<loginId>: one login, in place of the list on a phone and beside it on a wide screen. */
export default async function LoginPage({
  params,
  searchParams,
}: {
  params: Promise<{ loginId: string }>;
  searchParams: Promise<{ ask?: string | string[] }>;
}) {
  const { loginId } = await params;
  const { ask } = await searchParams;
  // A login ask's "Try again" links here with ?ask=<id>: only a single well-formed id is taken.
  const askId = typeof ask === "string" && ASK_ID_RE.test(ask) ? ask : null;
  return <LoginsScreen initialSelectedId={ID_RE.test(loginId) ? loginId : null} initialAskId={askId} />;
}
