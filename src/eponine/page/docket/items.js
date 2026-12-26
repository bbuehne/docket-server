// One question or task, open: what it says, what its waiting costs, and every
// way to answer it.

import { call, session } from '../shared/api.js';
import { agoNode, asText, el } from '../shared/dom.js';
import { drawFiles, filesOf } from './files.js';
import { draftOf, give, isStray, respond, said, undo } from './given.js';
import { fromReply } from './live.js';
import { fromLine, projectOf } from './projects.js';
import { signedResend } from './signed.js';
import { CLIENT, keyOf, render, state, unsettled } from './state.js';
import { drawReviewed, isReviewing, reviewLink } from './review.js';
import { hasOwnPage, openVoting, ownPageWords, sentVotes, voteOf, votingForm } from './votes.js';
import { linked, optionLabel, written } from './words.js';

// An item Claude moved on from: say what it went with, and send the person's
// answer as a correction only once they confirm, as the pane does.
function confirmCorrection(item) {
  if (item.status !== 'assumed') return { ok: true, extra: {} };
  const went = asText((item.meta || {}).assumption);
  const ok = window.confirm(
    `Claude already chose${went ? `: ${went}` : ''}. ` +
    'It may have built on that. Send yours as a correction?');
  return { ok, extra: { asCorrection: true } };
}

// The server takes a choice of one line, at most this long.
const CHOICE_MAX = 300;

export function canSend(target, item, choices) {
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
  give(target, item, 'answer', { choices, text, ...extra });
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

export function responseNote(response) {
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

// The session has it and holds it: trusting the device there applies it, or
// it can be taken back here.
export function withdrawal(waiting, focus) {
  if (waiting.waiting !== 'trust') return [];
  const error = state.errors.get(`review/${waiting.id}`);
  return [
    el('div', { class: 'row' }, [
      el('button', { type: 'button', class: 'quiet', disabled: state.busy.has(`review/${waiting.id}`), text: 'Withdraw this answer', 'data-focus': focus,
        onclick: () => resolve(waiting, 'dismiss') }),
    ]),
    error ? el('p', { class: 'note bad', role: 'alert', text: error }) : null,
  ];
}

// What its waiting costs, in a sentence.
function holdsLine(item) {
  const { ifUnanswered, blocks, assumption } = item.meta || {};
  const [kind, words] = item.status === 'assumed'
    ? ['', `Claude already chose${assumption ? `: ${asText(assumption)}` : ''}. You can still change it.`]
    : ifUnanswered === 'blocked' ? ['stopped', `Claude has stopped.${blocks ? ` This holds up ${asText(blocks)}.` : ''}`]
      : ifUnanswered === 'wait' ? ['soon', blocks ? `Claude goes on with other work, but this holds up ${asText(blocks)}.` : 'Claude goes on with other work, and waits for you on this.']
        : ifUnanswered === 'assume' ? ['', 'This holds nothing up. Claude may choose for itself in the meantime.'] : ['', ''];
  return words ? el('p', { class: `holds ${kind}`, text: words }) : null;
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
  const waiting = state.latest.get(key);
  const isHeld = Boolean(state.held && state.held.key === key);
  const article = parts => el('article', { class: 'item', 'data-key': key, tabindex: '-1' }, parts);

  const parts = [
    fromLine(projectOf(target), target, item.id, [
      meta.askedAt ? el('span', {}, ['asked ', agoNode(meta.askedAt)]) : null,
      meta.askedBy ? el('span', { text: `by ${asText(meta.askedBy)}` }) : null,
      meta.priority === 'high' ? el('span', { text: 'high priority' }) : null,
      deferred ? el('span', { text: 'set aside' }) : null,
    ]),
    el('h2', { class: 'title', text: asText(item.title) }),
  ];
  if (content.context) parts.push(...written(content.context));
  if (!unsettled(waiting) && !isHeld) parts.push(holdsLine(item));
  // Votes: beside the files, here or on their own page, or a way to that page.
  const isAlone = isReviewing(key);
  const isElsewhere = hasOwnPage(item) && !isAlone;
  const isOpen = target.access !== 'see' && !unsettled(waiting) && !isHeld;
  const form = voteOf(item) && !isElsewhere ? votingForm(target, item) : null;
  if (form) form.show(isOpen, busy, votes => sendVotes(target, item, votes));
  if (isElsewhere) {
    parts.push(el('p', { class: 'text', text: ownPageWords(item, isOpen).why }));
  } else if (isAlone && filesOf(item).length) {
    parts.push(drawReviewed({ id: target.id, isMine: !target.access || target.access === 'owner' }, item, form && form.beside));
  } else parts.push(drawFiles(target, item, form && form.beside));
  if ((voteOf(item) || isElsewhere) && !isAlone) {
    parts.push(el('div', { class: 'row' }, reviewLink(key, isElsewhere ? ownPageWords(item, isOpen).open : 'Open on its own page',
      isElsewhere && isOpen, () => { openVoting(key); render(); })));
  }
  if (meta.heldAnswer) {
    parts.push(el('p', { class: 'note', text: `Held in its group: ${asText(meta.heldAnswer)}` }));
  }

  if (item.kind === 'task') {
    const steps = Array.isArray(content.steps) ? content.steps : [];
    // Ticked off for the person's own sake: only "It is done" is sent.
    if (steps.length) parts.push(el('ol', { class: 'steps' }, steps.map((step, number) => {
      const words = el('span', { class: 'step', id: `step-${number}` }, linked(step));
      return el('li', {}, [el('input', { type: 'checkbox', checked: draft.ticks.includes(number), 'aria-labelledby': `step-${number}`, 'data-focus': named(`step/${number}`),
        onchange: event => { draft.ticks = [...draft.ticks.filter(one => one !== number), ...(event.target.checked ? [number] : [])]; } }), words]);
    })));
    if (content.check) parts.push(el('p', { class: 'muted' }, linked(`Claude will check: ${asText(content.check)}`)));
  }

  // While an answer to this item is on its way, or held for review, the page
  // offers no second one: it would only be held behind the first.
  if (isHeld) {
    parts.push(el('p', { class: 'note good', role: 'status', text: `You: ${said(state.held)}. It goes to Claude in a few seconds.` }),
      el('div', { class: 'row' }, el('button', { type: 'button', class: 'quiet', text: 'Undo', 'data-focus': named('undo'), onclick: () => undo() })));
    return article(parts);
  }
  if (unsettled(waiting)) {
    const after = responseNote(waiting);
    if (after) parts.push(after);
    if (waiting.state === 'review') {
      parts.push(el('p', { class: 'muted', text: 'Send it or dismiss it under "Needs your review" before answering again.' }));
    }
    parts.push(...withdrawal(waiting, named('withdraw')));
    return article(parts);
  }
  if (target.access === 'see') {
    parts.push(el('p', { class: 'muted', text: `Shared with you by ${asText(target.owner)} to see, not to answer.` }));
    return article(parts);
  }
  if (target.endedAt) {
    parts.push(el('p', { class: 'muted', text: voteOf(item)
      ? 'This session has ended. A vote waits for it, or can go to the project\'s next session on the same computer.'
      : 'This session has ended. An answer waits for it until it resumes.' }));
  }

  // The controls.
  const text = el('textarea', {
    rows: 2,
    placeholder: item.kind === 'task' ? 'Something in the way?' : 'Or write your own',
    'aria-label': item.kind === 'task' ? 'Note' : 'Your answer',
    'data-focus': named('text'),
    oninput: event => { draft.text = event.target.value; },
  });
  text.value = draft.text;

  if (form) parts.push(form.end);
  else if (isElsewhere) {
    // Answered on its own page.
  } else if (item.kind === 'question') {
    const options = (Array.isArray(content.options) ? content.options : []).map(optionLabel).filter(Boolean);
    const isMulti = content.isMulti === true;
    const recommended = asText(meta.recommend);
    const assumption = asText(meta.assumption);
    // A pick that is one of the options is marked there. One in Claude's own
    // words is offered beside them, and goes as words, not as a choice.
    const all = recommended && !options.includes(recommended) ? [...options, recommended] : options;
    if (all.length) {
      parts.push(el('div', { class: 'options' }, all.map((label, number) => {
        const isOffered = number < options.length;
        const picked = draft.picks.includes(label);
        const isPick = label === recommended;
        const why = assumed && label === assumption ? ['In use now.', '']
          : isPick ? ["Claude's pick.", meta.because ? ` ${asText(meta.because)}` : ''] : null;
        return el('button', {
          type: 'button',
          class: `option${picked ? ' picked' : ''}${isPick ? ' recommended' : ''}`,
          'aria-pressed': isMulti && isOffered ? String(picked) : undefined,
          disabled: busy,
          'data-focus': named(isOffered ? `option/${label}` : 'use'),
          onclick: event => {
            if (isMulti && isOffered) {
              draft.picks = picked ? draft.picks.filter(one => one !== label) : draft.picks.concat([label]);
              render();
            } else if (isStray(event)) {
              // Meant for the question before.
            } else if (isOffered) answer(target, item, [label], draft.text.trim());
            else answer(target, item, [], [recommended, draft.text.trim()].filter(Boolean).join('\n\n'));
          },
        }, [
          el('span', { class: 'number', 'aria-hidden': 'true', text: isMulti && isOffered ? (picked ? '✓' : '') : String(number + 1) }),
          el('span', { class: 'label', text: label }),
          why ? el('span', { class: 'why' }, [el('strong', { text: why[0] }), why[1]]) : null,
        ]);
      })));
    }
    parts.push(el('div', { class: 'own' }, [text,
      el('button', {
        type: 'button',
        class: isMulti && options.length ? '' : 'quiet',
        disabled: busy,
        'data-focus': named('send'),
        text: isMulti && options.length ? 'Send' : 'Send answer',
        onclick: event => {
          if (isStray(event)) return;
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
    const finish = isDone => event => { if (!isStray(event)) give(target, item, 'finish', { isDone, text: draft.text.trim() }); };
    parts.push(text, el('div', { class: 'row' }, [
      el('button', { type: 'button', class: 'main', disabled: busy, 'data-focus': named('done'), text: 'It is done', onclick: finish(true) }),
      el('button', { type: 'button', class: 'quiet', disabled: busy, 'data-focus': named('cannot'), text: "Can't do it", onclick: finish(false) }),
    ]));
  } else {
    parts.push(el('p', { class: 'muted', text: `This page doesn't know "${asText(item.kind)}" items. Its content:` }));
    parts.push(el('pre', { class: 'text', text: JSON.stringify(content, null, 2) }));
  }

  const also = (name, words, action, extra) => el('button', { type: 'button', class: 'soft', disabled: busy, 'data-focus': named(name), text: words,
    onclick: event => { if (!isStray(event)) give(target, item, action, extra); } });
  const canDismiss = !assumed && item.kind === 'question' && !target.endedAt && (target.actions || []).includes('decline');
  const canSetAside = !assumed && (item.kind === 'question' || item.kind === 'task');
  parts.push(el('footer', { class: 'also' }, [
    assumed ? also('keep', 'Keep what Claude chose', 'keep', {}) : null,
    meta.group ? also('group', 'Send what I have', 'send', { group: asText(meta.group) }) : null,
    also('discuss', 'Talk it over in Claude Code', 'discuss', assumed ? { asCorrection: true } : {}),
    canSetAside ? also('defer', deferred ? 'Bring back' : 'Set aside', 'defer', { isDeferred: !deferred }) : null,
    canDismiss ? also('decline', 'Dismiss', 'decline', {}) : null,
    state.usesKeys && !isAlone ? el('span', { class: 'keys-hint', text: item.kind === 'question' && !form && !isElsewhere ? 'Numbers answer, J and K move' : 'J and K move' }) : null,
  ]));
  if (meta.group) {
    parts.push(el('p', { class: 'muted', text: `Part of a group to answer together: ${asText(meta.group)}. Claude gets the answers once you have given them all, or press "Send what I have".` }));
  }

  const after = responseNote(waiting);
  if (after) parts.push(after);
  if (busy) parts.push(el('p', { class: 'muted', text: 'Sending…' }));
  const refusal = state.errors.get(key);
  if (refusal) parts.push(el('p', { class: 'note bad', role: 'alert', text: refusal }));
  return article(parts);
}
