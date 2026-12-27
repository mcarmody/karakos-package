/** Who the signed-in account speaks as. A limited account is never the owner. */
export function speaker(user: string | null, restricted: boolean): { name: string; id: string } {
  if (restricted && user) return { name: user, id: "0" };
  return { name: process.env.OWNER_NAME || "User", id: process.env.OWNER_DISCORD_ID || "0" };
}
