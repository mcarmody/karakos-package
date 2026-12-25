import LoginsScreen from "../LoginsScreen";

type Search = Promise<Record<string, string | string[] | undefined>>;

const one = (v: string | string[] | undefined): string => (typeof v === "string" ? v : "");

/**
 * /logins/new: a blank Save sheet. It takes ?site=<site_key>&url=<sign-in page>&for=<account|both>,
 * so a link can pre-fill it. `for` is only a hint.
 */
export default async function NewLoginPage({ searchParams }: { searchParams: Search }) {
  const q = await searchParams;
  return <LoginsScreen initialSave={{ site: one(q.site), url: one(q.url), for: one(q.for) }} />;
}
