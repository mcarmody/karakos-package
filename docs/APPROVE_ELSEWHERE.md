# Answering a folder request from another device

On a Mac with the [virtual machine](VM.md), an agent can
[ask for a folder](SHARED_FOLDERS.md). With this set up, the owner can also
answer from a phone or another computer, with a passkey.

Nothing here is needed to answer at the Mac, or over screen sharing to the Mac.
Both always work.

A device that is added can give an agent access to folders in your home folder.
Add only your own devices.

## How it works

The Karakos app on the Mac serves a small page on `127.0.0.1`, so only the Mac
itself can open it. You give the page an HTTPS address with Tailscale or with a
proxy of your own, tell the app that address, and add a device. From then on the
card of a waiting request in Discord has the button **Answer with passkey**.

Choose **Answer from another device…** in the menu of the app, or **Set up…** in
the window that says Karakos is running. The app shows one field for the address
and the port that it listens on. The examples below use port `18796`; use the
number that your window shows.

## Make an address

The address is `https://` and a name. An IP address does not work, because a
passkey belongs to a name. A path does not work either. Choose one of the two
ways.

### Tailscale Serve

This is the first way to try: only the devices in your own tailnet can reach the
address. Devices of people you share the Mac with in Tailscale can reach it too.

1. Install Tailscale on the Mac and on the other device, and sign in to the same
   tailnet on both. The other device must be connected when you answer.
2. Switch on HTTPS certificates. Tailscale's guide is
   [Enabling HTTPS](https://tailscale.com/kb/1153/enabling-https): on the **DNS**
   page of the admin console, enable **MagicDNS** if it is off, then choose
   **Enable HTTPS** under **HTTPS Certificates**.
3. Know what becomes public: the certificate is listed in a public certificate
   log, with the name of the Mac and the name of your tailnet. Rename the machine
   first if its name says too much.
4. Set up the `tailscale` command, see the
   [command line guide](https://tailscale.com/kb/1080/cli). With the standalone
   app: **Settings**, CLI integration, **Show me how**, **Install Now**. With the
   App Store app, the command is
   `/Applications/Tailscale.app/Contents/MacOS/Tailscale`.
5. Pass the address on to the app:

   ```bash
   tailscale serve --bg --https=443 18796
   tailscale serve status
   ```

6. Type the `https://` address that `status` shows into Karakos, choose
   **Check**, then **Continue**.

`--bg` keeps it running after a restart of the Mac. To take it away again:

```bash
tailscale serve --https=443 off
```

If Serve already uses port 443 for something else, choose another, for example
`--https=8443`, and end the address with `:8443`. All options are in the
[`tailscale serve` reference](https://tailscale.com/kb/1242/tailscale-serve).

Do not use Funnel for this. Funnel puts the address on the public internet.

### Another HTTPS proxy on the Mac

For your own domain. The proxy must keep the `Host` header of the request: the
app refuses any other name. It must run on the Mac, never in the virtual machine,
because the agents run there and a proxy inside it would let them read and change
everything between your device and the app.

With [Caddy](https://caddyserver.com/docs/install), this `Caddyfile` is all of
it. Caddy keeps `Host` as it is
([`reverse_proxy`](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)):

```
approve.example {
    reverse_proxy 127.0.0.1:18796
}
```

Replace `approve.example` with your name, then run it:

```bash
caddy run --config Caddyfile
```

For a certificate, Caddy needs what
[Automatic HTTPS](https://caddyserver.com/docs/automatic-https) lists: a DNS
record for the name with ports 80 and 443 reachable, or the DNS challenge with
the plugin of your DNS provider. After a restart of the Mac the proxy has to be
started again.

## Add a device

After **Continue** the app shows a code. Point the camera of the phone at it,
open the page and save the passkey. For a computer, **Copy the link** and open it
there. The code adds one device, ends after 10 minutes, and ends when you close
the window. Do not send the link to anyone: whoever opens it first adds their
device. Up to 10 devices can be added.

## Answering

Press **Answer with passkey** on the card in Discord, or open the address, and
sign in. The page shows what the agent says. You choose the folder and the level
yourself, and **Allow with passkey** or refuse, as at the Mac. When macOS wants
to ask on the Mac before the app may read a folder, that one step happens at the
Mac.

The address stays the same while it is set. If another program takes the port,
the app takes another one: the window shows it, and the proxy needs the new
number.

## When it works

Only while the Mac is on and awake, your account is signed in, and the Karakos
app runs. The request also needs the virtual machine to run.

## What a stranger sees

Somebody who finds the address sees a sign-in button and nothing else. Without a
passkey of an added device, there is no list of requests, no folder name and no
agent name. The app answers the check of the address for anyone; that says only
that this program holds the key of that check.

## A lost phone

Choose **Answer from another device…** and press **Remove** next to the device.
It works at once, also for a device that is signed in. **Change…** next to the
address removes every device, because a passkey works only for its own address.
