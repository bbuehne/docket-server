# Changelog

Versions are `major.minor.patch`. Until 1.0, a new minor version may change
how the server is set up or run, and says so here; a patch only mends. The
calls under `/v1/` keep working for existing clients throughout: a field may be
added, never removed or given another meaning. `GET /v1/health` gives the
version running, and `formats`, which changes whenever a message does.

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
