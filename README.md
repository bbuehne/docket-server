# Eponine

A server that relays the questions Claude Code sessions and other
tools queue for people to wherever those people answer them, and brings the
answers back. It was named docket-server until December 2026; settings and
databases from then still work.
[CC-Docket](https://github.com/bbuehne/cc-docket) is the Claude Code client
for it: a session sends its queue here, and the docket page, a phone app or a
dashboard show it and answer it.

**Status: in daily use.** One instance runs behind Cloudflare
Tunnel and Access, with CC-Docket 0.7 sessions on Windows and macOS, the
docket page, and a native iPhone app as its clients.

## What it does

- **Targets** (a CC-Docket session, another tool) connect with a session key,
  send their whole queue whenever it changes, and hold one request open for
  responses (long polling, up to 90 seconds, renewed).
- **Clients** (a phone page, a desktop app, a dashboard) list their person's targets,
  stream changes as Server-Sent Events, and respond.
- **Responses are stored until their target confirms them,** and delivered
  when it reconnects, as after a resume. A target accepts or rejects each one,
  with a reason.
- **Nothing conflicting goes through unreviewed.** A response is held for the
  person when another one to the same item is already waiting, when the item
  changed after they read it, when Claude has moved on from it (unless the
  person chose to send those as corrections), when the item is gone, or when
  the target rejected it. The person then sends it anyway, as a follow-up
  where nothing is left to answer, or dismisses it.
- **Each person sees only their own targets,** and what others share with
  them. Keys act for one person; a client key can `see`, or `see` and
  `answer`. Keys are stored as hashes.
- **Sharing.** A person shares a whole project with another person or a
  team, to see, or to see and answer. The one shared with sees the full items
  but not the owner's machine or folders. Their answers wait for the owner's
  OK, unless the share lets them straight through.
- **Signed answers.** The page and apps sign each answer with a device key,
  so a session can tell it came from one of its person's devices and not from
  the server. A session can trust a new device before any answer comes from
  it, and holds an answer from an untrusted one until it is trusted.
- **Stakeholder questions:** questions about what to build, for the people
  who decide it. Their answers come back to the project's owner, never
  straight to Claude; the owner's decision goes to the project's sessions.
- **Notifications** to browsers (Web Push) and to a native iPhone app
  (Apple's push service), each device choosing which items notify it.
- **Issue lists:** a tool can publish the ids, titles and states of a project's
  issues, so its person's other programs can show what an id means. Only the
  newest list is kept, and it is no part of the docket or of any share.
- **Retention per project,** 30 days by default: settled responses and ended
  sessions are deleted after it, checked hourly.
- **An audit log** of who did what, with which key.
- **Backups:** a daily copy of the database, where it is told to keep them
  (the container does so by default), and a notification when they stop.
- **Limits:** 240 requests a minute per key, 1 MiB a request, and strict caps
  and character rules on every field.

## Running it

The quickest way is the ready-made image, with Docker:

```
mkdir eponine && cd eponine
curl -O https://raw.githubusercontent.com/bbuehne/eponine/main/deploy/compose.yaml
docker compose up -d
docker compose exec eponine eponine person add sam
docker compose exec eponine eponine password sam
```

Then open `http://127.0.0.1:7390/docket` on that machine and sign in as `sam`.
[CHANGELOG.md](CHANGELOG.md) says what each version changes.

From the code, it needs [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run eponine person add sam
uv run eponine password sam
uv run eponine key add sam --kind session --label "Sam's desktop"
uv run eponine key add sam --kind client --scopes see,answer --label "Sam's phone"
uv run eponine key add sam --kind client --scopes see --label Dashboard
uv run eponine serve
```

For issue lists alone, `--scopes lists:publish` makes a key for the tool that
publishes them and `--scopes lists:read` one for a program that shows them.
Neither can see the docket, nor do what the other does.

`password` asks for a password twice, without echo (or reads one line from a
pipe); it is what the docket page signs in with. Each `key add` prints the key once. Put it where it belongs; the server keeps
only its hash. `key list` and `key revoke` manage them, and
`retention NAME ROOT DAYS` sets a project's retention.

The database is `~/.eponine/eponine.sqlite3` (or `~/.docket-server/docket.sqlite3`
where one was made before the rename), or `--db PATH`, or the `EPONINE_DB`
variable. Every setting is an `EPONINE_...` variable; its name from before the
rename, `DOCKET_...`, is still read when the new one isn't set.

`serve` listens on `127.0.0.1:7390`; `--port` or the `EPONINE_PORT`
variable changes the port, and a port already in use is refused in words. It
refuses plain HTTP on any address beyond the machine itself: put it behind
something that encrypts, such as Cloudflare Tunnel or a reverse proxy, or give
it `--tls-cert` and `--tls-key`.

For hosting it where your phone and other machines can reach it (Cloudflare Tunnel, with or without Access; Tailscale; a reverse proxy such as Caddy; the local network only), and for running it as a container, see [docs/self-hosting.md](docs/self-hosting.md).

## The pages

The server serves two, and nothing they need comes from anywhere else:

- **Docket,** at `/docket`: what waits for a person, and their answers. It is
  a client of this server like any other, using only the calls below, so it
  could be served from elsewhere.
- **Eponine's own,** at `/docket/keys` and `/docket/connect`: a person's keys
  and teams, and letting a machine in. Any service's clients need these.

Their files are in `src/eponine/page/`: `docket/`, `account/`, and `shared/`
for what both use (signing in, talking to the server, the look). Neither uses
the other's; a test holds them to it. There is no build step. The two
typefaces in `shared/fonts/`, Hanken Grotesk and Bricolage Grotesque, are
under the SIL Open Font License, kept beside them.

## The docket page

The server serves a page at `/docket` (and `/` leads there) for a phone or
any browser: every session's questions and tasks, each project with a colour
of its own, and what is held for review. It updates live, and can be added to
a phone's home screen. It is titled **Docket**, for what it shows: Eponine
only carries it.

- **On a computer** it is a desk: what to show on the left, the queue beside
  it, and the open question with its answers in the rest.
- **On a phone** it shows one question at a time, on its project's colour, and
  the next comes up when one is answered. **See all** is the whole list.
- **The queue** is in sections by what waiting costs: Claude has stopped,
  needs your review, holding some work up, from people, when you have a
  minute. Below those: answers on their way, what Claude chose for itself
  (folded until opened), and what was set aside. The list above it can order it
  by newest or by project instead. A group always stays together.
- **What to show.** Everything, what has stopped Claude, questions, tasks, or
  what comes from people, each with how many wait; one project; and a search,
  which finds ids too. A project alone has an address, `/docket?project=...`,
  and its sharing is a press away.
- **Claude's pick** is marked among the options with its reason.
- **Undo.** An answer is held for six seconds, and can be taken back until
  then. It goes sooner if another is given or the page is left. If the
  browser was stopped before it could go, the page says so at the next visit.
  Votes, and letting go of many at once, go right away. Settings can switch
  the wait off.
- **Change an answer, or dismiss a question**, with a tool that takes these.
  Answers it still keeps are listed, folded, under "Answered: you can still
  change these". Someone a project is shared with can change only their own
  answers, and each change waits for the owner's OK. Only the owner dismisses.
- **Keys**, on a computer: a number picks that option, J and K move through
  the queue. Settings can switch them off.
- **Votes.** A question can ask for a vote on its files, a comment on each, or
  both. Nothing goes until **Send**; until then it is kept in that browser.
- **Links and Copy.** A web address in an item is a link, shown in full. A
  command or path in backticks has a **Copy** button.
- **What Claude already chose.** Each shows what Claude went with. An answer to
  it goes as a correction only after the person confirms; **Keep what Claude
  chose** lets it go, and **Keep all of these** does that for every one shown.
- **Theme:** auto (the device's), dark or light, in Settings. One question at a
  time is on its project's colour in any theme.

What a person chose to see is remembered in the browser.

It signs in with a name and password. The browser then holds a client key of
its own (`see` and `answer`) in an HttpOnly cookie for 30 days; signing out
revokes it, and `key list` shows it named for its browser, such as
`Chrome on Windows`. A change made with
that cookie must come from the page itself, and repeated failed sign-ins are
refused for a while. A client key can still be pasted instead, kept in that
browser until **Forget key**.

Behind Cloudflare Access, the page signs in without a password: Cloudflare
has already signed the person in, and the server checks the token Access
sends (signature against the team's published keys, issuer, the
application's AUD tag, expiry) and signs in the person whose email it names.
Start it with `serve --access-team TEAM --access-aud TAG` (or
`EPONINE_ACCESS_TEAM` and `EPONINE_ACCESS_AUD`), and give each person their
email with `person email NAME EMAIL`. A browser signed in this way gets the
same 30-day key as one signed in by password. A browser's key is named for
the browser and system, such as `Safari on Mac`.

The page can notify a device when a new question or task waits, even with
the page closed (on an iPhone or iPad, once added to the home screen). Each
message is encrypted to that device, so the browser's push service carries it
without reading it; and by default it says only that something waits, not
what, since it shows on a locked screen. A device's notifications end with
its key. The push services contact address is the server's own https address,
or `EPONINE_PUSH_CONTACT` (a `mailto:` or `https:` address).

A project's new items notify its owner's devices, and those of everyone a
share lets answer; someone who may only see it is not notified. A person
can mute one project shared with them (on its page): its items still show,
but notify none of their devices.

A notification is titled by what it is about, never by this server's name:
a session's items by the name its service registered when it connected
(CC-Docket registers "Docket"; one that hasn't is named by its tool id),
and this server's own features by theirs ("Stakeholder question").

Each device chooses which items notify it (`notifyAt`): everything (`low`),
`medium` priority and up (the default), `high` and up, or only what blocks
Claude (`blocked`). An item that blocks always notifies; one with no priority
counts as medium. An open item raised past a device's setting notifies it
then, and no item notifies a device twice. Every item still shows in the
queue; the setting decides only what notifies. A notification names the
session and the items it is about (`target`, `items`), so a tap can open the
item. One about a single item of a session carries the category
`docket.item` for a native app (`aps.category`), which can then offer the
item's options on the notification itself, fetching the item and sending the
answer with the device's own key: nothing of the item travels in the
notification.

A native app's icon badge counts what waits for its person to answer: open
questions and tasks in sessions still running, in their own projects and in
those shared with them to answer (not muted), with no answer on its way or held, not set aside, and not
moved on from. Each device chooses (`badge`, when it registers): `all`,
`questions`, `tasks`, or `off`. The badge rides on each notification, and
when the count changes otherwise (an answer sent, an item gone, a setting
changed) the device gets a badge-only update, with nothing shown or heard. A native iPhone app is notified through Apple directly; see
[docs/self-hosting.md](docs/self-hosting.md#notifications-to-a-native-iphone-or-ipad-app).

The page signs each answer it sends, so a session can tell it came from one
of its person's devices and not from the server. The browser keeps an ECDSA
P-256 key it can't export, registers the public half, and shows its
fingerprint on `/docket/keys`; the server checks each signature and relays
the signed text and signature untouched. A session approves each device's
fingerprint (in CC-Docket's pane), after which a server can relay answers but
not forge them.

The signature also covers the question's own words, as `asked`: a digest of the
item's kind, title and content as the device showed them. The session compares
it with what it asked, so an answer to other words than its own is found out.
A session that gives an id of its own when it connects (`origin`) has that
signed too, and can check that an answer was meant for it.
Two limits. What stands beside a question (a tool's recommendation, say, sent
in `meta`) isn't covered. And the page is itself served by the server, so this
protects against a dishonest server only for a client that didn't come from
it, such as an installed app; for the page it catches mistakes and tampering
along the way. A session that finds no `asked` in an answer is hearing from a
client that doesn't send one yet. To write a client, start from the worked
examples in `schema/v1/signing-vectors.json`.

A session learns of a new device as soon as it registers
(`GET /v1/devices`, and `devicesAt` on its replies), so it can be trusted
before any answer is spent on it. An answer from a device not yet trusted is
held, not refused: the page shows it as waiting for the device to be trusted
in Claude Code, and it can be withdrawn there.

`/docket/keys` lists the person's keys (what each is for, when it was last
used, when it expires, and which one this browser holds), issues a new one
for a machine running Claude Code or for a program that sees, or sees and
answers, the docket (shown once), and revokes any of them. It needs a key
that can see and answer: a signed-in browser, or a desktop app with both scopes.

Or through an OpenID Connect provider (Google, or a company's own):
register an app there with the redirect address
`https://YOUR-SERVER/v1/signin/oidc/callback`, then start the server with
`--oidc-issuer https://... --oidc-client-id ID --oidc-name Google` and the
secret in `EPONINE_OIDC_SECRET` (never on the command line). The page then
offers "Sign in with Google"; the person whose verified email the provider
names is signed in, so give each person theirs with `person email`. The
provider must say that the email is verified (`email_verified` in its ID
token); one that doesn't signs nobody in.

**Teams.** The operator makes a team and its first admin
(`team add lighting`, `team member lighting sam --admin`); from then on its
admins add and remove members and set the team's default retention. A
person's projects keep what is settled for their own setting if they have
one, else the longest default of their teams, else the server's 30 days.
Being in a team shows no one anyone else's sessions until a project is shared
with the team. Teams are listed, and managed by their admins, on
`/docket/keys`.

**Sharing.** A project's owner (pick the project, then **Sharing**)
shares it with a person or a team: to see, or to see and answer, and
optionally with answers going straight through instead of waiting for the
owner's OK. A shared project shows the owner's name in place of their machine
and the project's name in place of its folders.

`/docket/connect` signs a machine in by device code: the machine (such as
CC-Docket's `/docket server connect`) shows a short code, the person types it
there while signed in, sees which machine asks, and approves or refuses. The
machine then collects its own session key, once. Item text is shown only
as text: the page builds no markup from it, follows no links in it, and is
served with a policy that lets it run only its own script and talk only to
this server.

## Files

A question or task can come with files: a recording to play, a picture to look
at, a PDF or a video. They are held by Havresac, an optional service that runs
beside Eponine and deletes them once they are no longer needed. See
[docs/havresac.md](docs/havresac.md).

## Stakeholder questions

Questions about what to build, for people who decide features but don't see
the code: a designer, a game's balance owner, a client. A question belongs to
a project, not a session, and its stakeholders are whoever the owner shares
the project with **as a stakeholder** (from the project's page, or on a draft): they see and
answer that project's stakeholder questions only, never its sessions or other
items.

1. **A session proposes one** (`POST /v1/targets/{id}/stakeholder-questions`):
   a title, what the reader needs to know, options with the session's lean,
   and whom it is for (`to`, by name; empty for all its stakeholders).
2. **It goes out** when the owner sends it from the page, where they can edit
   it first; or at once, if the owner gave the project standing approval
   (on its page: "Send this project's stakeholder questions without asking me
   first"). A project with no stakeholders keeps it as a draft.
3. **Stakeholders answer on the page,** signed in: an option, words, or both.
   They are notified when one is sent to them, on devices set to notify at
   medium priority or below: these questions count as medium.
4. **Every answer comes to the owner,** named, and to no session. The owner
   accepts one as given, or decides in their own words.
5. **The decision goes to the project's sessions:** each open one at once
   (`decisions` in its next reply, offered again until the session says it
   has it), and each one that connects later (`decisions` in `Connected`, the
   latest 50). Decisions are kept.

**Files can go with one:** pictures, recordings, PDFs or videos to look at,
with a vote, comments or both (`files`; see
[docs/havresac.md](docs/havresac.md)). A question stays open until the owner
decides it. Until then its stakeholders can come back to it and change their
answer, and each sees only their own. The owner sees everyone's, and who has opened it, and
can pass answers on to the project's sessions without closing it
(`passedOn`, in a session's next reply).

**Files can come back too.** A question can ask for some (`wantsFiles`): photos,
recordings, videos, PDFs or logs. Only the stakeholders the owner lets may send
any, only the owner sees them, and a session gets only those the owner ticks and
passes on. See [docs/havresac.md](docs/havresac.md).

**A Discord channel can be told,** link only. On the project's page, paste a
channel webhook (in Discord: the channel's settings, Integrations, Webhooks,
New Webhook, Copy Webhook URL). When a question goes out, the server posts to
that channel that a stakeholder question about the project waits, mentions
whom it is for, and links to it on the page. It carries no word of the
question, nothing is read back from Discord, and only Discord's own webhook
addresses are taken. The webhook is never shown back. To mention someone,
give them their Discord user id: `eponine person discord NAME ID` (in
Discord, with Developer Mode on, right-click them and Copy User ID).

## The API, in brief

Every call but `GET /v1/health`, signing in, and a machine's device-code calls
takes a key: `Authorization: Bearer <key>`, or the docket page's cookie.

| Who | Call | Does |
| --- | --- | --- |
| Target | `POST /v1/targets` | Connect: tool, session, name, folders, machine, and `project`: the project root by the rule CC-Docket and its clients share, which per-project retention follows. With `service: {name}` the tool registers what it is called to people, which titles notifications about its items. `actions` names what it takes beyond the usual (`change`, `decline`), and `origin` is a random id of the session's own, to be signed in answers to it. Answers the target's id. |
| Target | `PUT /v1/targets/{id}/items` | The whole queue. An item's revision counts up when its title, kind or `content` changes. `decided` lists up to 30 answers that can still be changed, each with `decidedAt` in seconds and, for an answer that came through the server, `fromResponse`. Left out, there are none. |
| Target | `GET /v1/targets/{id}/responses?wait=60` | Responses waiting for it, held open until one arrives, `devicesAt`: when the devices that may answer it last changed, and `drafts`: how many of the project's stakeholder questions its owner hasn't sent yet (also in the reply to connecting). With `&drafts=N`, the number the session knows, it answers at once when that has changed. |
| Target | `POST /v1/targets/{id}/responses/{rid}/outcome` | Accepted, or rejected with a reason; or `waiting: trust`: the session holds it until its person trusts the device that signed it. A held response stays open, is offered again when the session reconnects, and can be withdrawn. |
| Target | `POST /v1/targets/{id}/decisions/seen` | The session has these stakeholder decisions (`ids`). Until it says so, each is offered again after two minutes, so a dropped connection can't lose one; go by its id. |
| Target | `POST /v1/targets/{id}/end` | The session ended. |
| Target | `GET /v1/devices` | The signing devices whose answers may reach the key's sessions (its person's, and those of anyone a share lets answer), so a session can trust one before any answer comes. |
| Client | `GET /v1/targets` | The person's targets, each with its items. |
| Client | `GET /v1/events` | A stream of `target`, `queue`, `response` and `stakeholder` events. It ends when its key is revoked or expires, and when what the person may see changes (a share or team they are in): connect again and read everything afresh, as after any gap. |
| Client | `POST /v1/targets/{id}/items/{item}/responses` | Respond, naming the item's revision as read: `answer`, `finish`, `defer`, `discuss`, `send` (a group's held answers), or `keep` (let a moved-on item go, keeping what Claude chose). Where the target's `actions` list them, also `change` (another answer to one of its `decided`) and `decline` (dismiss a question; the owner only). Needs `answer`. |
| Client | `GET /v1/review` | What is held for the person's review. |
| Client | `POST /v1/responses/{rid}/resolve` | `send` or `dismiss` a held response. Needs `answer`. |
| Client | `PUT /v1/settings` | Moved-on answers: `review` (default) or `correction`. |
| Browser | `POST /v1/signin`, `POST /v1/signout` | Name and password; the key goes in a cookie. Sign-out revokes it. |
| Target | `POST /v1/targets/{id}/stakeholder-questions` | Propose a stakeholder question for the session's project. It waits as a draft for the owner, unless the project has standing approval. |
| Client | `GET /v1/stakeholder-questions` | The person's own projects' stakeholder questions (with every answer), and those sent to them (with their own answer). Needs `see`. |
| Client | `POST /v1/stakeholder-questions/{id}/send`, `/withdraw`, `/decide` | The owner sends a draft (with edits), withdraws one, or decides one (`answer`, an answer's id, and or `text`). Needs `see` and `answer`. |
| Client | `POST /v1/stakeholder-questions/{id}/answer` | A stakeholder answers (`choice`, `text`, and `votes` on its files); a second answer replaces the first. Needs `answer`. |
| Client | `POST /v1/stakeholder-questions/{id}/opened` | A stakeholder has it open: its owner sees who has, and when first. Needs `see`. |
| Client | `POST /v1/stakeholder-questions/{id}/pass-on` | The owner passes some answers (`answers`) and files (`files`), by id, with a `note` if they like, on to the project's sessions, as they are now. The question stays open. Needs `see` and `answer`. |
| Client | `POST /v1/stakeholder-questions/{id}/uploads`, `.../uploads/{upload}/arrived`, `.../uploads/{upload}/remove` | A stakeholder who may send files starts one, says it has arrived, or takes it back. Needs `answer`. |
| Target | `GET /v1/targets/{id}/passed-files/{upload}` | Where to fetch a file that was passed on, for a while. 404 once it is no longer kept. |
| Target | `POST /v1/targets/{id}/left/seen` | The session has these votes (`ids`), given to a session of the same project and computer that has ended (`left`, in its replies). Until it says so, each is offered again after two minutes. To refuse one, or hold it (`waiting: trust`), it reports the outcome under the ended session's id; one it holds stays with it while it runs. |
| Target | `POST /v1/targets/{id}/passed-on/seen` | The session has these words passed on (`ids`), as with decisions. |
| Client | `GET`, `PUT /v1/targets/{id}/stakeholder-settings` | The owner's standing approval for the project (`approveEach`), whether a new page made by a tool waits for them all the same (`showNewPages`), its Discord channel webhook (`discordWebhook`, empty to remove; never sent back, only whether one is set), and its stakeholders, with those a notice can't mention. Needs `see` and `answer`. |
| Client | `PUT /v1/targets/{id}/mute` | Mute (`muted: true`) or unmute notifications from the project a shared target belongs to, every session of it. A shared target says `muted`. Needs `see`. |
| Client | `GET /v1/shares`, `POST /v1/shares`, `POST /v1/shares/{id}/remove` | Shares made and shares received; share a project (by machine and root) with a person or a team, to see or to answer, optionally straight through; remove one, or leave one made to you. Needs `see` and `answer`. |
| Client | `GET /v1/teams`, `PUT /v1/teams/{id}/members`, `POST /v1/teams/{id}/members/remove`, `PUT /v1/teams/{id}/retention` | The person's teams; an admin adds, removes and promotes members and sets the default retention; anyone may leave. Needs `see` and `answer`. |
| Browser | `GET /v1/signin/methods` | Which sign-ins this server offers: password, Cloudflare Access, an OpenID Connect provider by name. |
| Browser | `GET /v1/signin/oidc` | Off to the provider to sign in; it comes back to `/v1/signin/oidc/callback`, then the docket. |
| Browser | `POST /v1/signin/access` | Behind Cloudflare Access: checks its token, then the same as signing in. |
| Any | `GET /v1/me` | Who the key acts for, its kind, scopes and expiry. |
| Machine | `POST /v1/device` | Start a device code: `deviceCode` (kept), `userCode` (shown), where to type it. A machine running Claude Code gets a session key; an app asks for `kind: client` with `see`, or `see` and `answer`; or for issue lists alone, with `lists:publish` or `lists:read`. |
| Machine | `POST /v1/device/token` | Poll: `pending`, `denied`, `expired`, or `approved` with the session key, once. |
| Client | `GET /v1/push/key`, `PUT /v1/push/subscription`, `POST /v1/push/unsubscribe` | Notifications to this device: the server's VAPID key, subscribe (to a browser push service only; `showText`, `notifyAt`), unsubscribe. Needs `see`. |
| Client | `GET /v1/signing-key`, `PUT /v1/signing-key` | This device's public signing key, by fingerprint. A response may then carry `nonce`, `asked` and `signature`, checked here and relayed as `signed` and `signature`. Needs `answer`. |
| Client | `PUT /v1/push/apns`, `POST /v1/push/apns/remove` | A native app's device token from Apple (hex; `environment` production or sandbox; `showText`; `notifyAt` and `badge`, each kept when left out). 404 when the server has no Apple push key. Needs `see`. |
| Client | `GET /v1/keys`, `POST /v1/keys`, `POST /v1/keys/{id}/revoke` | List the person's keys, issue one (shown once), revoke one. Needs `see` and `answer`. |
| List publisher | `PUT /v1/issue-lists/{project}` | One project's whole issue list, replacing the last: `format` (1), `name`, `asOf` (UTC, when it was last known true), `partial`, and `issues` (`id`, `title`, `state`; at most 5,000, in 1 MiB). `{project}` is an id the tool and its readers share, such as beads' `project_id`. Refused if older than the one here (409) or over five minutes ahead (400). Answers `changed`: false when only `asOf` moved. Needs `lists:publish`. |
| List publisher | `DELETE /v1/issue-lists/{project}` | Delete a list; answers the same if there is none. One not refreshed for 30 days is deleted too. Backups already made still hold it. Needs `lists:publish`. |
| List reader | `GET /v1/issue-lists`, `GET /v1/issue-lists/{project}` | The person's lists by project, name and `asOf`; and one whole, with an `ETag` to send back as `If-None-Match` (304 when it is the same). Needs `lists:read`. |
| List reader | `GET /v1/events` | With a `lists:read` key the stream carries only `issue-list` events, each naming the `project` whose list is new, changed or gone. None is sent when only `asOf` moved, so read again when your copy is over an hour old. |
| Client | `GET /v1/device/{code}`, `POST /v1/device/decide` | See which machine asks, and approve or refuse it. Needs `answer`. |

## The message formats

The models in `src/eponine/models.py` are the one place the formats are
written, both what the server takes and what it sends. Each reply and event is
checked against its model before it leaves. For clients in other languages
they are exported to `schema/v1/`:

| File | What it is |
| --- | --- |
| `docket.schema.json` | Every message as JSON Schema (2020-12), with the calls (`x-endpoints`) and the stream's events (`x-events`) |
| `docket.d.ts` | TypeScript types made from it, with lengths and patterns in the comments |
| `examples/*.json` | Messages that must be accepted, and ones that must be refused, for each message they name |

After changing a model, write the files again and commit them with it:

```
uv run python -m eponine.schema
```

The tests fail while the files are stale. They also check that the server
and a standard JSON Schema validator reach the same verdict on every example,
and that what the server really sends in a whole exchange fits the exported
file. Four rules can't be written in JSON Schema, so only the server checks
them: a tool's `content` and `meta` nest at most 8 levels deep; they hold no
number too large for JSON to carry; a queue or an issue list names each id
once; and a date is a real one.

## Where things are

In `src/eponine/`: `app.py` puts the server together; `api/` has its calls, a
module for each kind (sessions, answers, sharing, sign-in and so on), and in
`server.py` what they share: who may call what, and see what. `store.py` is
the database, and `migrations.py` every change to its shape. `page/` is what
a browser is given. `havresac/` is the service that holds files; it reaches
Eponine only through its calls.

## Tests

```
uv run playwright install chromium   # once, for the browser tests
uv run pytest
uv run pyright                       # types
```

The browser tests drive the docket page in Playwright's Chromium against a
real server on a free port; without the browser installed they are skipped.
Deprecation warnings fail the tests. All of it, and a check of the
dependencies for known vulnerabilities, runs on GitHub for every push.

## Releasing

Set the version in `pyproject.toml`, run `uv lock`, give it a part of its own
at the top of `CHANGELOG.md`, and match the image in `deploy/compose.yaml` when
the minor version changes. Once that is on `main`, push a tag named for it
(`git push origin v0.2.0`): GitHub runs every check, publishes the image for
x86-64 and ARM, and makes the release.

To report a security problem, see [SECURITY.md](SECURITY.md).

## Not done yet

- Sign-in through GitHub, which doesn't offer OpenID Connect for this;
  passwords, Cloudflare Access and OpenID Connect providers so far. OpenID
  Connect is tested against a stand-in provider, not yet a real one.
- The Tailscale recipe is written but not yet run. The Caddy and local-network
  ones were run in a test network; the Cloudflare Tunnel and Access one is in use.
