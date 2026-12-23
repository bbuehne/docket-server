# Hosting your own Eponine

One server, run where you like: installed with `uv`, or as a container. What
differs is how your phone and your other machines reach it, safely. Pick one
recipe below.

The server never serves plain HTTP to the network by itself: keys and
answers would cross it in the clear. It listens on `127.0.0.1` unless it has
a certificate of its own (`--tls-cert`, `--tls-key`), or you tell it that only
a proxy or tunnel that encrypts can reach it (`--behind-proxy`).

**Status of each recipe.** The Cloudflare Tunnel and Access recipe is in
daily use. The Caddy and local network recipes have been run whole in a test
network, but not on a public name or with a phone. The Tailscale one hasn't
been run. Each says what has been checked.

## Running it

### With uv

```
uv sync
uv run eponine person add sam
uv run eponine password sam
uv run eponine serve
```

It listens on `127.0.0.1:7390` (`--port`, or `EPONINE_PORT`). The
database is `~/.eponine/eponine.sqlite3` (`--db`, or `EPONINE_DB`).

### As a container

From the ready-made image, with only
[`deploy/compose.yaml`](../deploy/compose.yaml) in a folder of its own, or
built from a clone of this repository with the `compose.yaml` at its root:

```
docker compose up -d
docker compose exec eponine eponine person add sam
docker compose exec eponine eponine password sam
```

Either file publishes the port to `127.0.0.1:7390` only, and keeps the
database on the `eponine-data` volume. Inside the container the server listens
on every address with `--behind-proxy`, which is safe only because of that
publishing: don't change it to `7390:7390`, which would serve plain HTTP to
your whole network.

*Checked:* the image builds (about 194 MB) and runs: health, the page and
admin commands answer, it runs as an unprivileged user, Docker's healthcheck
passes, and the database on the volume survives a restart.

### Backups

In the container the server copies its database once a day into
`/data/backups` and keeps the newest 14. Each is a whole, consistent copy,
made while it goes on working. Elsewhere, set `EPONINE_BACKUPS` to a folder,
or make one yourself: `eponine backup FOLDER --keep 14`.

Those copies are on the same disk as the database, so they undo a mistake or
a spoiled file, not a lost disk. Copy the newest somewhere else too:

```
docker compose cp eponine:/data/backups ./backups
```

A copy holds everything the server knows: keep it as carefully as the
database. It doesn't hold the settings: keep `compose.override.yaml`, `.env` and
any key files they name (Apple's, a certificate's) somewhere safe too.

To be told when backups stop, name the person to notify. This also sends them
a test notification, so turn on notifications on one of their devices first:

```
docker compose exec eponine eponine backup-watch sam
```

They are told when the newest daily copy is two days old. To have the server
watch the copies made elsewhere as well, let whatever makes them report each
one once it has arrived whole; three days without a report is then a warning:

```
docker compose exec -T eponine eponine backup-copied
```

`backup-copied --stop` ends that, and `backup-watch off` ends both. A server
that is itself down warns of nothing.

### Restoring a backup

This replaces the server's database with a copy. On a new machine, first put
the settings files back, then run `docker compose up -d` once to make the
volume. The old database is kept, in a `/data/replaced-...` folder:

```
docker compose stop
docker compose run --rm --user root eponine sh -c 'old=/data/replaced-$(date +%s) && mkdir $old && mv /data/eponine.sqlite3* $old/'
docker compose cp eponine-20270102-030405-678901234.sqlite3 eponine:/data/eponine.sqlite3
docker compose run --rm --user root eponine sh -c 'chown eponine:eponine /data/eponine.sqlite3 && chmod 600 /data/eponine.sqlite3'
docker compose up -d
```

The copied file belongs to root until `chown` gives it to the server's own
user; a server that may not write to its database says so and doesn't start.
Without a container, stop the server, move `eponine.sqlite3` and any
`eponine.sqlite3-wal` and `-shm` beside it out of the way, put the copy in its
place, and start again. Keys, passwords and devices work as they did when the
copy was made; whatever was answered since is lost.

### Upgrading

Read [CHANGELOG.md](../CHANGELOG.md) first. With the ready-made image,
`docker compose pull && docker compose up -d` brings fixes to the version the
file names; for a newer one, change the number in it. From a clone, `git pull`
and `docker compose up -d --build`.

Start the new version: it changes the database as it needs to, once, having
first copied it beside itself (`eponine.sqlite3.before-change-3`, say). To go
back to the older version, put that copy back too: an older version refuses a
database that has had changes it doesn't know. Delete the copy once you are
content.

### Upgrading from docket-server

The server was named docket-server until December 2026. Its settings
(`DOCKET_...`) are still read, and a database named `docket.sqlite3` is still
used where the new one isn't there. With compose, the service and its data
volume have new names (`eponine`, `eponine-data`), so copy the data across
once, from the folder holding `compose.yaml`:

```
docker compose -p docket-server down          # the old project's container
docker volume create eponine_eponine-data
docker run --rm -v docket-server_docket-data:/from -v eponine_eponine-data:/to \
  alpine sh -c 'cp -a /from/. /to/ && mv /to/docket.sqlite3 /to/eponine.sqlite3'
docker compose -p eponine up -d --build
```

The volume names start with the compose project's name, which is its
folder's name unless you give `-p`: check yours with `docker volume ls`. The
old volume stays as it was until you remove it. A `compose.override.yaml` that
names the service `docket` must name it `eponine`.

## Recipes

### Cloudflare Tunnel, with or without Access

Your server stays unreachable from the internet; `cloudflared` on the same
machine opens a tunnel out to Cloudflare, which serves it at a name of yours
over HTTPS.

1. Run the server (either way above). It listens on `127.0.0.1:7390`.
2. Create a tunnel in the Cloudflare dashboard (Zero Trust > Networks >
   Tunnels), install `cloudflared` as it shows, and add a public hostname,
   say `docket.example.com`, pointing to `http://127.0.0.1:7390`.
   Tell the server it is behind Cloudflare, so its limits on sign-in attempts
   count each caller and not the tunnel: `serve --cloudflare`, or
   `EPONINE_CLOUDFLARE=1`. (With Access, below, it knows.)
3. Open `https://docket.example.com/docket` and sign in.

**With Access**, Cloudflare signs people in (with Google, GitHub, a one-time
code by email, and so on) before a request reaches the server, and the page
signs in without a password:

4. Create a self-hosted Access application for the page only:
   `docket.example.com/docket` and `docket.example.com/v1/signin/access`,
   with a policy that allows your people's emails. Copy its **Application
   Audience (AUD) Tag**.
5. Start the server with your team name and that tag:
   `serve --access-team YOUR-TEAM --access-aud TAG` (or
   `EPONINE_ACCESS_TEAM` and `EPONINE_ACCESS_AUD`; in compose, a `.env` file).
6. Say who each email is: `eponine person email sam you@example.com`.

**Keep Access away from everything else.** CC-Docket's sessions and a phone
app sign in with keys, not a browser, so Access would turn them away; and
once signed in, the page's own calls carry its key in a cookie. So make a
second Access application for the whole hostname, `docket.example.com`,
with a single **Bypass** policy for everyone. Access picks the application
with the most specific path, so the page still asks people to sign in while
every other call goes straight to the server, which checks every key itself.

**Long polling.** Cloudflare ends a request after about 100 seconds. A
session's request for answers is held at most 90 (it asks for 60), which
fits: waits of 60 and 90 seconds come back through a tunnel, and an answer
wakes a waiting session within seconds. The event stream (Server-Sent
Events) passes through too.

*Checked:* run this way in daily use, with a real tunnel and real Access
applications (Google and one-time-code sign-in), sessions on Windows and
macOS, the page in several browsers, and a native iPhone app.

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
behind Serve), and no `--behind-proxy` is needed.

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

Run the server on `127.0.0.1:7390`, on the same machine as Caddy; it takes
each caller's address from Caddy. If the proxy runs elsewhere than the
server (another container, another machine), put the server's address in place
of `127.0.0.1` in the `Caddyfile`, run the server with
`--behind-proxy` and make sure nothing but the proxy can reach its port: with
it, the server takes the last address in `X-Forwarded-For`, the one the proxy
added, as each caller's, for its limits on sign-in attempts. A caller who
could reach the server directly could name any address.

*Checked:* in containers, with Caddy 2 beside the server and apart from it.
Caddy got its certificate by itself, from a test certificate authority (Let's
Encrypt's Pebble), and sent plain HTTP on to HTTPS. Signing in worked in a
browser, a question reached the event stream at once, an answer woke a waiting
session, and an empty wait of 90 seconds came back whole. A caller guessing
passwords was cut off, even when it sent a false `X-Forwarded-For`, and a
second caller was not. Not checked: a public name with a certificate from Let's
Encrypt itself.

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

*Checked:* in containers, with a certificate made by mkcert: a program that
trusts mkcert's root connects by the server's name, and the same calls work as
for Caddy above. Not checked: installing the root on a phone.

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
     eponine:
       volumes:
         - ./apns/AuthKey.p8:/run/secrets/apns.p8:ro
       environment:
         EPONINE_APNS_KEY_FILE: /run/secrets/apns.p8
         EPONINE_APNS_KEY_ID: ABC123DEFG
         EPONINE_APNS_TEAM_ID: DEF123GHIJ
         EPONINE_APNS_TOPIC: com.example.docket
   ```

4. `docker compose up -d`. The app registers its device token with
   `PUT /v1/push/apns`, and is notified of new questions and tasks at or
   above the threshold it chose (`notifyAt`, medium by default), without
   their words unless it asked for them.

*Checked:* Apple accepts the key, and a notification reached an iPhone
running a development (sandbox) build of the app. A production build has
registered; delivery to it hasn't been watched yet.

Installed with uv instead: `serve --apns-key FILE --apns-key-id ID
--apns-team-id ID --apns-topic BUNDLE`.

A notification's title says what it is about, not that it came through this
server: for a session's new question or task, the name its service
registered when it connected (CC-Docket registers "Docket"); "Stakeholder
question" for one sent to you; "Stakeholder answer" when one is answered.
