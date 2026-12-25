// What Docket knows, in one place, and the way anything asks for it to be
// drawn again. Everything here came from the server or is being typed now.

export const CLIENT = 'docket page';

export const state = {
  targets: new Map(),   // target id -> target, with its items
  review: [],           // responses held for the person's review
  stakeholder: [],      // stakeholder questions: the person's own projects', and those sent to them
  stakeholderDrafts: new Map(), // question id -> what is being written or picked under it
  stakeholderCards: new Map(),  // question id -> { signature, node }, kept across renders
  stakeholderBusy: new Set(),   // question id with a request on its way
  stakeholderErrors: new Map(), // question id -> a refusal to show under it
  whom: null,           // { given, teams }: stakeholder shares and teams, once read for a draft
  decidedOpen: false,   // whether the list of decided questions is open
  latest: new Map(),    // "target/item" -> the newest response to it
  drafts: new Map(),    // "target/item" -> { text, picks, asked, isGone } the person is composing
  busy: new Set(),      // "target/item" with a request on its way
  errors: new Map(),    // "target/item" -> a refusal to show under the item
  cards: new Map(),     // "target/item" -> { signature, node }: cards kept across renders
  stream: null,         // the AbortController of the open event stream
  live: false,          // whether the stream is connected now
  headFor: null,        // which project's banner is drawn, so a share being typed survives renders
  view: {               // what the person chose to see; project comes from the address
    project: null, kind: 'all', search: '', hideMoved: true, hideDeferred: false, openAll: false,
    vote: null,         // "target/item", or "s/<id>" for a stakeholder question, whose files have a page of their own
    order: 'newest',    // or 'urgent', or 'project': under each project, in its sessions' own order
  },
  opened: new Set(),    // "target/item" opened from its compact row
  linked: null,         // what a notification or link asked to see, until it is shown
};

// Everything of the person's, let go: they signed out. What they chose to see
// is this browser's, and stays.
export function forget() {
  if (state.stream) state.stream.abort();
  state.stream = null;
  state.live = false;
  for (const kept of [state.targets, state.latest, state.drafts, state.busy, state.errors, state.cards, state.opened,
    state.stakeholderDrafts, state.stakeholderCards, state.stakeholderBusy, state.stakeholderErrors]) {
    kept.clear();
  }
  state.review = [];
  state.stakeholder = [];
  state.whom = null;
  state.decidedOpen = false;
  state.headFor = null;
  state.view.search = '';
}

export const keyOf = (target, item) => `${target}/${item}`;

const UNSETTLED = new Set(['pending', 'delivered', 'review']);
export const unsettled = response => Boolean(response && UNSETTLED.has(response.state));

// main.js draws; everything else only asks it to.
let draw = () => {};
export function drawWith(what) {
  draw = what;
}
export function render() {
  draw();
}
