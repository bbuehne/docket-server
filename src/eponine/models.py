"""The messages the server takes and sends, in both directions.

These models are the one place the formats are written. What comes in is
checked against them before anything else sees it; what goes out is checked
against them before it leaves, so the server cannot send a shape it has not
described.

Text from a target was written by a model, and text from a client is what a
person typed: either may be hostile. So every string has a cap, single-line
fields refuse control characters, multi-line ones allow only newline, return
and tab, and characters that reorder text on screen are refused everywhere.
Unknown fields are refused, so a misspelt field is an error, not ignored.

The rules are regular expressions rather than code, so they travel with the
schema: each one reads the same in Python, Rust (Pydantic's engine) and
ECMAScript.
"""

from __future__ import annotations

import datetime
import sys
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

API = 1

#: Control characters, and the bidirectional embeddings, overrides and
#: isolates that make text read one way and mean another.
LINE_PATTERN = r'^[^\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$'
#: As LINE_PATTERN, but newline, return and tab are allowed.
TEXT_PATTERN = r'^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]*$'
NAME_PATTERN = r'^[A-Za-z0-9._:-]+$'
#: How deep a tool's content may nest: the content object is level 0, and a
#: value inside it, of any type, is one level down. JSON Schema can't say
#: this; the server checks it, and a sender should keep well inside it.
MAX_DEPTH = 8


def _line(max_length: int, min_length: int = 0) -> Any:
    return Field(pattern=LINE_PATTERN, min_length=min_length, max_length=max_length)


def _text(max_length: int) -> Any:
    return Field(pattern=TEXT_PATTERN, max_length=max_length)


def _name(max_length: int) -> Any:
    return Field(pattern=NAME_PATTERN, min_length=1, max_length=max_length)


def _plain(value: Any, at: int = 0) -> Any:
    """Not nested too deeply, and holding only numbers every reader of JSON
    can hold: Python reads NaN, Infinity and 1e999, but could never write them
    in a reply, so one would stop its person's whole list from loading."""
    if at > MAX_DEPTH:
        raise ValueError('nested too deeply')
    if isinstance(value, int | float) and not abs(value) <= sys.float_info.max:
        raise ValueError('a number JSON cannot carry')
    if isinstance(value, list):
        for one in value:
            _plain(one, at + 1)
    elif isinstance(value, dict):
        for one in value.values():
            _plain(one, at + 1)
    return value


# A tool's own content: plain JSON whose strings and keys keep the text rules.
type JsonValue = (
    Annotated[str, _text(20000)]
    | int | float | bool | None
    | list[JsonValue]
    | dict[Annotated[str, _line(200)], JsonValue]
)
Json = Annotated[dict[Annotated[str, _line(200)], JsonValue], AfterValidator(_plain)]


#: What a client key may do. `see` and `answer` are about the docket; a key for
#: issue lists publishes them or reads them, and does nothing else.
Scope = Literal['see', 'answer', 'lists:publish', 'lists:read']


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


# -- what a target sends ---------------------------------------------------------


class ServiceIn(Strict):
    """What a service (the tool a target runs, such as CC-Docket) is called to
    people. Eponine only carries its items: a notification about them is
    titled with this name, never Eponine's."""

    name: Annotated[str, _line(60, min_length=1)]


class ConnectIn(Strict):
    api: int = API
    tool: Annotated[str, _name(40)]
    session: Annotated[str, _name(128)]
    name: Annotated[str, _line(200)]
    cwd: Annotated[str, _line(1024)]
    root: Annotated[str, _line(1024)]
    repoRoot: Annotated[str, _line(1024)] | None = None
    machine: Annotated[str, _line(200)]
    #: The project the session works in, by the rule CC-Docket and its clients share:
    #: the main working tree's top-level folder, else the nearest folder
    #: above holding a beads project, else null. Normalized by the sender.
    project: Annotated[str, _line(1024)] | None = None
    #: The service registering itself as it connects: what it is called to
    #: people. Kept for this person and tool until it says otherwise.
    service: ServiceIn | None = None
    #: What this session can apply beyond answering, finishing, deferring,
    #: discussing, sending a group and keeping: `change`, `decline`. A client
    #: offers no more than that. Send it only if the server's `takes` (see
    #: Health) names `actions`. An action the server doesn't know is ignored.
    actions: Annotated[list[Annotated[str, _name(40)]], Field(max_length=20)] = Field(default_factory=list)
    #: An id of the session's own making: random, and kept for as long as the
    #: session is. Devices sign it with each answer, so an answer signed for
    #: one session is no answer to another. Only if `takes` names `origin`.
    origin: Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]{22,64}$')] | None = None


class ItemIn(Strict):
    """One item a target puts in front of its person. `content` is what an
    answer depends on: when it, the title or the kind changes, the item's
    revision counts up. `meta` is what doesn't (priority, and the like)."""

    id: Annotated[str, _name(64)]
    kind: Annotated[str, _name(40)]
    title: Annotated[str, _line(500, min_length=1)]
    status: Literal['open', 'assumed']
    content: Json = Field(default_factory=dict)
    meta: Json = Field(default_factory=dict)


class DecidedIn(Strict):
    """Something its person has decided, which they can still change. `content`
    is what they'd need to see again, and holds the decision itself: `how`
    (`answered` or `dismissed`) and `answer` (`{choices, text}`, left out when
    dismissed). When it, the title or the kind changes, the revision counts up."""

    id: Annotated[str, _name(64)]
    kind: Annotated[str, _name(40)]
    title: Annotated[str, _line(500, min_length=1)]
    content: Json = Field(default_factory=dict)
    decidedAt: Annotated[float, Field(ge=0)]
    #: The id of the response this decision came from. Null when it was made
    #: in the session itself. Whoever sent that response may see the decision,
    #: and ask to change it; nobody else but the owner may.
    fromResponse: Annotated[str, _name(64)] | None = None


def _each_once(items: list[Any]) -> list[Any]:
    seen: set[str] = set()
    for item in items:
        if item.id in seen:
            raise ValueError(f'{item.id} is listed twice')
        seen.add(item.id)
    return items


class QueueIn(Strict):
    #: Each id once. JSON Schema can't say this; the server checks it.
    items: Annotated[list[ItemIn], Field(max_length=500), AfterValidator(_each_once)]
    #: The latest decisions that can still be changed, newest first. Whole each
    #: time, like the items: one left out is gone. Send it only if the server's
    #: `takes` (see Health) names `decided`.
    decided: Annotated[list[DecidedIn], Field(max_length=30), AfterValidator(_each_once)] = Field(default_factory=list)


class MuteIn(Strict):
    """Mute, or unmute, notifications from a project shared with you."""

    muted: bool


class Muted(Strict):
    muted: bool


class DecisionsSeenIn(Strict):
    """The stakeholder decisions a session has, by id. Until it says so, a
    decision is offered to it again, since a reply can be lost on the way."""

    ids: Annotated[list[int], Field(min_length=1, max_length=50)]


class DecisionsSeen(Strict):
    seen: int


class PassedOnSeenIn(Strict):
    """The words passed on that a session has, by id, as DecisionsSeenIn."""

    ids: Annotated[list[int], Field(min_length=1, max_length=50)]


class PassedOnSeen(Strict):
    seen: int


class LeftSeenIn(Strict):
    """The votes left for an earlier session that this one has told Claude
    of, by the ids of their responses, as DecisionsSeenIn."""

    ids: Annotated[list[Annotated[str, _line(64, min_length=1)]], Field(min_length=1, max_length=50)]


class LeftSeen(Strict):
    seen: int


class OutcomeIn(Strict):
    """What a target made of a response it was given."""

    accepted: bool
    outcome: Annotated[str, _line(40)] | None = None
    reason: Annotated[str, _text(2000)] | None = None
    #: With accepted false: not a refusal, but "I have it and hold it until my
    #: person does something here". `trust`: until they trust the device that
    #: signed it. The response stays open; its final outcome comes later.
    waiting: Literal['trust'] | None = None


# -- what a client sends -----------------------------------------------------------

#: What a person can do with an item. `keep` is for an item Claude moved on
#: from: keep what it went with, and let the item go.
#: `change` is a new answer in place of a decision (see Decided), with
#: `itemRevision` and `asked` those of the decision. `decline` says a question
#: won't be answered. Both only for a target whose `actions` name them.
Action = Literal['answer', 'finish', 'defer', 'discuss', 'send', 'keep', 'change', 'decline']


class RespondIn(Strict):
    """A person's response to one item. `itemRevision` is the revision they
    saw; `asCorrection` says they know Claude moved on and send it anyway."""

    action: Action
    itemRevision: int
    client: Annotated[str, _line(40, min_length=1)]
    choices: Annotated[list[Annotated[str, _line(300)]], Field(max_length=12)] = Field(default_factory=list)
    text: Annotated[str, _text(20000)] = ''
    isDone: bool | None = None
    isDeferred: bool | None = None
    group: Annotated[str, _line(500)] | None = None
    asCorrection: bool = False
    sentAt: float | None = None
    #: With a signature: a value of the device's choosing, used once, so a
    #: session can refuse a signed answer sent to it twice.
    nonce: Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]{16,64}$')] | None = None
    #: The SHA-256, in hex, of the item's kind, title and content as this
    #: device showed them, as canonical JSON (RFC 8785). Covered by the
    #: signature, so the session can check it was its own question.
    asked: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')] | None = None
    #: The target's `origin`, when it has one. Covered by the signature.
    origin: Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]{22,64}$')] | None = None
    signature: Signature | None = None


class Signature(Strict):
    """A device's signature over a response: `key` is its signing key's
    fingerprint, `value` the signature (r and s, 64 bytes, base64url)."""

    key: Annotated[str, Field(pattern=r'^[0-9A-F]{4}(-[0-9A-F]{4}){4}$')]
    value: Annotated[str, Field(min_length=80, max_length=90, pattern=r'^[A-Za-z0-9_-]+$')]


class ResolveIn(Strict):
    """A person's decision on a response held for review. Sending it on may
    be signed, like a response: the signature then covers the response as it
    will go out (its action, perhaps `followup`; the item's current revision;
    asCorrection true), with this nonce and time."""

    decision: Literal['send', 'dismiss']
    sentAt: float | None = None
    nonce: Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]{16,64}$')] | None = None
    #: The SHA-256, in hex, of the item's kind, title and content as the
    #: device shows them now, as canonical JSON (RFC 8785). Covered by the
    #: signature, so the session can check it was its own question.
    asked: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')] | None = None
    #: The target's `origin`, when it has one. Covered by the signature.
    origin: Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]{22,64}$')] | None = None
    signature: Signature | None = None


MovedOn = Literal['review', 'correction']


class SettingsIn(Strict):
    movedOn: MovedOn


# -- signing in --------------------------------------------------------------------------


class SignInIn(Strict):
    """A person signing in from a browser with a local password."""

    name: Annotated[str, _line(200, min_length=1)]
    password: Annotated[str, Field(min_length=1, max_length=1024)]


class DeviceStartIn(Strict):
    """A device asking to be signed in. `label` names it in the person's
    list of keys, such as "Sam's desktop, Claude Code". A machine running
    Claude Code asks for a `session` key (the default); an app that shows and
    answers the docket, such as a phone's, for a `client` key with `see`, or
    `see` and `answer`; one that only publishes or reads issue lists, for
    `lists:publish` or `lists:read`."""

    label: Annotated[str, _line(200, min_length=1)]
    kind: Literal['session', 'client'] = 'session'
    scopes: Annotated[list[Scope], Field(max_length=2)] = Field(default_factory=list)


class DeviceTokenIn(Strict):
    """The machine asking whether its person has approved it yet."""

    deviceCode: Annotated[str, Field(min_length=1, max_length=100)]


class DeviceDecideIn(Strict):
    """A signed-in person approving, or refusing, a machine's request."""

    userCode: Annotated[str, _line(20, min_length=1)]
    approve: bool


class TeamMemberIn(Strict):
    """A team admin adding a person to the team, or changing whether they
    are an admin too."""

    person: Annotated[str, _line(200, min_length=1)]
    admin: bool = False


class TeamRemoveIn(Strict):
    person: Annotated[str, _line(200, min_length=1)]


class TeamRetentionIn(Strict):
    """How long the team's members' projects keep what is settled, unless a
    project says otherwise; null for the server's default."""

    days: Annotated[int, Field(ge=1, le=3650)] | None


class ShareIn(Strict):
    """Share one of your projects (as its sessions report it: the machine and
    the project's root) with a person, by name, or a team you're in. Seeing
    is always granted; answering only with `canAnswer`, and those answers
    wait for your OK unless `straightThrough`."""

    machine: Annotated[str, _line(200)]
    root: Annotated[str, _line(1024, min_length=1)]
    person: Annotated[str, _line(200, min_length=1)] | None = None
    team: int | None = None
    canAnswer: bool = False
    straightThrough: bool = False
    #: A stakeholder share instead: the person or team sees and answers the
    #: project's stakeholder questions only, never its sessions or other items.
    stakeholder: bool = False
    #: With `stakeholder`, for one person: they may send files in, under a
    #: question that asks for some.
    canUpload: bool = False


# -- stakeholder questions ------------------------------------------------------------
#
# Questions about what to build, for the people who decide it. One belongs to a
# project, not a session; it goes out when its owner sends it (or at once, under
# a project's standing approval); its stakeholders answer on the page; every
# answer comes to the owner, who decides; the decision goes to the project's
# sessions. A stakeholder's words never reach a session on their own.


class ShownFile(Strict):
    """A file as a question names it, in the order of its bundle."""

    label: Annotated[str, _line(200, min_length=1)]
    #: These three together, or none: something to vote on that is only in the
    #: tool's own `page`, and no file.
    type: Annotated[str, Field(pattern=r'^[a-z]+/[a-z0-9.+-]+$', max_length=100)] | None = None
    size: Annotated[int, Field(ge=1, le=2 ** 53)] | None = None
    digest: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')] | None = None


class MadePage(Strict):
    """A page the tool made to show the files in: the bundle's last file. Or,
    with `template`, one its person kept before, which is in no bundle."""

    size: Annotated[int, Field(ge=1, le=2 ** 53)]
    digest: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    template: Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')] | None = None
    #: The template this page is proposed as a new version of. Its owner decides.
    changes: Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')] | None = None


class ShownFiles(Strict):
    """Files, held by Havresac, for a question's stakeholders to look at, and
    what is asked about them: a vote for one of them, or yes or no to each;
    comments; both; or neither."""

    bundle: Annotated[str, Field(pattern=r'^[a-z0-9]{26,64}$')]
    digest: Annotated[str, _line(40, min_length=1)]
    items: Annotated[list[ShownFile], Field(min_length=1, max_length=20)]
    vote: Literal['one', 'each'] | None = None
    comments: bool = False
    #: How the review page lays them out; null: by what they are.
    layout: Literal['gallery', 'compare', 'listen', 'read'] | None = None
    #: Instead of a layout: the tool's own page.
    page: MadePage | None = None

    @model_validator(mode='after')
    def _whole(self) -> ShownFiles:
        for one in self.items:
            has = {one.type is not None, one.size is not None, one.digest is not None}
            if len(has) > 1 or (has == {False} and self.page is None):
                raise ValueError(f'{one.label} needs its type, size and digest')
        if self.page is not None and self.page.template is not None and all(one.digest is None for one in self.items):
            raise ValueError('with a template, at least one of the items is a file')
        return self


class FileVote(Strict):
    """What a stakeholder says of one file, by its place in the list, from 0.
    Where one file is chosen, the chosen one is `yes` and no other has a vote."""

    file: Annotated[int, Field(ge=0, le=19)]
    vote: Literal['yes', 'no'] | None = None
    comment: Annotated[str, _text(2000)] = ''


class StakeholderQuestionIn(Strict):
    """A question a session proposes for its project's stakeholders. `to`
    names the stakeholders it is for; empty means all of them."""

    title: Annotated[str, _line(300, min_length=1)]
    context: Annotated[str, _text(4000)] = ''
    options: Annotated[list[Annotated[str, _line(300, min_length=1)]], Field(max_length=10)] = Field(default_factory=list)
    recommend: Annotated[str, _line(300)] | None = None
    to: Annotated[list[Annotated[str, _line(200, min_length=1)]], Field(max_length=50)] = Field(default_factory=list)
    files: ShownFiles | None = None
    #: It asks them for files, such as screenshots. Those the owner lets may
    #: add some; a session gets one only when the owner passes it on.
    wantsFiles: bool = False


class StakeholderEditIn(Strict):
    """The owner's edits to a draft as they send it; what is left out stays."""

    title: Annotated[str, _line(300, min_length=1)] | None = None
    context: Annotated[str, _text(4000)] | None = None
    options: Annotated[list[Annotated[str, _line(300, min_length=1)]], Field(max_length=10)] | None = None
    recommend: Annotated[str, _line(300)] | None = None
    to: Annotated[list[Annotated[str, _line(200, min_length=1)]], Field(max_length=50)] | None = None


class StakeholderAnswerIn(Strict):
    """A stakeholder's answer: one of the options, some words, votes and
    comments on the question's files, or any of these together."""

    choice: Annotated[str, _line(300)] | None = None
    text: Annotated[str, _text(4000)] = ''
    votes: Annotated[list[FileVote], Field(max_length=20)] = Field(default_factory=list)


class StakeholderPassOnIn(Strict):
    """What the owner passes on to the project's sessions while the question
    stays open: some answers, or files that were sent in, or both, by id, with
    a note of their own if they like."""

    answers: Annotated[list[int], Field(max_length=50)] = Field(default_factory=list)
    files: Annotated[list[int], Field(max_length=50)] = Field(default_factory=list)
    note: Annotated[str, _text(4000)] = ''

    @model_validator(mode='after')
    def _something(self) -> StakeholderPassOnIn:
        if not self.answers and not self.files:
            raise ValueError('at least one answer or file')
        return self


class UploadIn(Strict):
    """A file a stakeholder is about to send in under a question."""

    name: Annotated[str, _line(200, min_length=1)]
    type: Annotated[str, Field(pattern=r'^[a-z]+/[a-z0-9.+-]+$', max_length=100)]
    size: Annotated[int, Field(ge=1, le=2 ** 53)]
    #: As Havresac counts it (sha256-4mib).
    digest: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]


class StakeholderDecideIn(Strict):
    """The owner's decision: a stakeholder's answer as given (`answer`), and
    or the owner's own words (`text`), which then are the decision."""

    answer: int | None = None
    text: Annotated[str, _text(4000)] = ''


class StakeholderSettingsIn(Strict):
    """Whether a project's stakeholder questions wait for its owner to send
    each (`approveEach`, the default) or go out at once; whether, going out at
    once, one with a page its tool made still waits for the owner to look at
    that page (`showNewPages`, off by default); and the Discord
    channel webhook its notices go to (`discordWebhook`; empty to remove).
    What is left out stays."""

    approveEach: bool | None = None
    showNewPages: bool | None = None
    discordWebhook: Annotated[str, Field(max_length=300, pattern=r'^(https://[^\s]+)?$')] | None = None


class SigningKeyIn(Strict):
    """A device's public signing key: a raw, uncompressed P-256 point
    (65 bytes), base64url, as WebCrypto's exportKey('raw') gives it."""

    publicKey: Annotated[str, Field(min_length=86, max_length=88, pattern=r'^[A-Za-z0-9_-]+=*$')]


class KeyNewIn(Strict):
    """A key a person issues from the settings page: for a machine running
    Claude Code (`session`), or for a program that reads, and perhaps answers,
    their docket (`client`, with `see`, or `see` and `answer`), or that only
    publishes or reads issue lists (`client`, with `lists:publish` or
    `lists:read`)."""

    label: Annotated[str, _line(200, min_length=1)]
    kind: Literal['session', 'client']
    scopes: Annotated[list[Scope], Field(max_length=2)] = Field(default_factory=list)
    expiresInDays: Annotated[int, Field(ge=1, le=3650)] | None = None


class PushKeys(Strict):
    p256dh: Annotated[str, Field(min_length=1, max_length=200, pattern=r'^[A-Za-z0-9_-]+=*$')]
    auth: Annotated[str, Field(min_length=1, max_length=100, pattern=r'^[A-Za-z0-9_-]+=*$')]


#: Which items notify a device. Every item still shows in the queue everywhere.
#: An item that blocks (meta.ifUnanswered `blocked`) always notifies; otherwise
#: an item notifies when its meta.priority is at or above this (a missing or
#: unknown priority counts as medium). At `blocked`, only blocking items do.
NotifyAt = Literal['low', 'medium', 'high', 'blocked']

#: What a native app's icon badge counts: unanswered questions and tasks
#: (`all`), one kind only, or nothing. Unanswered: open, with no answer on its
#: way or held, not set aside, in a session still running, in the person's projects or those shared with
#: them to answer and not muted.
Badge = Literal['all', 'questions', 'tasks', 'off']


class PushSubscribeIn(Strict):
    """A device's push subscription, as its browser gives it, and whether
    its notifications may show the question itself (they don't, unless asked)."""

    endpoint: Annotated[str, Field(min_length=1, max_length=2048, pattern=r'^https://[^\s]+$')]
    keys: PushKeys
    showText: bool = False
    #: Which items notify this device (see NotifyAt); left out, it keeps what
    #: it had, and a new device gets medium.
    notifyAt: NotifyAt | None = None


class ApnsDeviceIn(Strict):
    """A native app's device token from Apple, as hex; `environment` is
    `sandbox` for a development build, `production` otherwise."""

    deviceToken: Annotated[str, Field(pattern=r'^[0-9a-fA-F]{64,200}$')]
    environment: Literal['production', 'sandbox'] = 'production'
    showText: bool = False
    #: Which items notify this device (see NotifyAt); left out, it keeps what
    #: it had, and a new device gets medium.
    notifyAt: NotifyAt | None = None
    #: What the app icon's badge counts (see Badge); left out, it keeps what it
    #: had, and a new device counts all.
    badge: Badge | None = None


class ApnsDeviceRemoveIn(Strict):
    deviceToken: Annotated[str, Field(pattern=r'^[0-9a-fA-F]{64,200}$')]


class PushUnsubscribeIn(Strict):
    endpoint: Annotated[str, Field(min_length=1, max_length=2048)]


# -- what the server sends -----------------------------------------------------------
#
# Strings the server sends back are ones it took in under the rules above, or
# its own words, so they are not held to the patterns a second time.


class Health(Strict):
    """`formats` is the fingerprint of the message formats this server
    speaks; the exported types carry the same as FORMATS."""

    ok: bool
    api: int
    version: str
    formats: str
    #: What this server takes that an older one would refuse: `actions` and
    #: `origin` when a session connects, `decided` with its queue. Missing from
    #: a server older than this list. Read it before each connect.
    takes: list[str] = Field(default_factory=list)


class Decision(Strict):
    """A project's decision on a stakeholder question, for its sessions: the
    question, and what its owner decided. `answeredBy` names the stakeholder
    whose answer the owner accepted as given; null when it is the owner's
    own words."""

    id: int
    title: str
    context: str
    options: list[str]
    decision: str
    answeredBy: str | None
    decidedAt: float


class PassedWords(Strict):
    """What one stakeholder said, votes and comments included."""

    person: str
    text: str


class PassedFile(Strict):
    """A file a stakeholder sent in, which the owner passed on. To fetch it, a
    session asks /v1/targets/{id}/passed-files/{file}: it answers 404 once
    the file is no longer kept."""

    id: int
    person: str
    name: str
    type: str
    size: int
    digest: str


class PassedOn(Strict):
    """Stakeholders' words on a question that is still open, which its owner
    passed on to the project's sessions. It decides nothing: it is something
    to read, not an instruction. `note` is the owner's own."""

    id: int
    question: int
    title: str
    words: list[PassedWords]
    note: str
    passedAt: float
    #: Files among it: something other people made, to look at.
    files: list[PassedFile] = Field(default_factory=list)


class PassedFileOpened(Strict):
    """Where a session fetches a passed-on file, and until when: a GET, with
    nothing but the ticket that is in the address."""

    address: str
    expiresAt: float


class StakeholderAnswer(Strict):
    id: int
    person: str
    choice: str | None
    text: str
    votes: list[FileVote]
    #: All of it in words, as a session gets them.
    words: str
    answeredAt: float
    #: When the owner last passed it on, as it is now. For them; null for others.
    passedOnAt: float | None = None


class StakeholderOpened(Strict):
    person: str
    openedAt: float


class Upload(Strict):
    """A file a stakeholder sent in under a question: its sender and the
    question's owner see it, and nobody else. Null `arrivedAt`: not all of it
    has come yet."""

    id: int
    person: str
    name: str
    type: str
    size: int
    digest: str
    bundle: str
    addedAt: float
    arrivedAt: float | None
    #: When the owner last passed it on. For them; null for others.
    passedOnAt: float | None = None


class UploadStarted(Strict):
    """Where a file's bytes go, piece by piece, and what lets them in."""

    upload: Upload
    address: str
    ticket: str
    expiresAt: float


class Sender(Strict):
    person: str
    canUpload: bool


class StakeholderQuestion(Strict):
    """A stakeholder question, as its owner or one of its stakeholders sees
    it. A stakeholder sees the project's name and owner, not its machine or
    root, and only their own answer."""

    id: int
    project: str
    owner: str
    machine: str | None
    root: str | None
    title: str
    context: str
    options: list[str]
    recommend: str | None
    to: list[str]
    state: Literal['draft', 'out', 'decided', 'withdrawn']
    createdAt: float
    sentAt: float | None
    decidedAt: float | None
    decision: str | None
    files: ShownFiles | None
    answers: list[StakeholderAnswer]
    #: Who has opened it, and when first. For its owner; empty for others.
    opened: list[StakeholderOpened]
    #: Whether the person reading it owns the project.
    mine: bool
    #: Whether it asks for files, and those sent in so far: for its owner
    #: everyone's, for others their own.
    wantsFiles: bool = False
    uploads: list[Upload] = Field(default_factory=list)
    #: Whether the person reading it may add files to it now.
    canUpload: bool = False
    #: Of a question that asks for files, for its owner: whom it is for, and
    #: whether each may send some.
    senders: list[Sender] = Field(default_factory=list)


class StakeholderQuestions(Strict):
    questions: list[StakeholderQuestion]


class StakeholderSettings(Strict):
    approveEach: bool
    showNewPages: bool
    #: The project's stakeholders, by name.
    stakeholders: list[str]
    #: Whether a Discord channel is told when a question goes out. The
    #: webhook itself is never sent back.
    discord: bool = False
    #: The stakeholders a notice can't mention, having no Discord id here.
    unmentioned: list[str] = Field(default_factory=list)


class StakeholderChanged(Strict):
    """A stakeholder question changed: read it again."""

    id: int


class Connected(Strict):
    """`person` is the name of whoever the session's key acts for: its owner.
    A response from anyone else names them in its own `person`."""

    api: int
    target: str
    person: str | None = None
    #: When the devices that may answer this session last changed (see
    #: /v1/devices); null when there are none.
    devicesAt: float | None = None
    #: The project's stakeholder decisions so far (the latest 50), oldest first.
    decisions: list[Decision] = Field(default_factory=list)
    #: How many of the project's stakeholder questions wait for their owner to
    #: send them. Always there; when missing, the server is older than this.
    drafts: int = 0


class Target(Strict):
    id: str
    tool: str
    name: str
    cwd: str
    root: str
    repoRoot: str | None
    machine: str
    project: str | None
    connectedAt: float
    lastSeen: float
    endedAt: float | None
    #: For a target shared with this person: whose it is, and whether they may
    #: answer. Its folders then show only the project's name, and `machine`
    #: its owner's name, never the owner's machine or paths.
    owner: str | None = None
    access: Literal['owner', 'see', 'answer'] = 'owner'
    #: For a target shared with this person: whether they muted its project's
    #: notifications. Null for their own.
    muted: bool | None = None
    #: What this person can do here beyond answering and the like: `change` a
    #: decision, `decline` a question. Empty when the session can't apply them.
    actions: list[str] = Field(default_factory=list)
    #: An id of the session's own making, to sign with each answer.
    origin: str | None = None


class Item(Strict):
    """An item as the server keeps it: what the target sent, and its revision.
    `response` is the newest answer to it not yet settled (waiting, with the
    session, or held for review), so a client knows not to offer another."""

    id: str
    kind: str
    title: str
    status: Literal['open', 'assumed']
    content: dict[str, Any]
    meta: dict[str, Any]
    revision: int
    response: Response | None = None


class Decided(Strict):
    """A decision that can still be changed, as the server keeps it until its
    session ends: what the target sent, its revision, whose it was, and as
    `response` the newest response to it not yet settled, as an item has. The
    owner sees them all, anyone else only their own."""

    id: str
    kind: str
    title: str
    content: dict[str, Any]
    decidedAt: float
    revision: int
    #: Who decided it, when that came through this server; null otherwise.
    person: str | None
    response: Response | None = None


class TargetWithItems(Target):
    items: list[Item]
    decided: list[Decided] = Field(default_factory=list)


class Targets(Strict):
    targets: list[TargetWithItems]


class Revision(Strict):
    id: str
    revision: int


class QueueTaken(Strict):
    items: list[Revision]
    decided: list[Revision] = Field(default_factory=list)


class ResponseBody(Strict):
    """What a person said. `isDone` and `isDeferred` are null unless one of them
    was pressed; `group` is null unless the response sends a group."""

    choices: list[str]
    text: str
    isDone: bool | None
    isDeferred: bool | None
    group: str | None


ResponseState = Literal['pending', 'delivered', 'accepted', 'review', 'dismissed', 'superseded']
Conflict = Literal['gone', 'pending', 'changed', 'moved_on', 'rejected', 'shared']


class Response(Strict):
    """One response, as both a target and a client see it. `action` is
    `followup` when a person sent a held response on and nothing is left for
    it to answer: the target passes it on as a message."""

    id: str
    target: str
    item: str
    #: The item's title when it was answered, so a client can still say what
    #: was asked once the item is gone or reworded. Null if it was gone already.
    title: str | None = None
    itemRevision: int
    client: str
    action: Action | Literal['followup']
    body: ResponseBody
    asCorrection: bool
    sentAt: float | None
    receivedAt: float
    state: ResponseState
    conflict: Conflict | None
    reason: str | None
    outcome: str | None
    settledAt: float | None
    #: When the device signed it: the exact text it signed, and the signature,
    #: for the session to check against keys its person approved.
    signed: str | None
    signature: Signature | None
    #: The signing device's public key (raw P-256, base64url), as it was
    #: registered when it signed: for a session to pin on approving it.
    signerKey: str | None
    #: Who answered: the person's name. With sharing, it may be someone other
    #: than the session's owner; a session says so to Claude.
    person: str | None = None
    #: The session holds it, delivered, until its person does something there:
    #: `trust` the device that signed it.
    waiting: Literal['trust'] | None = None


class LeftVote(Strict):
    """A person's vote on a question whose session ended without taking it,
    for the next session of the same project on the same computer. `response`
    is as that session would have got it: a signature covers that session's
    id (`target`), not this one's. `item` is the question as it stands. To
    refuse it, or hold it until a device is trusted, report the response's
    outcome under that session's id; left/seen settles it."""

    session: str
    item: Item
    response: Response


class Responses(Strict):
    responses: list[Response]
    #: For a session: when the devices that may answer it last changed. When it
    #: is newer than the time the session last saw, it asks /v1/devices again.
    devicesAt: float | None = None
    #: Stakeholder decisions on this session's project that it hasn't said it
    #: has (POST .../decisions/seen). One may come more than once: go by its id.
    decisions: list[Decision] = Field(default_factory=list)
    #: Stakeholders' words the owner passed on before deciding, likewise
    #: (POST .../passed-on/seen).
    passedOn: list[PassedOn] = Field(default_factory=list)
    #: Votes left for an earlier session of this project, likewise
    #: (POST .../left/seen). Until a session says it has one, it stays
    #: waiting for the session it was for, too.
    left: list[LeftVote] = Field(default_factory=list)
    #: As in Connected, now. With `?drafts=` the number the session knows, a
    #: read answers at once if it is another; a waiting one ends when it changes.
    drafts: int = 0


class Device(Strict):
    """A device that signs answers which may reach a session: for the session
    to trust before any answer comes. `label` is its key's label."""

    fingerprint: str
    signerKey: str
    person: str
    label: str
    registeredAt: float


class Devices(Strict):
    devices: list[Device]


Item.model_rebuild()
Responses.model_rebuild()


class OutcomeTaken(Strict):
    state: ResponseState


class Ended(Strict):
    ended: bool


class Settings(Strict):
    movedOn: MovedOn


class SignInMethods(Strict):
    """How this server lets a browser sign in. `oidc` names the provider
    when there is one: the page offers "Sign in with <oidc>"."""

    password: bool
    access: bool
    oidc: str | None


class SignedIn(Strict):
    """Signed in: the key is in an HttpOnly cookie, never in the reply."""

    person: str
    expiresAt: float


class Me(Strict):
    """Who a key acts for, and what it may do."""

    person: str
    label: str
    kind: Literal['session', 'client']
    scopes: list[str]
    expiresAt: float | None


class KeyInfo(Strict):
    """One of a person's keys, as the settings page lists it. The key itself
    is never listed: only the server's hash of it is kept."""

    id: int
    label: str
    kind: Literal['session', 'client']
    scopes: list[str]
    createdAt: float
    lastUsedAt: float | None
    expiresAt: float | None
    revokedAt: float | None
    isThisKey: bool


class Keys(Strict):
    keys: list[KeyInfo]


class KeyIssued(Strict):
    """A new key, shown this once: `key` is the secret to put where it is
    used, `issued` what the list will show for it."""

    key: str
    issued: KeyInfo


class TeamMember(Strict):
    name: str
    admin: bool


class Team(Strict):
    """A team a person belongs to. Its members are listed by name only:
    never their sessions, which stay their own."""

    id: int
    name: str
    retentionDays: int | None
    admin: bool
    members: list[TeamMember]


class Teams(Strict):
    teams: list[Team]


class Share(Strict):
    id: int
    owner: str
    project: str
    root: str | None
    machine: str | None
    person: str | None
    team: str | None
    canAnswer: bool
    straightThrough: bool
    createdAt: float
    #: A stakeholder share: its stakeholder questions only, never its sessions.
    stakeholder: bool = False
    #: Whether this person may send files in under a question that asks for some.
    canUpload: bool = False


class Shares(Strict):
    """Shares you gave (with your project's root and machine) and shares
    that reach you (with only the project's name)."""

    given: list[Share]
    received: list[Share]


class SigningKey(Strict):
    """This device's signing key, by its fingerprint; null before it has one."""

    fingerprint: str | None


class KeyRevoked(Strict):
    revoked: bool


class PushKey(Strict):
    """The server's public key, which a browser subscribes with."""

    publicKey: str


class PushSubscribed(Strict):
    subscribed: bool
    showText: bool
    #: Which items notify the device, as now stored; null once unsubscribed.
    notifyAt: NotifyAt | None = None
    #: What a native app's badge counts, as now stored; null for a browser.
    badge: Badge | None = None


class DeviceStarted(Strict):
    """What a machine shows its person: go to `verificationUri` and type
    `userCode`. It keeps `deviceCode` to itself and polls with it every
    `interval` seconds, for at most `expiresIn` seconds."""

    deviceCode: str
    userCode: str
    verificationUri: str
    expiresIn: int
    interval: int


class DeviceToken(Strict):
    """`approved` comes once, with the machine's new session key; asked again
    after that, the answer is `expired`."""

    status: Literal['pending', 'approved', 'denied', 'expired']
    key: str | None


class DeviceRequest(Strict):
    """A request waiting for its person, as the approval page shows it:
    which device asks, and what its key would let it do."""

    userCode: str
    label: str
    kind: Literal['session', 'client']
    scopes: list[str]
    expiresAt: float


# -- issue lists -------------------------------------------------------------------------

PROJECT_ID_PATTERN = r'^[A-Za-z0-9._:-]+$'


def _real_time(value: str) -> str:
    datetime.datetime.fromisoformat(value)  # ValueError for the 30th of February.
    return value


#: A moment in UTC, such as 2027-01-02T03:04:05Z. JSON Schema can't say that
#: the date is a real one; the server checks it.
Moment = Annotated[str, Field(pattern=r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z$'),
                   AfterValidator(_real_time)]


class ListedIssue(Strict):
    """One issue. `state` is any short lowercase word: show one you don't know
    as it is."""

    id: Annotated[str, _name(100)]
    title: Annotated[str, _line(300)]
    state: Annotated[str, Field(pattern=r'^[a-z][a-z0-9_-]*$', max_length=40)]


class IssueListIn(Strict):
    """One project's whole list, replacing the last. `asOf` is when the
    publisher last knew it to be true, not when it was sent. `partial` says
    issues were left out for room."""

    format: Literal[1]
    name: Annotated[str, _line(200, min_length=1)]
    asOf: Moment
    partial: bool = False
    #: Each id once, as in a queue.
    issues: Annotated[list[ListedIssue], Field(max_length=5000), AfterValidator(_each_once)]


class IssueListTaken(Strict):
    """`changed` is false when only `asOf` moved: then no event is sent."""

    project: str
    changed: bool


class IssueListDeleted(Strict):
    deleted: bool


class IssueList(Strict):
    """An issue list as it is read. A later version may add fields: ignore
    ones you don't know. An id that isn't here is not in the list, which
    doesn't mean there is no such issue."""

    project: str
    format: int
    name: str
    asOf: str
    partial: bool
    issues: list[ListedIssue]


class IssueListSummary(Strict):
    project: str
    name: str
    asOf: str


class IssueLists(Strict):
    lists: list[IssueListSummary]


class DeviceDecided(Strict):
    approved: bool


class Problem(BaseModel):
    """Any refusal. `detail` is words for a person, or, when a message failed
    its checks, the list of what failed."""

    detail: str | list[Any]


# -- events, on the client's stream ----------------------------------------------------


class Hello(Strict):
    api: int


class QueueChanged(Strict):
    target: str
    items: list[Item]
    #: The decisions this person may change, whole, as the items are.
    decided: list[Decided] = Field(default_factory=list)


class IssueListChanged(Strict):
    """A project's issue list is new, changed or gone: read it again. Sent only
    to a key that reads issue lists, whose stream carries nothing else."""

    project: str


#: Each event's name on the stream, and what its data holds.
EVENTS: dict[str, type[BaseModel]] = {
    'hello': Hello,
    'target': Target,
    'queue': QueueChanged,
    'response': Response,
    'stakeholder': StakeholderChanged,
    'issue-list': IssueListChanged,
}
