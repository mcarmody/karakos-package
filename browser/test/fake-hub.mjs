// Fake dashboard for the fill tests: the release route's contract and the outcome report.
// Fixture strings only (fixture-marker-7f3a); nothing here talks to a real service.
import crypto from "node:crypto";
import http from "node:http";

const sha = (s) => crypto.createHash("sha256").update(String(s)).digest();

export async function startFakeHub({ token }) {
  const logins = new Map();
  const hits = { release: 0, result: 0 };
  const requests = [];
  let down = false;
  let reportOn = false;
  let released = 0;
  const key = (siteKey, who) => `${siteKey}|${who}`;

  const reply = (res, code, obj) => {
    res.writeHead(code, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(JSON.stringify(obj));
  };
  const empty404 = (res) => {
    res.writeHead(404, { "Cache-Control": "no-store" });
    res.end();
  };

  const server = http.createServer((req, res) => {
    if (down) return req.socket.destroy();
    let raw = "";
    req.on("data", (c) => (raw += c));
    req.on("end", () => {
      let body = null;
      try {
        body = JSON.parse(raw);
      } catch {}
      const route = (req.url || "").split("?")[0];
      requests.push({ route, headers: { ...req.headers }, body });
      const auth = String(req.headers.authorization || "");
      const authOk =
        auth.startsWith("Bearer ") && crypto.timingSafeEqual(sha(auth.slice(7)), sha(token));
      if (!authOk || req.headers.host !== "127.0.0.1:3000" || req.headers["x-forwarded-for"] !== undefined) {
        return empty404(res);
      }
      if (req.method !== "POST" || !body) return empty404(res);
      if (route === "/api/logins/release") {
        hits.release++;
        if (typeof body.origin !== "string" || !body.origin) return reply(res, 400, { error: "bad-request" });
        const row = logins.get(key(body.site_key, body.for_principal));
        if (!row) return reply(res, 200, { state: "no_login" });
        if (row.origin !== body.origin) return reply(res, 200, { state: "wrong_site" });
        if (row.agent_use === false) return reply(res, 200, { state: "not_for_agents" });
        if (row.paused) return reply(res, 200, { state: "paused", paused_reason: typeof row.paused === "string" ? row.paused : null });
        if (released >= 10) return reply(res, 200, { state: "rate_limited" });
        released++;
        return reply(res, 200, { username: row.username, password: row.password });
      }
      if (route === "/api/logins/result") {
        if (!reportOn) return empty404(res);
        hits.result++;
        const k = key(body.site_key, body.for_principal);
        const row = logins.get(k);
        if (!row) return reply(res, 200, { login_id: null });
        if (["rejected", "locked", "form_not_found"].includes(body.state)) row.paused = `last sign-in was ${body.state}`;
        return reply(res, 200, { login_id: `login-${k}` });
      }
      return empty404(res);
    });
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const url = `http://127.0.0.1:${server.address().port}`;
  return {
    url,
    hits,
    requests,
    loginId: (siteKey, who) => `login-${key(siteKey, who)}`,
    setLogin(siteKey, forPrincipal, row) {
      logins.set(key(siteKey, forPrincipal), { agent_use: true, paused: false, ...row });
    },
    setDown(v) {
      down = !!v;
    },
    setReport(v) {
      reportOn = !!v;
    },
    reset() {
      logins.clear();
      requests.length = 0;
      hits.release = hits.result = released = 0;
      down = reportOn = false;
    },
    async close() {
      server.closeAllConnections();
      await new Promise((r) => server.close(r));
    },
  };
}
