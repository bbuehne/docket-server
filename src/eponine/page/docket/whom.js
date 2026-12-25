// Whom a draft of a stakeholder question would go to, said on the draft, so
// that its owner learns it before they press Send and not from a refusal.

import { call, connected, session } from '../shared/api.js';
import { asText, el } from '../shared/dom.js';
import { render, state } from './state.js';

let asked = 0;

// Read only while there is a draft to say it on.
export async function loadWhom() {
  if (!state.stakeholder.some(one => one.mine && one.state === 'draft')) return;
  asked += 1;
  const turn = asked;
  let whom = null;
  try {
    const [{ given }, { teams }] = await Promise.all([call('GET', '/v1/shares'), call('GET', '/v1/teams')]);
    whom = { given: given.filter(one => one.stakeholder), teams };
  } catch {
    // This sign-in can't read them, or they didn't arrive: the draft says nothing.
  }
  if (!connected() || turn !== asked) return;
  state.whom = whom;
  render();
}

const same = (one, other) => asText(one).toLowerCase() === asText(other).toLowerCase();

// The names of a project's stakeholders, or null when they aren't known.
export function stakeholdersOf(question) {
  if (!state.whom) return null;
  const names = state.whom.given.filter(one => one.machine === question.machine && same(one.root, question.root))
    .flatMap(one => {
      if (one.person) return [one.person];
      const team = state.whom.teams.find(known => known.name === one.team);
      return team ? team.members.map(member => member.name) : [`the team ${asText(one.team)}`];
    });
  return [...new Set(names)].filter(name => !same(name, session.me)).sort();
}

const listed = names => (names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`);

// What the draft says, by who is typed in its "For" box: nobody means all.
export function whomLine(there, typed) {
  const strangers = typed.filter(name => !there.some(one => same(one, name)));
  if (!there.length) return el('p', { class: 'note warn', text: 'Nobody would get this yet: the project has no stakeholders. Add one below.' });
  if (strangers.length) {
    return el('p', { class: 'note warn', text: `${listed(strangers)} ${strangers.length === 1 ? 'is not a stakeholder' : 'are not stakeholders'} of this project. It has ${listed(there)}.` });
  }
  return el('p', { class: 'muted', text: `Goes to ${listed(typed.length ? typed : there)}.` });
}
