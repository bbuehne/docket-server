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
  changeableOpen: false, // whether the list of answers that can still be changed is open
  latest: new Map(),    // "target/item" -> the newest response to it
  drafts: new Map(),    // "target/item" -> { text, picks, asked, isGone } the person is composing
  busy: new Set(),      // "target/item" with a request on its way
  errors: new Map(),    // "target/item" -> a refusal to show under the item
  cards: new Map(),     // "target/item" -> { signature, node }: cards kept across renders
  stream: null,         // the AbortController of the open event stream
  live: false,          // whether the stream is connected now
  headFor: null,        // which project's page is drawn, so a share being typed survives renders
  held: null,           // the answer just given, until it goes: it can still be undone (given.js)
  going: new Map(),     // "target/item" -> the answer being posted: no longer waiting, whatever the server has yet to say
  notSent: null,        // "target/item" whose answer could not be sent, while something else is open
  sequence: [],         // what waits for the person, by key, in the order it is listed
  answered: 0,          // how many they have answered on this visit
  cameUpAt: -1000,      // when the last question came up by itself
  isWide: true,         // the desk, rather than one question at a time
  usesKeys: true,       // whether the number keys answer
  view: {               // what the person chose to see; project comes from the address
    project: null, kind: 'all', search: '', hideMoved: true, hideDeferred: false,
    open: null,         // the key of what is open to be read and answered
    panel: null,        // 'settings' or 'project', in its place
    isAll: false,       // on a phone: the whole list, rather than one
    vote: null,         // "target/item", or "s/<id>" for a stakeholder question, whose files have a page of their own
    order: 'urgent',    // or 'newest', or 'project'
  },
  linked: null,         // what a notification or link asked to see, until it is shown
};

// Everything of the person's, let go: they signed out. What they chose to see
// is this browser's, and stays.
export function forget() {
  if (state.stream) state.stream.abort();
  state.stream = null;
  state.live = false;
  for (const kept of [state.targets, state.latest, state.drafts, state.busy, state.going, state.errors, state.cards,
    state.stakeholderDrafts, state.stakeholderCards, state.stakeholderBusy, state.stakeholderErrors]) {
    kept.clear();
  }
  state.review = [];
  state.stakeholder = [];
  state.whom = null;
  state.decidedOpen = false;
  state.changeableOpen = false;
  state.headFor = null;
  state.held = null;
  state.notSent = null;
  state.sequence = [];
  state.answered = 0;
  Object.assign(state.view, { search: '', open: null, panel: null, isAll: false });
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
