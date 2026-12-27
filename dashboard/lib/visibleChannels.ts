/**
 * The one place that decides which chat channels an account may see. The
 * history, file, attachment, turn card, stop, channel list, stream and send
 * routes all ask here; a channel id that is not in the answer is refused.
 */

import { agentFetch, sessionUser } from "@/lib/api";
import { agentAllowed, permissionsFor, type AccountPermissions } from "@/lib/permissions";

/** Channel id of the direct conversation with an agent that has no channel. */
export const DIRECT_PREFIX = "agent:";

export interface ChatAgent {
  name: string;
  label: string;
  paused: { reason: string; until: number | null } | null;
  restarting: boolean;
  busy: boolean;
  dashboard_chat: boolean;
  shards: string[];
}

export interface ChatChannel {
  id: string;
  name: string;
  default_agent: string;
  description: string;
  /** A conversation with an agent only: nothing of it is in Discord. */
  direct: boolean;
  missing_manage_webhooks: boolean;
}

export interface ChatOverview {
  channels: ChatChannel[];
  agents: ChatAgent[];
  discord_outage_since: number | null;
  webhook_missing_perm_message: string;
}

export interface VisibleChat extends ChatOverview {
  user: string | null;
  perms: AccountPermissions;
  restricted: boolean;
  channel(id: string): ChatChannel | undefined;
  /** The agent a shard id belongs to. */
  agentOf(shard: string): string;
  mayUseAgent(shard: string): boolean;
}

interface ServerOverview {
  channels?: Array<Partial<ChatChannel> & { is_private?: boolean }>;
  agents?: Array<Partial<ChatAgent>>;
  discord_outage_since?: number | null;
  webhook_missing_perm_message?: string;
}

/** What this account may see, or null when the agent server does not answer. */
export async function visibleChannels(session: string | undefined): Promise<VisibleChat | null> {
  const user = sessionUser(session);
  const perms = permissionsFor(user);
  const restricted = perms.agents !== "*";

  let data: ServerOverview;
  try {
    const res = await agentFetch("/chat/channels", { cache: "no-store" });
    if (!res.ok) return null;
    data = (await res.json()) as ServerOverview;
  } catch {
    return null;
  }

  const allAgents: ChatAgent[] = (data.agents ?? []).map((a) => ({
    name: String(a.name ?? ""),
    label: String(a.label || a.name || ""),
    paused: a.paused ?? null,
    restarting: Boolean(a.restarting),
    busy: Boolean(a.busy),
    dashboard_chat: a.dashboard_chat !== false,
    shards: Array.isArray(a.shards) ? a.shards.map(String) : [],
  }));
  const agentOf = (shard: string) =>
    allAgents.find((a) => a.shards.includes(shard))?.name ?? shard;
  const mayUseAgent = (shard: string) => agentAllowed(perms, agentOf(shard));

  const configured = data.channels ?? [];
  const channels: ChatChannel[] = configured
    .filter((c) => {
      if (!c.id) return false;
      if (!restricted) return true;
      return !c.is_private && agentAllowed(perms, c.default_agent ?? "");
    })
    .map((c) => ({
      id: String(c.id),
      name: String(c.name ?? ""),
      default_agent: String(c.default_agent ?? ""),
      description: String(c.description ?? ""),
      direct: false,
      missing_manage_webhooks: Boolean(c.missing_manage_webhooks),
    }));
  // An agent without a Discord channel can still be reached.
  for (const a of allAgents) {
    if (!a.dashboard_chat || !agentAllowed(perms, a.name)) continue;
    if (configured.some((c) => c.default_agent === a.name)) continue;
    channels.push({
      id: `${DIRECT_PREFIX}${a.name}`,
      name: a.label,
      default_agent: a.name,
      description: "",
      direct: true,
      missing_manage_webhooks: false,
    });
  }

  return {
    user,
    perms,
    restricted,
    channels,
    agents: allAgents.filter((a) => agentAllowed(perms, a.name)),
    discord_outage_since: data.discord_outage_since ?? null,
    webhook_missing_perm_message: data.webhook_missing_perm_message || "",
    channel: (id: string) => channels.find((c) => c.id === id),
    agentOf,
    mayUseAgent,
  };
}

/**
 * May this account read a message_queue row (a stream, a result, a file)?
 * Only limited accounts are held to channels here; the agent check is for all.
 */
export async function queueRowAllowed(
  session: string | undefined,
  row: { agent?: string | null; channel_id?: string | null }
): Promise<boolean> {
  const perms = permissionsFor(sessionUser(session));
  if (perms.agents === "*") return true;
  const view = await visibleChannels(session);
  if (!view) return false;
  if (!view.mayUseAgent(row.agent || "")) return false;
  const channelId = String(row.channel_id ?? "");
  return channelId === "" || channelId === "0" || Boolean(view.channel(channelId));
}

export const unreachable = () =>
  Response.json({ error: "The agent server does not answer" }, { status: 503 });

export const forbidden = () => Response.json({ error: "Forbidden" }, { status: 403 });
