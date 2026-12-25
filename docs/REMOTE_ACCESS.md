# Putting the dashboard on the web

The dashboard has its own login and listens on `127.0.0.1` over plain HTTP. To
reach it from anywhere, put nginx in front of it on the same machine, with a
free HTTPS certificate. You then open `https://dash.example.com` in any browser
and sign in. Nothing extra is installed on your phone or laptop.

The dashboard login is the lock, so use a long password and keep the machine
updated. Leave `DASHBOARD_BIND` at `127.0.0.1`: nginx reaches the dashboard over
loopback. Never forward a router port straight to the dashboard, because that
sends your password over plain HTTP.

The commands are for Ubuntu or Debian. Replace `dash.example.com` with your own
name throughout.

## 1. Point a name at your home

At your DNS provider, add an `A` record for `dash.example.com` with your home's
public IP address (`curl -4 https://ifconfig.me` prints it). If your internet
provider changes that address, update the record, or use a provider with a
dynamic DNS updater.

## 2. Forward two ports

In your router, forward TCP ports 80 and 443 to this machine. Forward nothing
else. Give the machine a fixed address in the router first, so the rule keeps
working.

## 3. Install nginx and certbot

```bash
sudo apt install nginx certbot python3-certbot-nginx
```

If the machine has a firewall, allow both ports: `sudo ufw allow 'Nginx Full'`.

## 4. Add the site

Create `/etc/nginx/sites-available/karakos`. Change `3000` if you set
`DASHBOARD_PORT`.

```nginx
server {
    listen 80;
    listen [::]:80;
    server_name dash.example.com;

    client_max_body_size 26m;       # chat attachments

    # For callers on this machine only (docs/SECRETS.md). The dashboard refuses
    # proxied requests itself; this stops them earlier.
    location ~ ^/api/logins/(release|result) { return 404; }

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

Turn it on:

```bash
sudo ln -s /etc/nginx/sites-available/karakos /etc/nginx/sites-enabled/karakos
sudo nginx -t && sudo systemctl reload nginx
```

Do not sign in yet: this address is plain HTTP until the next step.

## 5. Add HTTPS

```bash
sudo certbot --nginx --redirect -d dash.example.com
```

certbot gets the certificate, adds the port 443 settings to the file above,
sends plain HTTP visitors to HTTPS, and renews the certificate on a timer.

## 6. Mark the cookie secure

Add this line to `config/.env`, then restart the dashboard:

```bash
KARAKOS_COOKIE_SECURE=1
```

```bash
systemctl --user restart karakos-dashboard.service
```

To use passkeys on this address, also set `PASSKEY_RP_ID=dash.example.com`
([SECRETS.md](SECRETS.md#passkeys)).

## Checking it

- With your phone off the home Wi-Fi, open `https://dash.example.com`. It should
  show the login page.
- `curl -sI https://dash.example.com` should return 200 or a redirect to `/login`.
- `sudo certbot renew --dry-run` should succeed.
- From another device at home, `http://<machine>:3000` should fail.

## If something is wrong

- **certbot cannot verify the name:** the DNS record is wrong or has not spread
  yet, or port 80 is not reaching this machine.
- **It works away from home but not at home:** some routers do not send traffic
  for your own public address back inside. Add a local DNS entry for the name
  that points at the machine's home address.
- **The page loads but chat hangs or stops mid-reply:** the proxy is buffering
  or timing out. Check `proxy_buffering off` and the read timeout.
- **You are logged out on every request:** the cookie is `Secure` and the
  browser opened the `http://` address, so it never sends the cookie back. Use
  the `https://` address.
- **Bad gateway:** the dashboard is not running or the port in `proxy_pass`
  is wrong. See [NATIVE.md](NATIVE.md) for the service names.
