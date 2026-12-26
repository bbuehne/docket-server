// Eponine messages, api 1.
// Made from docket.schema.json by `python -m eponine.schema`: edit the server's models, not this.
// Lengths and patterns are in the comments; the server checks them, and refuses a message that breaks one.

export declare const API: 1
/** The fingerprint of these formats. The server reports its own at GET /v1/health: when the two differ,
 *  this copy is behind (or ahead of) the server, and should be copied again. */
export declare const FORMATS: "ea8fc7802208fc71"

/**
 * A native app's device token from Apple, as hex; `environment` is
 * `sandbox` for a development build, `production` otherwise.
 */
export interface ApnsDeviceIn {
  /** @pattern ^[0-9a-fA-F]{64,200}$ */
  deviceToken: string
  environment?: "production" | "sandbox"
  showText?: boolean
  notifyAt?: "low" | "medium" | "high" | "blocked" | null
  badge?: "all" | "questions" | "tasks" | "off" | null
}

export interface ApnsDeviceRemoveIn {
  /** @pattern ^[0-9a-fA-F]{64,200}$ */
  deviceToken: string
}

export interface ConnectIn {
  api?: number
  /**
   * @minLength 1
   * @maxLength 40
   * @pattern ^[A-Za-z0-9._:-]+$
   */
  tool: string
  /**
   * @minLength 1
   * @maxLength 128
   * @pattern ^[A-Za-z0-9._:-]+$
   */
  session: string
  /**
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  name: string
  /**
   * @maxLength 1024
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  cwd: string
  /**
   * @maxLength 1024
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  root: string
  /**
   * @maxLength 1024
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  repoRoot?: string | null
  /**
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  machine: string
  /**
   * @maxLength 1024
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  project?: string | null
  service?: ServiceIn | null
  /**
   * @maxItems 20
   * @each.minLength 1
   * @each.maxLength 40
   * @each.pattern ^[A-Za-z0-9._:-]+$
   */
  actions?: Array<string>
  /** @pattern ^[A-Za-z0-9_-]{22,64}$ */
  origin?: string | null
}

/**
 * `person` is the name of whoever the session's key acts for: its owner.
 * A response from anyone else names them in its own `person`.
 */
export interface Connected {
  api: number
  target: string
  person?: string | null
  devicesAt?: number | null
  decisions?: Array<Decision>
  drafts?: number
}

/**
 * A decision that can still be changed, as the server keeps it until its
 * session ends: what the target sent, its revision, whose it was, and as
 * `response` the newest response to it not yet settled, as an item has. The
 * owner sees them all, anyone else only their own.
 */
export interface Decided {
  id: string
  kind: string
  title: string
  content: { [key: string]: unknown }
  decidedAt: number
  revision: number
  person: string | null
  response?: Response | null
}

/**
 * Something its person has decided, which they can still change. `content`
 * is what they'd need to see again, and holds the decision itself: `how`
 * (`answered` or `dismissed`) and `answer` (`{choices, text}`, left out when
 * dismissed). When it, the title or the kind changes, the revision counts up.
 */
export interface DecidedIn {
  /**
   * @minLength 1
   * @maxLength 64
   * @pattern ^[A-Za-z0-9._:-]+$
   */
  id: string
  /**
   * @minLength 1
   * @maxLength 40
   * @pattern ^[A-Za-z0-9._:-]+$
   */
  kind: string
  /**
   * @minLength 1
   * @maxLength 500
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  title: string
  content?: { [key: string]: JsonValue }
  decidedAt: number
  /**
   * @minLength 1
   * @maxLength 64
   * @pattern ^[A-Za-z0-9._:-]+$
   */
  fromResponse?: string | null
}

/**
 * A project's decision on a stakeholder question, for its sessions: the
 * question, and what its owner decided. `answeredBy` names the stakeholder
 * whose answer the owner accepted as given; null when it is the owner's
 * own words.
 */
export interface Decision {
  id: number
  title: string
  context: string
  options: Array<string>
  decision: string
  answeredBy: string | null
  decidedAt: number
}

export interface DecisionsSeen {
  seen: number
}

/**
 * The stakeholder decisions a session has, by id. Until it says so, a
 * decision is offered to it again, since a reply can be lost on the way.
 */
export interface DecisionsSeenIn {
  /** @maxItems 50 */
  ids: Array<number>
}

/**
 * A device that signs answers which may reach a session: for the session
 * to trust before any answer comes. `label` is its key's label.
 */
export interface Device {
  fingerprint: string
  signerKey: string
  person: string
  label: string
  registeredAt: number
}

/** A signed-in person approving, or refusing, a machine's request. */
export interface DeviceDecideIn {
  /**
   * @minLength 1
   * @maxLength 20
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  userCode: string
  approve: boolean
}

export interface DeviceDecided {
  approved: boolean
}

/**
 * A request waiting for its person, as the approval page shows it:
 * which device asks, and what its key would let it do.
 */
export interface DeviceRequest {
  userCode: string
  label: string
  kind: "session" | "client"
  scopes: Array<string>
  expiresAt: number
}

/**
 * A device asking to be signed in. `label` names it in the person's
 * list of keys, such as "Sam's desktop, Claude Code". A machine running
 * Claude Code asks for a `session` key (the default); an app that shows and
 * answers the docket, such as a phone's, for a `client` key with `see`, or
 * `see` and `answer`; one that only publishes or reads issue lists, for
 * `lists:publish` or `lists:read`.
 */
export interface DeviceStartIn {
  /**
   * @minLength 1
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  label: string
  kind?: "session" | "client"
  /** @maxItems 2 */
  scopes?: Array<"see" | "answer" | "lists:publish" | "lists:read">
}

/**
 * What a machine shows its person: go to `verificationUri` and type
 * `userCode`. It keeps `deviceCode` to itself and polls with it every
 * `interval` seconds, for at most `expiresIn` seconds.
 */
export interface DeviceStarted {
  deviceCode: string
  userCode: string
  verificationUri: string
  expiresIn: number
  interval: number
}

/**
 * `approved` comes once, with the machine's new session key; asked again
 * after that, the answer is `expired`.
 */
export interface DeviceToken {
  status: "pending" | "approved" | "denied" | "expired"
  key: string | null
}

/** The machine asking whether its person has approved it yet. */
export interface DeviceTokenIn {
  /**
   * @minLength 1
   * @maxLength 100
   */
  deviceCode: string
}

export interface Devices {
  devices: Array<Device>
}

export interface Ended {
  ended: boolean
}

/**
 * What a stakeholder says of one file, by its place in the list, from 0.
 * Where one file is chosen, the chosen one is `yes` and no other has a vote.
 */
export interface FileVote {
  file: number
  vote?: "yes" | "no" | null
  /**
   * @maxLength 2000
   * @pattern ^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  comment?: string
}

/**
 * `formats` is the fingerprint of the message formats this server
 * speaks; the exported types carry the same as FORMATS.
 */
export interface Health {
  ok: boolean
  api: number
  version: string
  formats: string
  takes?: Array<string>
}

export interface Hello {
  api: number
}

/**
 * An issue list as it is read. A later version may add fields: ignore
 * ones you don't know. An id that isn't here is not in the list, which
 * doesn't mean there is no such issue.
 */
export interface IssueList {
  project: string
  format: number
  name: string
  asOf: string
  partial: boolean
  issues: Array<ListedIssue>
}

/**
 * A project's issue list is new, changed or gone: read it again. Sent only
 * to a key that reads issue lists, whose stream carries nothing else.
 */
export interface IssueListChanged {
  project: string
}

export interface IssueListDeleted {
  deleted: boolean
}

/**
 * One project's whole list, replacing the last. `asOf` is when the
 * publisher last knew it to be true, not when it was sent. `partial` says
 * issues were left out for room.
 */
export interface IssueListIn {
  format: 1
  /**
   * @minLength 1
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  name: string
  /** @pattern ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z$ */
  asOf: string
  partial?: boolean
  /** @maxItems 5000 */
  issues: Array<ListedIssue>
}

export interface IssueListSummary {
  project: string
  name: string
  asOf: string
}

/** `changed` is false when only `asOf` moved: then no event is sent. */
export interface IssueListTaken {
  project: string
  changed: boolean
}

export interface IssueLists {
  lists: Array<IssueListSummary>
}

/**
 * An item as the server keeps it: what the target sent, and its revision.
 * `response` is the newest answer to it not yet settled (waiting, with the
 * session, or held for review), so a client knows not to offer another.
 */
export interface Item {
  id: string
  kind: string
  title: string
  status: "open" | "assumed"
  content: { [key: string]: unknown }
  meta: { [key: string]: unknown }
  revision: number
  response?: Response | null
}

/**
 * One item a target puts in front of its person. `content` is what an
 * answer depends on: when it, the title or the kind changes, the item's
 * revision counts up. `meta` is what doesn't (priority, and the like).
 */
export interface ItemIn {
  /**
   * @minLength 1
   * @maxLength 64
   * @pattern ^[A-Za-z0-9._:-]+$
   */
  id: string
  /**
   * @minLength 1
   * @maxLength 40
   * @pattern ^[A-Za-z0-9._:-]+$
   */
  kind: string
  /**
   * @minLength 1
   * @maxLength 500
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  title: string
  status: "open" | "assumed"
  content?: { [key: string]: JsonValue }
  meta?: { [key: string]: JsonValue }
}

/**
 * @maxLength 20000
 * @pattern ^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
 */
export type JsonValue = string | number | boolean | Array<JsonValue> | { [key: string]: JsonValue } | null

/**
 * One of a person's keys, as the settings page lists it. The key itself
 * is never listed: only the server's hash of it is kept.
 */
export interface KeyInfo {
  id: number
  label: string
  kind: "session" | "client"
  scopes: Array<string>
  createdAt: number
  lastUsedAt: number | null
  expiresAt: number | null
  revokedAt: number | null
  isThisKey: boolean
}

/**
 * A new key, shown this once: `key` is the secret to put where it is
 * used, `issued` what the list will show for it.
 */
export interface KeyIssued {
  key: string
  issued: KeyInfo
}

/**
 * A key a person issues from the settings page: for a machine running
 * Claude Code (`session`), or for a program that reads, and perhaps answers,
 * their docket (`client`, with `see`, or `see` and `answer`), or that only
 * publishes or reads issue lists (`client`, with `lists:publish` or
 * `lists:read`).
 */
export interface KeyNewIn {
  /**
   * @minLength 1
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  label: string
  kind: "session" | "client"
  /** @maxItems 2 */
  scopes?: Array<"see" | "answer" | "lists:publish" | "lists:read">
  expiresInDays?: number | null
}

export interface KeyRevoked {
  revoked: boolean
}

export interface Keys {
  keys: Array<KeyInfo>
}

export interface LeftSeen {
  seen: number
}

/**
 * The votes left for an earlier session that this one has told Claude
 * of, by the ids of their responses, as DecisionsSeenIn.
 */
export interface LeftSeenIn {
  /**
   * @maxItems 50
   * @each.minLength 1
   * @each.maxLength 64
   * @each.pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  ids: Array<string>
}

/**
 * A person's vote on a question whose session ended without taking it,
 * for the next session of the same project on the same computer. `response`
 * is as that session would have got it: a signature covers that session's
 * id (`target`), not this one's. `item` is the question as it stands. To
 * refuse it, or hold it until a device is trusted, report the response's
 * outcome under that session's id; left/seen settles it.
 */
export interface LeftVote {
  session: string
  item: Item
  response: Response
}

/**
 * One issue. `state` is any short lowercase word: show one you don't know
 * as it is.
 */
export interface ListedIssue {
  /**
   * @minLength 1
   * @maxLength 100
   * @pattern ^[A-Za-z0-9._:-]+$
   */
  id: string
  /**
   * @maxLength 300
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  title: string
  /**
   * @maxLength 40
   * @pattern ^[a-z][a-z0-9_-]*$
   */
  state: string
}

/**
 * A page the tool made to show the files in: the bundle's last file. Or,
 * with `template`, one its person kept before, which is in no bundle.
 */
export interface MadePage {
  size: number
  /** @pattern ^[0-9a-f]{64}$ */
  digest: string
  /** @pattern ^[0-9a-f]{32}$ */
  template?: string | null
  /** @pattern ^[0-9a-f]{32}$ */
  changes?: string | null
}

/** Who a key acts for, and what it may do. */
export interface Me {
  person: string
  label: string
  kind: "session" | "client"
  scopes: Array<string>
  expiresAt: number | null
}

/** Mute, or unmute, notifications from a project shared with you. */
export interface MuteIn {
  muted: boolean
}

export interface Muted {
  muted: boolean
}

/** What a target made of a response it was given. */
export interface OutcomeIn {
  accepted: boolean
  /**
   * @maxLength 40
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  outcome?: string | null
  /**
   * @maxLength 2000
   * @pattern ^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  reason?: string | null
  waiting?: "trust" | null
}

export interface OutcomeTaken {
  state: "pending" | "delivered" | "accepted" | "review" | "dismissed" | "superseded"
}

/**
 * A file a stakeholder sent in, which the owner passed on. To fetch it, a
 * session asks /v1/targets/{id}/passed-files/{file}: it answers 404 once
 * the file is no longer kept.
 */
export interface PassedFile {
  id: number
  person: string
  name: string
  type: string
  size: number
  digest: string
}

/**
 * Where a session fetches a passed-on file, and until when: a GET, with
 * nothing but the ticket that is in the address.
 */
export interface PassedFileOpened {
  address: string
  expiresAt: number
}

/**
 * Stakeholders' words on a question that is still open, which its owner
 * passed on to the project's sessions. It decides nothing: it is something
 * to read, not an instruction. `note` is the owner's own.
 */
export interface PassedOn {
  id: number
  question: number
  title: string
  words: Array<PassedWords>
  note: string
  passedAt: number
  files?: Array<PassedFile>
}

export interface PassedOnSeen {
  seen: number
}

/** The words passed on that a session has, by id, as DecisionsSeenIn. */
export interface PassedOnSeenIn {
  /** @maxItems 50 */
  ids: Array<number>
}

/** What one stakeholder said, votes and comments included. */
export interface PassedWords {
  person: string
  text: string
}

/**
 * Any refusal. `detail` is words for a person, or, when a message failed
 * its checks, the list of what failed.
 */
export interface Problem {
  detail: string | Array<unknown>
}

/** The server's public key, which a browser subscribes with. */
export interface PushKey {
  publicKey: string
}

export interface PushKeys {
  /**
   * @minLength 1
   * @maxLength 200
   * @pattern ^[A-Za-z0-9_-]+=*$
   */
  p256dh: string
  /**
   * @minLength 1
   * @maxLength 100
   * @pattern ^[A-Za-z0-9_-]+=*$
   */
  auth: string
}

/**
 * A device's push subscription, as its browser gives it, and whether
 * its notifications may show the question itself (they don't, unless asked).
 */
export interface PushSubscribeIn {
  /**
   * @minLength 1
   * @maxLength 2048
   * @pattern ^https://[^\s]+$
   */
  endpoint: string
  keys: PushKeys
  showText?: boolean
  notifyAt?: "low" | "medium" | "high" | "blocked" | null
}

export interface PushSubscribed {
  subscribed: boolean
  showText: boolean
  notifyAt?: "low" | "medium" | "high" | "blocked" | null
  badge?: "all" | "questions" | "tasks" | "off" | null
}

export interface PushUnsubscribeIn {
  /**
   * @minLength 1
   * @maxLength 2048
   */
  endpoint: string
}

export interface QueueChanged {
  target: string
  items: Array<Item>
  decided?: Array<Decided>
}

export interface QueueIn {
  /** @maxItems 500 */
  items: Array<ItemIn>
  /** @maxItems 30 */
  decided?: Array<DecidedIn>
}

export interface QueueTaken {
  items: Array<Revision>
  decided?: Array<Revision>
}

/**
 * A person's decision on a response held for review. Sending it on may
 * be signed, like a response: the signature then covers the response as it
 * will go out (its action, perhaps `followup`; the item's current revision;
 * asCorrection true), with this nonce and time.
 */
export interface ResolveIn {
  decision: "send" | "dismiss"
  sentAt?: number | null
  /** @pattern ^[A-Za-z0-9_-]{16,64}$ */
  nonce?: string | null
  /** @pattern ^[0-9a-f]{64}$ */
  asked?: string | null
  /** @pattern ^[A-Za-z0-9_-]{22,64}$ */
  origin?: string | null
  signature?: Signature | null
}

/**
 * A person's response to one item. `itemRevision` is the revision they
 * saw; `asCorrection` says they know Claude moved on and send it anyway.
 */
export interface RespondIn {
  action: "answer" | "finish" | "defer" | "discuss" | "send" | "keep" | "change" | "decline"
  itemRevision: number
  /**
   * @minLength 1
   * @maxLength 40
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  client: string
  /**
   * @maxItems 12
   * @each.maxLength 300
   * @each.pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  choices?: Array<string>
  /**
   * @maxLength 20000
   * @pattern ^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  text?: string
  isDone?: boolean | null
  isDeferred?: boolean | null
  /**
   * @maxLength 500
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  group?: string | null
  asCorrection?: boolean
  sentAt?: number | null
  /** @pattern ^[A-Za-z0-9_-]{16,64}$ */
  nonce?: string | null
  /** @pattern ^[0-9a-f]{64}$ */
  asked?: string | null
  /** @pattern ^[A-Za-z0-9_-]{22,64}$ */
  origin?: string | null
  signature?: Signature | null
}

/**
 * One response, as both a target and a client see it. `action` is
 * `followup` when a person sent a held response on and nothing is left for
 * it to answer: the target passes it on as a message.
 */
export interface Response {
  id: string
  target: string
  item: string
  title?: string | null
  itemRevision: number
  client: string
  action: "answer" | "finish" | "defer" | "discuss" | "send" | "keep" | "change" | "decline" | "followup"
  body: ResponseBody
  asCorrection: boolean
  sentAt: number | null
  receivedAt: number
  state: "pending" | "delivered" | "accepted" | "review" | "dismissed" | "superseded"
  conflict: "gone" | "pending" | "changed" | "moved_on" | "rejected" | "shared" | null
  reason: string | null
  outcome: string | null
  settledAt: number | null
  signed: string | null
  signature: Signature | null
  signerKey: string | null
  person?: string | null
  waiting?: "trust" | null
}

/**
 * What a person said. `isDone` and `isDeferred` are null unless one of them
 * was pressed; `group` is null unless the response sends a group.
 */
export interface ResponseBody {
  choices: Array<string>
  text: string
  isDone: boolean | null
  isDeferred: boolean | null
  group: string | null
}

export interface Responses {
  responses: Array<Response>
  devicesAt?: number | null
  decisions?: Array<Decision>
  passedOn?: Array<PassedOn>
  left?: Array<LeftVote>
  drafts?: number
}

export interface Revision {
  id: string
  revision: number
}

export interface Sender {
  person: string
  canUpload: boolean
}

/**
 * What a service (the tool a target runs, such as CC-Docket) is called to
 * people. Eponine only carries its items: a notification about them is
 * titled with this name, never Eponine's.
 */
export interface ServiceIn {
  /**
   * @minLength 1
   * @maxLength 60
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  name: string
}

export interface Settings {
  movedOn: "review" | "correction"
}

export interface SettingsIn {
  movedOn: "review" | "correction"
}

export interface Share {
  id: number
  owner: string
  project: string
  root: string | null
  machine: string | null
  person: string | null
  team: string | null
  canAnswer: boolean
  straightThrough: boolean
  createdAt: number
  stakeholder?: boolean
  canUpload?: boolean
}

/**
 * Share one of your projects (as its sessions report it: the machine and
 * the project's root) with a person, by name, or a team you're in. Seeing
 * is always granted; answering only with `canAnswer`, and those answers
 * wait for your OK unless `straightThrough`.
 */
export interface ShareIn {
  /**
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  machine: string
  /**
   * @minLength 1
   * @maxLength 1024
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  root: string
  /**
   * @minLength 1
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  person?: string | null
  team?: number | null
  canAnswer?: boolean
  straightThrough?: boolean
  stakeholder?: boolean
  canUpload?: boolean
}

/**
 * Shares you gave (with your project's root and machine) and shares
 * that reach you (with only the project's name).
 */
export interface Shares {
  given: Array<Share>
  received: Array<Share>
}

/** A file as a question names it, in the order of its bundle. */
export interface ShownFile {
  /**
   * @minLength 1
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  label: string
  /**
   * @maxLength 100
   * @pattern ^[a-z]+/[a-z0-9.+-]+$
   */
  type?: string | null
  size?: number | null
  /** @pattern ^[0-9a-f]{64}$ */
  digest?: string | null
}

/**
 * Files, held by Havresac, for a question's stakeholders to look at, and
 * what is asked about them: a vote for one of them, or yes or no to each;
 * comments; both; or neither.
 */
export interface ShownFiles {
  /** @pattern ^[a-z0-9]{26,64}$ */
  bundle: string
  /**
   * @minLength 1
   * @maxLength 40
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  digest: string
  /** @maxItems 20 */
  items: Array<ShownFile>
  vote?: "one" | "each" | null
  comments?: boolean
  layout?: "gallery" | "compare" | "listen" | "read" | null
  page?: MadePage | null
}

/** A person signing in from a browser with a local password. */
export interface SignInIn {
  /**
   * @minLength 1
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  name: string
  /**
   * @minLength 1
   * @maxLength 1024
   */
  password: string
}

/**
 * How this server lets a browser sign in. `oidc` names the provider
 * when there is one: the page offers "Sign in with <oidc>".
 */
export interface SignInMethods {
  password: boolean
  access: boolean
  oidc: string | null
}

/**
 * A device's signature over a response: `key` is its signing key's
 * fingerprint, `value` the signature (r and s, 64 bytes, base64url).
 */
export interface Signature {
  /** @pattern ^[0-9A-F]{4}(-[0-9A-F]{4}){4}$ */
  key: string
  /**
   * @minLength 80
   * @maxLength 90
   * @pattern ^[A-Za-z0-9_-]+$
   */
  value: string
}

/** Signed in: the key is in an HttpOnly cookie, never in the reply. */
export interface SignedIn {
  person: string
  expiresAt: number
}

/** This device's signing key, by its fingerprint; null before it has one. */
export interface SigningKey {
  fingerprint: string | null
}

/**
 * A device's public signing key: a raw, uncompressed P-256 point
 * (65 bytes), base64url, as WebCrypto's exportKey('raw') gives it.
 */
export interface SigningKeyIn {
  /**
   * @minLength 86
   * @maxLength 88
   * @pattern ^[A-Za-z0-9_-]+=*$
   */
  publicKey: string
}

export interface StakeholderAnswer {
  id: number
  person: string
  choice: string | null
  text: string
  votes: Array<FileVote>
  words: string
  answeredAt: number
  passedOnAt?: number | null
}

/**
 * A stakeholder's answer: one of the options, some words, votes and
 * comments on the question's files, or any of these together.
 */
export interface StakeholderAnswerIn {
  /**
   * @maxLength 300
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  choice?: string | null
  /**
   * @maxLength 4000
   * @pattern ^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  text?: string
  /** @maxItems 20 */
  votes?: Array<FileVote>
}

/** A stakeholder question changed: read it again. */
export interface StakeholderChanged {
  id: number
}

/**
 * The owner's decision: a stakeholder's answer as given (`answer`), and
 * or the owner's own words (`text`), which then are the decision.
 */
export interface StakeholderDecideIn {
  answer?: number | null
  /**
   * @maxLength 4000
   * @pattern ^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  text?: string
}

/** The owner's edits to a draft as they send it; what is left out stays. */
export interface StakeholderEditIn {
  /**
   * @minLength 1
   * @maxLength 300
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  title?: string | null
  /**
   * @maxLength 4000
   * @pattern ^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  context?: string | null
  options?: Array<string> | null
  /**
   * @maxLength 300
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  recommend?: string | null
  to?: Array<string> | null
}

export interface StakeholderOpened {
  person: string
  openedAt: number
}

/**
 * What the owner passes on to the project's sessions while the question
 * stays open: some answers, or files that were sent in, or both, by id, with
 * a note of their own if they like.
 */
export interface StakeholderPassOnIn {
  /** @maxItems 50 */
  answers?: Array<number>
  /** @maxItems 50 */
  files?: Array<number>
  /**
   * @maxLength 4000
   * @pattern ^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  note?: string
}

/**
 * A stakeholder question, as its owner or one of its stakeholders sees
 * it. A stakeholder sees the project's name and owner, not its machine or
 * root, and only their own answer.
 */
export interface StakeholderQuestion {
  id: number
  project: string
  owner: string
  machine: string | null
  root: string | null
  title: string
  context: string
  options: Array<string>
  recommend: string | null
  to: Array<string>
  state: "draft" | "out" | "decided" | "withdrawn"
  createdAt: number
  sentAt: number | null
  decidedAt: number | null
  decision: string | null
  files: ShownFiles | null
  answers: Array<StakeholderAnswer>
  opened: Array<StakeholderOpened>
  mine: boolean
  wantsFiles?: boolean
  uploads?: Array<Upload>
  canUpload?: boolean
  senders?: Array<Sender>
}

/**
 * A question a session proposes for its project's stakeholders. `to`
 * names the stakeholders it is for; empty means all of them.
 */
export interface StakeholderQuestionIn {
  /**
   * @minLength 1
   * @maxLength 300
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  title: string
  /**
   * @maxLength 4000
   * @pattern ^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  context?: string
  /**
   * @maxItems 10
   * @each.minLength 1
   * @each.maxLength 300
   * @each.pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  options?: Array<string>
  /**
   * @maxLength 300
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  recommend?: string | null
  /**
   * @maxItems 50
   * @each.minLength 1
   * @each.maxLength 200
   * @each.pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  to?: Array<string>
  files?: ShownFiles | null
  wantsFiles?: boolean
}

export interface StakeholderQuestions {
  questions: Array<StakeholderQuestion>
}

export interface StakeholderSettings {
  approveEach: boolean
  showNewPages: boolean
  stakeholders: Array<string>
  discord?: boolean
  unmentioned?: Array<string>
}

/**
 * Whether a project's stakeholder questions wait for its owner to send
 * each (`approveEach`, the default) or go out at once; whether, going out at
 * once, one with a page its tool made still waits for the owner to look at
 * that page (`showNewPages`, off by default); and the Discord
 * channel webhook its notices go to (`discordWebhook`; empty to remove).
 * What is left out stays.
 */
export interface StakeholderSettingsIn {
  approveEach?: boolean | null
  showNewPages?: boolean | null
  /**
   * @maxLength 300
   * @pattern ^(https://[^\s]+)?$
   */
  discordWebhook?: string | null
}

export interface Target {
  id: string
  tool: string
  name: string
  cwd: string
  root: string
  repoRoot: string | null
  machine: string
  project: string | null
  connectedAt: number
  lastSeen: number
  endedAt: number | null
  owner?: string | null
  access?: "owner" | "see" | "answer"
  muted?: boolean | null
  actions?: Array<string>
  origin?: string | null
}

export interface TargetWithItems {
  id: string
  tool: string
  name: string
  cwd: string
  root: string
  repoRoot: string | null
  machine: string
  project: string | null
  connectedAt: number
  lastSeen: number
  endedAt: number | null
  owner?: string | null
  access?: "owner" | "see" | "answer"
  muted?: boolean | null
  actions?: Array<string>
  origin?: string | null
  items: Array<Item>
  decided?: Array<Decided>
}

export interface Targets {
  targets: Array<TargetWithItems>
}

/**
 * A team a person belongs to. Its members are listed by name only:
 * never their sessions, which stay their own.
 */
export interface Team {
  id: number
  name: string
  retentionDays: number | null
  admin: boolean
  members: Array<TeamMember>
}

export interface TeamMember {
  name: string
  admin: boolean
}

/**
 * A team admin adding a person to the team, or changing whether they
 * are an admin too.
 */
export interface TeamMemberIn {
  /**
   * @minLength 1
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  person: string
  admin?: boolean
}

export interface TeamRemoveIn {
  /**
   * @minLength 1
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  person: string
}

/**
 * How long the team's members' projects keep what is settled, unless a
 * project says otherwise; null for the server's default.
 */
export interface TeamRetentionIn {
  days: number | null
}

export interface Teams {
  teams: Array<Team>
}

/**
 * A file a stakeholder sent in under a question: its sender and the
 * question's owner see it, and nobody else. Null `arrivedAt`: not all of it
 * has come yet.
 */
export interface Upload {
  id: number
  person: string
  name: string
  type: string
  size: number
  digest: string
  bundle: string
  addedAt: number
  arrivedAt: number | null
  passedOnAt?: number | null
}

/** A file a stakeholder is about to send in under a question. */
export interface UploadIn {
  /**
   * @minLength 1
   * @maxLength 200
   * @pattern ^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$
   */
  name: string
  /**
   * @maxLength 100
   * @pattern ^[a-z]+/[a-z0-9.+-]+$
   */
  type: string
  size: number
  /** @pattern ^[0-9a-f]{64}$ */
  digest: string
}

/** Where a file's bytes go, piece by piece, and what lets them in. */
export interface UploadStarted {
  upload: Upload
  address: string
  ticket: string
  expiresAt: number
}

/** Each event on the client stream, by name, and what its data holds. */
export interface Events { hello: Hello, target: Target, queue: QueueChanged, response: Response, stakeholder: StakeholderChanged, "issue-list": IssueListChanged }
