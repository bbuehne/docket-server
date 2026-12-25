// One question or task, opened: what it says, and every way to answer it.

import { call, session } from '../shared/api.js';
import { agoNode, asText, el, fill } from '../shared/dom.js';
import { drawFiles, filesOf } from './files.js';
import { fromReply } from './live.js';
import { signed, signedResend } from './signed.js';
import { CLIENT, keyOf, render, state, unsettled } from './state.js';
import { drawSwitch, isReviewing, lookOf, placeFor, reviewLink, standIn } from './review.js';
import { hasOwnPage, openVoting, ownPageWords, sentVotes, voteOf, votingForm } from './votes.js';
import { linked, written } from './words.js';

export const optionLabel = option => asText(option && typeof option === 'object' ? (option.label ?? option.text ?? '') : option);

export function said(response) {
  const body = response.body || {};
  const words = asText(body.text).trim();
  // A follow-up keeps what the first response carried: say it the same way.
  let action = response.action;
  if (action === 'followup') {
    action = typeof body.isDone === 'boolean' ? 'finish' : typeof body.isDeferred === 'boolean' ? 'defer'
      : body.group ? 'send' : 'answer';
  }
  switch (action) {
    case 'finish':
      return (body.isDone ? 'Done' : "Can't do it") + (words ? `: ${words}` : '');
    case 'defer':
      return body.isDeferred ? 'Set aside' : 'Brought back';
    case 'discuss':
      return "Let's discuss";
    case 'send':
      return 'Send what I have';
    case 'keep':
      return 'Cleared: keep what Claude went with';
    default: {
      const picked = (body.choices || []).map(asText).join(', ');
      return [picked, words].filter(Boolean).join(' — ');
    }
  }
}

export async function respond(target, item, action, extra) {
  const key = keyOf(target.id, item.id);
  if (state.busy.has(key)) return false;
  const draft = state.drafts.get(key);
  const sent = draft ? draft.text : '';
  state.busy.add(key);
  state.errors.delete(key);
  render();
  try {
    const body = await signed(target.id, item.id, {
      action,
      itemRevision: item.revision,
      client: CLIENT,
      sentAt: Date.now() / 1000,
      ...extra,
    }, item);
    const response = await call('POST', `/v1/targets/${encodeURIComponent(target.id)}/items/${encodeURIComponent(item.id)}/responses`, body);
    fromReply(response);
    if (action === 'answer' || action === 'finish') {
      // What was written while it was on its way was not sent: it stays.
      if (draft && draft.text !== sent) draft.picks = [];
      else state.drafts.delete(key);
    }
    return true;
  } catch (error) {
    state.errors.set(key, error.message);
    return false;
  } finally {
    state.busy.delete(key);
    render();
  }
}

// An item Claude moved on from: say what it went with, and send the person's
// answer as a correction only once they confirm, as the pane does.
function confirmCorrection(item) {
  if (item.status !== 'assumed') return { ok: true, extra: {} };
  const went = asText((item.meta || {}).assumption);
  const ok = window.confirm(
    `Claude already moved on from this${went ? `, going with: ${went}` : ''}. ` +
    'It may have built on that. Send yours as a correction?');
  return { ok, extra: { asCorrection: true } };
}

// The server takes a choice of one line, at most this long.
const CHOICE_MAX = 300;

function canSend(target, item, choices) {
  if (!choices.some(one => [...one].length > CHOICE_MAX || /[\u0000-\u001f\u007f]/.test(one))) return true;
  state.errors.set(keyOf(target.id, item.id),
    `That option can't be sent as a choice: it has more than one line, or more than ${CHOICE_MAX} characters. Write which one you mean instead.`);
  render();
  return false;
}

function answer(target, item, choices, text) {
  if (!canSend(target, item, choices)) return;
  const { ok, extra } = confirmCorrection(item);
  if (!ok) return;
  respond(target, item, 'answer', { choices, text, ...extra });
}

// Votes and comments go together, once: what was written stays until they have gone.
async function sendVotes(target, item, votes) {
  if (!canSend(target, item, votes.choices)) return;
  const { ok, extra } = confirmCorrection(item);
  if (ok && await respond(target, item, 'answer', { ...votes, ...extra })) {
    sentVotes(keyOf(target.id, item.id));
    render();
  }
}

export async function resolve(response, decision) {
  const key = `review/${response.id}`;
  if (state.busy.has(key)) return;
  state.busy.add(key);
  state.errors.delete(key);
  render();
  try {
    const settled = await call('POST', `/v1/responses/${encodeURIComponent(response.id)}/resolve`,
      decision === 'send' ? await signedResend(response) : { decision });
    fromReply(settled);
  } catch (error) {
    state.errors.set(key, error.message);
  } finally {
    state.busy.delete(key);
    render();
  }
}

const STATE_WORDS = {
  pending: ['Sent. Waiting for the session to take it.', ''],
  delivered: ['With the session.', ''],
  accepted: ['Applied.', 'good'],
  review: ['Held for your review.', 'warn'],
};

function responseNote(response) {
  if (!response) return null;
  const words = response.waiting === 'trust'
    ? [`Waiting for you to trust this device in Claude Code${response.signature
      ? ` (fingerprint ${asText(response.signature.key)})` : ''}.`, 'warn']
    : STATE_WORDS[response.state];
  if (!words) return null;
  const from = !response.person || response.person === session.me
    ? (response.client === CLIENT ? 'You' : asText(response.client))
    : `${asText(response.person)} (${asText(response.client)})`;
  const reason = response.state === 'review' && response.reason ? ` ${asText(response.reason)}` : '';
  return el('p', { class: `note ${words[1]}` }, `${from}: ${said(response)}. ${words[0]}${reason}`);
}

// What the person is writing or picking under an item. Picks are of the
// question as it was asked: asked anew, they are let go. Words stay, unless the
// item went and another came back under its id.
function draftOf(key, item) {
  const asked = JSON.stringify([item.kind, item.title, item.content]);
  let draft = state.drafts.get(key);
  if (!draft || (draft.isGone && draft.asked !== asked)) draft = { text: '', picks: [], asked };
  if (draft.asked !== asked) draft.picks = [];
  draft.asked = asked;
  draft.isGone = false;
  state.drafts.set(key, draft);
  return draft;
}

export function drawItem(target, item) {
  const key = keyOf(target.id, item.id);
  const content = item.content || {};
  const meta = item.meta || {};
  const busy = state.busy.has(key);
  const draft = draftOf(key, item);
  // Every control is named, so a card drawn again leaves the person on it; and
  // the card itself can be moved to, as when it is opened.
  const named = name => `${key}/${name}`;
  const assumed = item.status === 'assumed';
  const deferred = meta.isDeferred === true;

  const chips = [];
  if (meta.priority) chips.push(el('span', { class: `chip ${asText(meta.priority)}`, text: asText(meta.priority) }));
  if (meta.ifUnanswered === 'blocked') chips.push(el('span', { class: 'chip blocked', text: meta.blocks ? `blocks ${asText(meta.blocks)}` : 'blocked' }));
  else if (meta.ifUnanswered === 'wait') chips.push(el('span', { class: 'chip wait', text: meta.blocks ? `waits: ${asText(meta.blocks)}` : 'waits' }));
  if (item.kind === 'task') chips.push(el('span', { class: 'chip', text: 'for you to do' }));
  if (deferred) chips.push(el('span', { class: 'chip', text: 'set aside' }));
  if (meta.askedBy) chips.push(el('span', { class: 'chip', text: `asked by ${asText(meta.askedBy)}` }));
  if (meta.askedAt) chips.push(agoNode(meta.askedAt, { class: 'chip' }));

  const parts = [
    // Folds the card back to its one-line row. Only the view changes: it
    // sends nothing and the item stays exactly as it is.
    state.view.openAll || isReviewing(key) ? null : el('button', {
      type: 'button', class: 'quiet collapse-item', 'aria-expanded': 'true',
      'aria-label': 'Collapse to one line (nothing is sent)', title: 'Show as one line again. Nothing is sent.',
      text: '▴ Collapse',
      'data-focus': named('collapse'),
      onclick: () => {
        state.opened.delete(key);
        render();
        const row = document.querySelector(`[data-focus="${CSS.escape(named('row'))}"]`);
        if (row) row.focus({ preventScroll: true });
      },
    }),
    el('p', { class: 'title' }, [el('span', { class: 'item-id', text: asText(item.id) }), asText(item.title)]),
    chips.length ? el('div', { class: 'chips' }, chips) : null,
  ];
  if (content.context) parts.push(...written(content.context));
  // Votes: beside the files, here or on their own page, or a way to that page.
  const isAlone = isReviewing(key);
  const isElsewhere = hasOwnPage(item) && !isAlone;
  const isOpen = target.access !== 'see' && !unsettled(state.latest.get(key));
  const form = voteOf(item) && !isElsewhere ? votingForm(target, item) : null;
  if (form) form.show(isOpen, busy, votes => sendVotes(target, item, votes));
  if (isElsewhere) {
    parts.push(el('p', { class: 'text', text: ownPageWords(item, isOpen).why }));
  } else if (isAlone && filesOf(item).length) {
    // Switched without drawing the card again: what plays goes on.
    const place = placeFor(key);
    const look = () => {
      const { layout, only } = lookOf(key, item);
      fill(place, drawSwitch(key, item, () => {
        look();
        const button = place.querySelector('.look [aria-pressed="true"]:last-child, .look [aria-pressed="true"]');
        if (button) button.focus({ preventScroll: true });
      }), drawFiles(target, item, form && form.beside, only, layout === 'read'));
      place.dataset.layout = only === null ? layout : 'single';
    };
    look();
    parts.push(standIn(place));
  } else parts.push(drawFiles(target, item, form && form.beside));
  if ((voteOf(item) || isElsewhere) && !isAlone) {
    parts.push(el('div', { class: 'row' }, reviewLink(key, isElsewhere ? ownPageWords(item, isOpen).open : 'Open on its own page',
      isElsewhere && isOpen, () => { openVoting(key); render(); })));
  }
  if (assumed) {
    parts.push(el('p', { class: 'note warn', text: `Claude moved on${meta.assumption ? `, going with: ${asText(meta.assumption)}` : '.'}` }));
  }
  if (meta.recommend) {
    parts.push(el('p', { class: 'muted' }, linked(`Claude would pick: ${asText(meta.recommend)}${meta.because ? ` — ${asText(meta.because)}` : ''}`)));
  }
  if (meta.heldAnswer) {
    parts.push(el('p', { class: 'note', text: `Held in its group: ${asText(meta.heldAnswer)}` }));
  }

  if (item.kind === 'task') {
    const steps = Array.isArray(content.steps) ? content.steps : [];
    if (steps.length) parts.push(el('ol', { class: 'steps' }, steps.map(step => el('li', {}, linked(step)))));
    if (content.check) parts.push(el('p', { class: 'muted' }, linked(`Claude will check: ${asText(content.check)}`)));
  }

  // While an answer to this item is on its way, or held for review, the page
  // offers no second one: it would only be held behind the first.
  const waiting = state.latest.get(key);
  if (unsettled(waiting)) {
    const after = responseNote(waiting);
    if (after) parts.push(after);
    if (waiting.state === 'review') {
      parts.push(el('p', { class: 'muted', text: 'Send it or dismiss it under "Needs your review" before answering again.' }));
    }
    if (waiting.waiting === 'trust') {
      // The session has it and holds it: trusting the device there applies
      // it, or it can be taken back here.
      const busy = state.busy.has(`review/${waiting.id}`);
      parts.push(el('div', { class: 'row' }, [
        el('button', { type: 'button', class: 'quiet', disabled: busy, text: 'Withdraw this answer', 'data-focus': named('withdraw'),
          onclick: () => resolve(waiting, 'dismiss') }),
      ]));
      const error = state.errors.get(`review/${waiting.id}`);
      if (error) parts.push(el('p', { class: 'note bad', role: 'alert', text: error }));
    }
    return el('article', { class: `item${assumed ? ' assumed' : ''}${deferred ? ' deferred' : ''}`, 'data-key': key, tabindex: '-1' }, parts);
  }
  if (target.access === 'see') {
    parts.push(el('p', { class: 'muted', text: `Shared with you by ${asText(target.owner)} to see, not to answer.` }));
    return el('article', { class: `item${assumed ? ' assumed' : ''}${deferred ? ' deferred' : ''}`, 'data-key': key, tabindex: '-1' }, parts);
  }
  if (target.endedAt) {
    parts.push(el('p', { class: 'muted', text: 'This session has ended. An answer waits for it until it resumes.' }));
  }

  // The controls.
  const text = el('textarea', {
    placeholder: item.kind === 'task' ? 'A note, if you cannot do it (optional)' : 'Or write an answer',
    'aria-label': item.kind === 'task' ? 'Note' : 'Your answer',
    oninput: event => { draft.text = event.target.value; },
  });
  text.value = draft.text;
  text.dataset.focus = `${key}/text`;

  if (form) parts.push(form.end);
  else if (isElsewhere) {
    // Answered on its own page.
  } else if (item.kind === 'question') {
    const options = (Array.isArray(content.options) ? content.options : []).map(optionLabel).filter(Boolean);
    const isMulti = content.isMulti === true;
    const recommended = asText(meta.recommend);
    if (options.length) {
      parts.push(el('div', { class: 'options' }, options.map(label => {
        const picked = draft.picks.includes(label);
        return el('button', {
          type: 'button',
          class: `option${picked ? ' picked' : ''}${label === recommended ? ' recommended' : ''}`,
          'aria-pressed': isMulti ? String(picked) : undefined,
          disabled: busy,
          'data-focus': named(`option/${label}`),
          text: label,
          onclick: () => {
            if (!isMulti) {
              answer(target, item, [label], draft.text.trim());
              return;
            }
            draft.picks = picked ? draft.picks.filter(one => one !== label) : draft.picks.concat([label]);
            render();
          },
        });
      })));
    }
    // A pick that is one of the options is pressed there; one in Claude's own
    // words is sent from here, with anything written under it.
    if (recommended && !options.includes(recommended)) {
      parts.push(el('div', { class: 'row' }, el('button', {
        type: 'button', class: 'quiet', disabled: busy, 'data-focus': named('use'), text: 'Use what Claude would pick',
        onclick: () => answer(target, item, [], [recommended, draft.text.trim()].filter(Boolean).join('\n\n')),
      })));
    }
    parts.push(text);
    parts.push(el('div', { class: 'row' }, [
      el('button', {
        type: 'button',
        disabled: busy,
        'data-focus': named('send'),
        text: isMulti && options.length ? 'Send' : 'Send answer',
        onclick: () => {
          const words = draft.text.trim();
          const picks = isMulti ? draft.picks.slice() : [];
          if (!picks.length && !words) {
            state.errors.set(key, isMulti ? 'Pick at least one option, or write an answer.' : 'Write an answer, or press an option.');
            render();
            return;
          }
          answer(target, item, picks, words);
        },
      }),
    ]));
  } else if (item.kind === 'task') {
    parts.push(text);
    parts.push(el('div', { class: 'row' }, [
      el('button', { type: 'button', disabled: busy, 'data-focus': named('done'), text: 'Done', onclick: () => respond(target, item, 'finish', { isDone: true, text: draft.text.trim() }) }),
      el('button', { type: 'button', class: 'quiet', disabled: busy, 'data-focus': named('cannot'), text: "Can't do it", onclick: () => respond(target, item, 'finish', { isDone: false, text: draft.text.trim() }) }),
    ]));
  } else {
    parts.push(el('p', { class: 'muted', text: `This page doesn't know "${asText(item.kind)}" items. Its content:` }));
    parts.push(el('pre', { class: 'text', text: JSON.stringify(content, null, 2) }));
  }

  const secondary = [
    assumed ? el('button', {
      type: 'button',
      disabled: busy,
      'data-focus': named('keep'),
      text: 'Clear: keep what Claude went with',
      onclick: () => respond(target, item, 'keep', {}),
    }) : null,
    el('button', {
      type: 'button',
      class: 'quiet',
      disabled: busy,
      'data-focus': named('discuss'),
      text: "Let's discuss",
      onclick: () => respond(target, item, 'discuss', assumed ? { asCorrection: true } : {}),
    }),
  ];
  if (!assumed && (item.kind === 'question' || item.kind === 'task')) {
    secondary.push(el('button', {
      type: 'button',
      class: 'quiet',
      disabled: busy,
      'data-focus': named('defer'),
      text: deferred ? 'Bring back' : 'Defer',
      onclick: () => respond(target, item, 'defer', { isDeferred: !deferred }),
    }));
  }
  parts.push(el('div', { class: 'row' }, secondary));

  const after = responseNote(state.latest.get(key));
  if (after) parts.push(after);
  if (busy) parts.push(el('p', { class: 'muted', text: 'Sending…' }));
  const refusal = state.errors.get(key);
  if (refusal) parts.push(el('p', { class: 'note bad', role: 'alert', text: refusal }));

  return el('article', { class: `item${assumed ? ' assumed' : ''}${deferred ? ' deferred' : ''}`, 'data-key': key, tabindex: '-1' }, parts);
}
