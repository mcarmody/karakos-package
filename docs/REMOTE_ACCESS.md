# Reaching the dashboard from outside your home

The dashboard has its own login (a password). It
listens on `127.0.0.1` and speaks plain HTTP, so it is safe at home and
unsafe on the internet as it stands. Remote access is wiring: something that
terminates HTTPS and forwards to the dashboard on the same machine. Nothing in
the package has to change.

Do not open the dashboard by setting `DASHBOARD_BIND=0.0.0.0` and forwarding a
router port to it. That publishes plain HTTP, and the session cookie travels
unencrypted.

Both options below leave `DASHBOARD_BIND` at `127.0.0.1`, because the proxy or
Tailscale runs on the same machine and reaches the dashboard over loopback.
The agent server stays on loopback too (see [NATIVE.md](NATIVE.md), "Network
exposure").

Whichever option you pick, add this to `config/.env` once the dashboard is
served over HTTPS, then restart the dashboard:

```bash
KARAKOS_COOKIE_SECURE=1
```

Without it the session cookie is not marked `Secure`.

## Option 1 (default): Tailscale

Only devices signed in to your Tailscale network can reach the dashboard. No
router ports are opened and no public DNS record is needed.

1. Install Tailscale on the host and on each device you will use, and sign in
   to the same account on all of them.
2. In the Tailscale admin console, enable HTTPS certificates for your network.
3. On the host, publish the dashboard (the default port is 3000; use
   `DASHBOARD_PORT` if you changed it):

   ```bash
   sudo tailscale serve --bg 3000
   tailscale serve status
   ```

   `status` prints the address, which looks like `https://host.tailnet-name.ts.net`.
4. Set `KARAKOS_COOKIE_SECURE=1` as above and restart the dashboard.
5. Open the address from a device on your Tailscale network and sign in.

Do not use `tailscale funnel`: it publishes the dashboard to the whole
internet, which is Option 2 without the control.

## Option 2: nginx on a public address

Use this only if you need a public URL. The dashboard login is then the only
lock, so choose a long password and keep the host patched.

Requirements: a DNS name pointing at your home address (for example
`dash.example.com`), ports 80 and 443 forwarded to the host, and a
certificate. certbot with its renewal timer handles the certificate.

A minimal server block:

```nginx
server {
    listen 443 ssl;
    server_name dash.example.com;
    # ssl_certificate and ssl_certificate_key: written by certbot

    location / {
        proxy_pass http://127.0.0.1:3000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        # Overwrite, never append: the login limiter trusts the first address in
        # this header, so a client-supplied value would let a visitor dodge it.
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_buffering off;        # chat streams token by token
        proxy_read_timeout 3600s;   # long replies and live connections
    }
}
```

Then:

- Set `KARAKOS_COOKIE_SECURE=1` and restart the dashboard.
- Redirect port 80 to 443.
- Rate-limit the login route at the proxy, for example with `limit_req`.
- Firewall the dashboard port so only the proxy can reach it.

## Checking it

- From outside your network the address should load over HTTPS and show the
  login page. The plain `http://` address should redirect or refuse.
- `curl -sI https://your-address` should return 200 or a redirect to `/login`,
  and the session cookie set after login should carry `Secure`.
- From the same network, `http://host:3000` should fail unless you meant
  to open it (`DASHBOARD_BIND`).

## If something is wrong

- **The page loads but chat hangs or stops mid-reply:** the proxy is buffering
  or timing out. Check `proxy_buffering off` and the read timeout.
- **You are logged out on every request:** the cookie is `Secure` and the
  browser opened the `http://` address, so it never sends the cookie back. Use
  the `https://` address.
- **Bad gateway:** the dashboard is not running or the port in `proxy_pass`
  is wrong. See [NATIVE.md](NATIVE.md) for the service names.
