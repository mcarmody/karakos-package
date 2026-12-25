import LoginsScreen from "../../LoginsScreen";

/**
 * /logins/save/<askId>: the list with the Save sheet open, pre-filled from the login ask.
 * The page carries only the id; the screen reads the ask through GET /api/logins/asks/<askId>,
 * so no site, sign-in page or account sits in a link or in chat history.
 * Keyed on the id, so a second request opens its own sheet, not the one already used.
 */
export default async function SaveByAskPage({ params }: { params: Promise<{ askId: string }> }) {
  const { askId } = await params;
  return <LoginsScreen key={askId} askId={askId} />;
}
