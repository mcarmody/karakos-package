/**
 * Follow one answer while it is written (/api/chat/stream): the text so far and
 * what the agent is doing. The history poll stays the record.
 */

export interface LiveAnswer {
  text: string;
  activity: string;
}

export function followAnswer(
  queueId: string,
  onChange: (answer: LiveAnswer) => void,
  onDone: () => void
): () => void {
  if (typeof EventSource === "undefined") return () => {};
  const source = new EventSource(`/api/chat/stream?message_id=${encodeURIComponent(queueId)}`);
  const answer: LiveAnswer = { text: "", activity: "" };
  source.onmessage = (event) => {
    let data: { chunk?: string; event?: { content?: string }; done?: boolean };
    try {
      data = JSON.parse(event.data);
    } catch {
      return;
    }
    if (data.chunk) answer.text += data.chunk;
    if (data.event?.content) answer.activity = data.event.content.split("\n")[0].slice(0, 120);
    if (data.done) {
      source.close();
      onDone();
      return;
    }
    onChange({ ...answer });
  };
  // The browser would reconnect and repeat the text from the start.
  source.onerror = () => source.close();
  return () => source.close();
}
