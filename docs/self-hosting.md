# Hosting your own docket-server

One server, run where you like: installed with `uv`, or as a container. What
differs is how your phone and your other machines reach it, safely. Pick one
recipe below.

The server never serves plain HTTP to the network by itself: keys and
answers would cross it in the clear. It listens on `127.0.0.1` unless it has
a certificate of its own (`--tls-cert`, `--tls-key`), or you tell it that only
a proxy or tunnel that encrypts can reach it (`--behind-proxy`).

**Status of each recipe.** None has been run end to end yet; each says what
has been checked.

## Running it

### With uv

```
uv sync
uv run docket-server person add sam
uv run docket-server password sam
uv run docket-server serve
```

It listens on `127.0.0.1:7390` (`--port`, or `DOCKET_SERVER_PORT`). The
database is `~/.docket-server/docket.sqlite3` (`--db`, or `DOCKET_SERVER_DB`).

### As a container

```
docker compose up -d
docker compose exec docket docket-server person add sam
docker compose exec docket docket-server password sam
```

`compose.yaml` publishes the port to `127.0.0.1:7390` only, and keeps the
database on the `docket-data` volume. Inside the container the server listens
on every address with `--behind-proxy`, which is safe only because of that
publishing: don't change it to `7390:7390`, which would serve plain HTTP to
your whole network.

*Checked:* the image builds (about 194 MB) and runs: health, the page and
admin commands answer, it runs as an unprivileged user, Docker's healthcheck
passes, and the database on the volume survives a restart.

## Recipes

### Cloudflare Tunnel, with or without Access

Your server stays unreachable from the internet; `cloudflared` on the same
machine opens a tunnel out to Cloudflare, which serves it at a name of yours
over HTTPS.

1. Run the server (either way above). It listens on `127.0.0.1:7390`.
2. Create a tunnel in the Cloudflare dashboard (Zero Trust > Networks >
   Tunnels), install `cloudflared` as it shows, and add a public hostname,
   say `docket.example.com`, pointing to `http://127.0.0.1:7390`.
3. Open `https://docket.example.com/docket` and sign in.

**With Access**, Cloudflare signs people in (with Google, GitHub, a one-time
code by email, and so on) before a request reaches the server, and the page
signs in without a password:

4. Create a self-hosted Access application for `docket.example.com/docket*`
   and the page's own calls. Copy its **Application Audience (AUD) Tag**.
5. Start the server with your team name and that tag:
   `serve --access-team YOUR-TEAM --access-aud TAG` (or
   `DOCKET_ACCESS_TEAM` and `DOCKET_ACCESS_AUD`; in compose, a `.env` file).
6. Say who each email is: `docket-server person email sam you@example.com`.

**Keep Access away from the machines' calls.** CC-Docket's sessions sign in
with keys, not a browser, so Access would turn them away. Leave
`/v1/targets*`, `/v1/device` and `/v1/device/token` outside the Access
application, or give those paths a Bypass policy. The server checks every
key itself.

**Long polling.** Cloudflare ends a request after about 100 seconds. A
session's request for answers is held at most 90 (it asks for 60), so it
should fit; this is not yet tested through a tunnel.

*Checked:* the Access token checks, against tokens signed as Cloudflare signs
them. *Not yet:* a real tunnel, a real Access application.

### Tailscale: a private network of your own devices

Nothing is public: only devices signed in to your tailnet can reach the
server, and Tailscale gives it an HTTPS name and certificate.

1. Install Tailscale on the server's machine and on your phone and other
   computers, signed in to the same tailnet. Turn on MagicDNS and HTTPS
   certificates in the admin console.
2. Run the server on `127.0.0.1:7390`.
3. Serve it to the tailnet over HTTPS: `tailscale serve --bg 7390`. It then
   answers at `https://MACHINE.TAILNET.ts.net/docket`.

Tailscale Serve forwards from the machine itself, so the server's default of
listening on `127.0.0.1` is right (Tailscale's own advice for a service
behind Serve), and no `--behind-proxy` is needed. Every caller then arrives
from the machine itself, so the limits on failed sign-ins are shared by all
your devices; on a tailnet of your own that is fine.

*Not yet checked.*

### A reverse proxy with automatic HTTPS (Caddy)

For a server with a public name and ports 80 and 443 open to it. Caddy gets
and renews the certificate itself.

`Caddyfile`:

```
docket.example.com {
	reverse_proxy 127.0.0.1:7390
}
```

Run the server on `127.0.0.1:7390`. If the proxy runs elsewhere than the
server (another container, another machine), run the server with
`--behind-proxy` and make sure nothing but the proxy can reach its port: with
it, the server takes the proxy's `X-Forwarded-For` as each caller's address,
for its limits on sign-in attempts, so a caller who could reach the server
directly could name any address.

*Not yet checked.*

### Local network only, for one person at home

Your phone reaches the server only on your home network. Browsers want
HTTPS for a page added to the home screen, and keys shouldn't cross Wi-Fi in
the clear, so the server gets a certificate your devices trust:

1. Install [mkcert](https://github.com/FiloSottile/mkcert), run
   `mkcert -install`, then `mkcert docket.home 192.168.1.20` (your server's
   name and address).
2. Install mkcert's root certificate on your phone (its README says how).
3. Serve on the network with the certificate:
   `serve --host 0.0.0.0 --tls-cert docket.home+1.pem --tls-key docket.home+1-key.pem`
4. Open `https://192.168.1.20:7390/docket` on the phone.

*Not yet checked.*

## Notifications to a native iPhone or iPad app

Only the holder of an app's Apple push key can notify that app, so this is
for the server of whoever publishes the app. The docket page's own web
notifications need none of this.

1. In your Apple developer account, under Certificates, Identifiers &
   Profiles, then Keys, make a key with Apple Push Notifications service
   enabled. Download its `.p8` file (Apple offers it once) and note its Key
   ID; your Team ID is under Membership.
2. Put the `.p8` file beside `compose.yaml` as `apns/AuthKey.p8`, readable by
   the container's user only: `sudo chown 999:999 apns/AuthKey.p8 && sudo
   chmod 400 apns/AuthKey.p8`.
3. Add a `compose.override.yaml` (kept out of git) that mounts it and names
   the settings:

   ```yaml
   services:
     docket:
       volumes:
         - ./apns/AuthKey.p8:/run/secrets/apns.p8:ro
       environment:
         DOCKET_APNS_KEY_FILE: /run/secrets/apns.p8
         DOCKET_APNS_KEY_ID: ABC123DEFG
         DOCKET_APNS_TEAM_ID: DEF123GHIJ
         DOCKET_APNS_TOPIC: com.example.docket
   ```

4. `docker compose up -d`. The app registers its device token with
   `PUT /v1/push/apns`, and gets a notification for each new question or
   task, without its words unless it asked for them.

Installed with uv instead: `serve --apns-key FILE --apns-key-id ID
--apns-team-id ID --apns-topic BUNDLE`.
