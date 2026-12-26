// One decision its session still keeps: what was asked, what was answered, and
// a way to answer otherwise.

import { agoNode, asText, el } from '../shared/dom.js';
import { draftOf, give, isStray, said, undo } from './given.js';
import { canSend, responseNote, withdrawal } from './items.js';
import { fromLine, projectOf } from './projects.js';
import { keyOf, render, state, unsettled } from './state.js';
import { optionLabel, written } from './words.js';

// The answer a decision holds, in words.
export function answerOf(item) {
  const { how, answer } = item.content || {};
  if (how === 'dismissed') return 'Dismissed';
  return said({ action: 'answer', body: answer || {} }) || 'Answered';
}

export function drawDecision(target, item) {
  const key = keyOf(target.id, item.id);
  const content = item.content || {};
  const busy = state.busy.has(key);
  const draft = draftOf(key, item);
  const named = name => `${key}/${name}`;
  const waiting = state.latest.get(key);
  const isHeld = Boolean(state.held && state.held.key === key);
  const isDismissed = content.how === 'dismissed';
  const who = item.person ? asText(item.person) : 'You';
  const parts = [
    fromLine(projectOf(target), target, item.id, [
      el('span', {}, [isDismissed ? 'dismissed ' : 'answered ', agoNode(item.decidedAt)])]),
    el('h2', { class: 'title', text: asText(item.title) }),
    ...(content.context ? written(content.context) : []),
    el('p', { class: 'holds', text: isDismissed ? `${who} dismissed this.` : `${who} answered: ${answerOf(item)}` }),
  ];
  const article = () => el('article', { class: 'item', 'data-key': key, tabindex: '-1' }, parts);

  if (isHeld) {
    parts.push(el('p', { class: 'note good', role: 'status', text: `Changed to: ${said(state.held)}. It goes to Claude in a few seconds.` }),
      el('div', { class: 'row' }, el('button', { type: 'button', class: 'quiet', text: 'Undo', 'data-focus': named('undo'), onclick: () => undo() })));
    return article();
  }
  if (unsettled(waiting)) {
    parts.push(responseNote(waiting), ...withdrawal(waiting, named('withdraw')));
    return article();
  }
  if (target.endedAt) return article();

  const change = (choices, text) => {
    if (canSend(target, item, choices)) give(target, item, 'change', { choices, text });
  };
  parts.push(el('p', { class: 'muted', text: isDismissed ? 'You can still answer it. Claude may have gone on without an answer, and is told to look at that again.'
    : 'You can still change it. Claude may have built on the earlier answer, and is told to rework what depended on it.' }));
  const options = (Array.isArray(content.options) ? content.options : []).map(optionLabel).filter(Boolean);
  const isMulti = content.isMulti === true;
  const before = isDismissed ? [] : ((content.answer || {}).choices || []).map(asText);
  if (options.length) {
    parts.push(el('div', { class: 'options' }, options.map((label, number) => {
      const picked = draft.picks.includes(label);
      const isNow = before.includes(label);
      return el('button', {
        type: 'button', class: `option${picked ? ' picked' : ''}`, 'aria-pressed': isMulti ? String(picked) : undefined,
        // The answer it has already is no change.
        disabled: busy || (isNow && !isMulti && before.length === 1 && !asText((content.answer || {}).text).trim()),
        'data-focus': named(`option/${label}`),
        onclick: event => {
          if (isMulti) {
            draft.picks = picked ? draft.picks.filter(one => one !== label) : draft.picks.concat([label]);
            render();
          } else if (!isStray(event)) change([label], draft.text.trim());
        },
      }, [
        el('span', { class: 'number', 'aria-hidden': 'true', text: isMulti ? (picked ? '✓' : '') : String(number + 1) }),
        el('span', { class: 'label', text: label }),
        isNow ? el('span', { class: 'why' }, el('strong', { text: 'Your answer now.' })) : null,
      ]);
    })));
  }
  const text = el('textarea', { rows: 2, placeholder: 'Or write your own', 'aria-label': 'Your new answer', 'data-focus': named('text'),
    oninput: event => { draft.text = event.target.value; } });
  text.value = draft.text;
  parts.push(el('div', { class: 'own' }, [text, el('button', {
    type: 'button', class: isMulti && options.length ? '' : 'quiet', disabled: busy, 'data-focus': named('send'), text: 'Send the new answer',
    onclick: event => {
      if (isStray(event)) return;
      const picks = isMulti ? draft.picks.slice() : [];
      if (picks.length || draft.text.trim()) {
        change(picks, draft.text.trim());
        return;
      }
      state.errors.set(key, isMulti ? 'Pick at least one option, or write an answer.' : 'Write an answer, or press an option.');
      render();
    },
  })]));
  if (busy) parts.push(el('p', { class: 'muted', text: 'Sending…' }));
  const refusal = state.errors.get(key);
  if (refusal) parts.push(el('p', { class: 'note bad', role: 'alert', text: refusal }));
  return article();
}
