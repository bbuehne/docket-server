# Changelog

Versions are `major.minor.patch`. Until 1.0, a new minor version may change
how the server is set up or run, and says so here; a patch only mends. The
calls under `/v1/` keep working for existing clients throughout: a field may be
added, never removed or given another meaning. `GET /v1/health` gives the
version running, and `formats`, which changes whenever a message does.

## Unreleased

Upgrading changes the database once (to change 6), having first copied it.

### Added

- An answer can be changed after it was given, and a question dismissed
  without one, when the tool that asked takes that. Someone a project is
  shared with can change their own answers; each change waits for the owner's
  OK. For tools: `actions` and `decided`, and the new responses `change` and
  `decline`.
- A tool can give its session an id of its own (`origin`), which devices then
  sign with each answer to it.
- `GET /v1/health` lists what else the server takes, as `takes`.

### Changed

- What people said to a stakeholder question and the files they sent are
  ticked, and passed on together with one button.

## 0.6.0 (2026-12-25)

Upgrading changes the database once (to change 5), having first copied it. It
also changes Havresac's own database once (to change 3), which is not copied
first: if you may want to go back, stop Havresac and copy its folder before.

### Added

- A stakeholder question can ask for files, and the people its owner lets can
  send photos, recordings, videos, PDFs and logs on the page. Only the owner
  sees them, and ticks which ones a session gets. New settings for Havresac:
  `uploaded_file_mb`, `uploads_per_person_gb` and `types.uploaded`.
- A vote on a question whose session has ended goes to the next session of the
  same project on the same computer.
- A response carries the title of what it answers.
- A session is told how many stakeholder questions of its project wait for their
  owner to send them (`drafts`).
- A draft of a stakeholder question says who it would go to, or that its project
  has no stakeholders yet, and one can be added right there.
- An answer given on the docket page can be undone for six seconds before it
  goes. Settings can switch that off.
- On a computer the docket page can be used from the keyboard: a number picks
  that option, J and K move through the queue.

### Changed

- The docket page is new. On a computer it is a desk: what to show, the queue,
  and the open question side by side. On a phone it is one question at a time,
  on its project's colour, with the whole list a press away. The queue is in
  sections by what waiting costs, and Claude's own pick is marked among the
  options with its reason. Theme, notifications, stored files, keys and
  signing out are under Settings. Nothing changes for sessions or other clients.
  Its two typefaces are served with it, under the SIL Open Font License.

### Fixed

- A new session was offered the answers an owner had passed on also for questions
  decided long before. It now gets the decision only.
- Signing out while a page was still loading could show the wrong reason, or
  leave what arrived afterwards in the page. Both are gone.
- A session's read that was still open when the session ended could take an
  answer nobody was there to get, which then came two minutes late. The read now
  ends with the session.

## 0.5.0 (2026-12-24)

### Added

- A question's files open on a review page in a tab of its own, laid out as
  the tool asks (`layout`) or by what they are: a gallery, a comparison,
  recordings to listen to, documents to read.
- A tool can make a page of its own to show files in. It needs a second address
  for Havresac (`EPONINE_PAGES_URL`), where such pages run shut off from
  everything else. Without one they are not taken. See `docs/havresac.md`.
- Such a page can be kept as a template, for tools to use again. A tool can
  propose a new version; it is used once the owner accepts it, and the ones before
  can be gone back to.
- Stakeholder questions can have files to look at, vote on and comment on. A
  question stays open until its owner decides it, and until then each person can
  come back and change their answer. The owner sees who has opened it and what
  everyone said, and can pass answers on to the project's sessions before deciding.

## 0.4.0 (2026-12-24)

### Added

- Files with questions and tasks: recordings to play, pictures to see, PDFs and
  videos to open, on the docket page. They are held by Havresac, an optional
  service in the same image, which deletes them once they are no longer needed.
  See `docs/havresac.md`. Nothing changes for a server without it.
- Voting and commenting on a question's files: choose one, or yes or no for
  each. Up to three files are voted on inside the question, more on a page of
  their own. It all goes as one signed answer. See `docs/havresac.md`.
- The docket page lists everything newest first, each item with its project.
  **By urgency** and **By project** are the other two orders, and the page
  remembers which you chose.
- On the docket page, web addresses are links, and commands and paths have a
  Copy button. A row says what Claude would pick, and a line above the list
  says how many items there are and how many the filters hide.

### Fixed

- A page left open while the server was updated went on as the old version
  without a word. From this version on it says so, with a button to reload.
- Forgetting a key just as the page opened could leave this browser's
  notifications on the server's list.
- On a narrow screen the bar's "Live" and the person's name no longer overlap.

## 0.3.1 (2026-12-24)

### Fixed

- Someone whose answers go straight through could send on an answer the owner
  had held for themselves. They can now send on only their own.
- A project whose root is `/` (a session in a container, say) broke sharing and
  stakeholder questions, for its owner and for whoever it was shared with.
- An answer replaced, sent or dismissed at the moment something else happened to
  it could be delivered twice over, or come back after being dismissed.
- The page could go on saying an answer was with the session, after a dropped
  connection, when the session had long since taken it.
- An answer the session refused waits for its person as long as it takes. It was
  deleted with the settled ones.
- Sessions learn of a new device at once also when a share is changed or a team
  gains a member. Before, its first answer waited to be trusted.
- Someone who starts to watch the backups is told at once of any that have
  stopped, though another person was told before.
- The copy made before an upgrade is always of the database as it is then, also
  after an earlier upgrade was gone back from.
- An issue list deleted because nobody refreshed it is told of like any other
  change.
- "Turn on" for a browser's notifications never finished. It does; they last
  through a new sign-in, and end when their person signs out or forgets the key.
- A sign-in through an identity provider counts only in the browser that began
  it.
- The owner of a stakeholder question can accept only the answer they read. One
  changed since is refused, and shown as it is now.
- What is being written under a stakeholder question stays when any of them
  changes or a reading fails, and a button pressed twice sends once.
- A notification that failed is tried again only for someone it still concerns:
  not after a share ended, a project was muted or a question was answered.
- A link told to a Discord channel is to the address the owner's page uses, not
  the one the session happens to call.
- Many questions between other people no longer push a stakeholder's own out of
  their list.
- The docket page notices a connection that has died without saying so, and
  connects again at once when the network returns.
- An option picked, then taken away by the session, is no longer sent. Words
  written while an answer is on its way are kept. An option too long to be sent
  says so.
- The keyboard keeps its place on the page: the cursor in what is typed, and the
  button or card it was on, also as the minutes pass and when a row is opened.
- "Clear all moved-on" clears only what the search and the filters leave.
- A link to a decided question shows it.
- Approving a machine lets in the one shown, not another whose code was typed
  since.
- Whoever answered hears what became of it, also once the project is no longer
  shared with them. Clients hear when a session that came back is offered an
  answer again, and a queue is never told with an older answer than was told
  before.
- An address that is none, given for a browser's notifications, and a share
  removed as it was made again, were answered with a server error.
- Long names no longer run off a narrow screen.

## 0.3.0 (2026-12-23)

Upgrading changes the database once (to change 3), having first copied it.

### Added

- **Issue lists.** A tool can publish the ids, titles and states of a project's
  issues, and its person's other programs can read them: `/v1/issue-lists`. Two
  new kinds of key, `lists:publish` and `lists:read`, do that and nothing else.

### Fixed

- A container serving with a certificate of its own was reported "unhealthy"
  while it worked.

### Changed

- The hosting guide says what was run for Caddy and for a home network, and
  what wasn't.
- Dependencies updated.

## 0.2.0 (2026-12-23)

The first numbered release since the project was named Eponine, and the first
with a ready-made image.

### Added

- **A ready-made image** for x86-64 and ARM, `ghcr.io/bbuehne/eponine`, and one
  file to start it with: `deploy/compose.yaml`.
- **Signatures cover the question's own words** (`asked`), so a session can
  tell that the person was shown what it asked. Worked examples for other
  clients are in `schema/v1/signing-vectors.json`. Clients that don't send it
  keep working.
- Sharing a project with a person or a team, stakeholder questions, notices to
  a Discord channel, native iPhone notifications, sign-in through Cloudflare
  Access or an OpenID Connect provider, and signing a machine in by code.
- Daily backups, and a notification when they stop.
- Database changes are numbered, and the database is copied before each.

### Changed

- **docket-server is now Eponine.** Old settings and database names are still
  read; docs/self-hosting.md says how to move a container's data across.
- A queue that names one item twice, or holds a number JSON can't carry (such
  as NaN), is refused with the reason. Such a number used to stop its person's
  whole list from loading.
- A refused message no longer repeats what was sent.
- Sharing a project, or ending it, shows at once on the other person's open
  page or app. It used to stay on their screen until they next loaded it.
- The page says so in words when it can't reach the server.

## 0.1.0 (2026-12-18)

The first version, as docket-server.
