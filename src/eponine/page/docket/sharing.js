import { call } from '../shared/api.js';
import { asText, el, fill } from '../shared/dom.js';
import { loadAll } from './live.js';
import { showProject } from './projects.js';
import { drawDiscord, loadStakeholder } from './stakeholders.js';
import { render, state } from './state.js';
import { loadWhom } from './whom.js';

// Mutes a project shared with you: its items still show here, but notify none
// of your devices. The server applies it to every session of the project.
export async function toggleMute(project) {
  const session = project.sessions && project.sessions[0];
  if (!session) return;
  try {
    const { muted } = await call('PUT', `/v1/targets/${encodeURIComponent(session.id)}/mute`, { muted: !project.muted });
    for (const target of project.sessions) {
      const known = state.targets.get(target.id);
      if (known) state.targets.set(target.id, { ...known, muted });
    }
  } catch (error) {
    window.alert(`Could not change the notifications: ${asText(error.message)}`);
  }
  render();
}

const sameRoot = (one, other) => asText(one).toLowerCase() === asText(other).toLowerCase();

export function drawSharing(project) {
  const box = el('div', { class: 'sharing' });
  fillSharing(box, project);
  return box;
}

async function fillSharing(box, project) {
  let shares;
  let teams;
  try {
    [shares, teams] = await Promise.all([call('GET', '/v1/shares', undefined, true), call('GET', '/v1/teams', undefined, true)]);
  } catch {
    box.replaceChildren();  // This sign-in can't manage shares: nothing to show.
    return;
  }
  if (project.owner) {
    const mine = shares.received.filter(one => one.owner === project.owner && one.project === project.name && one.person);
    box.replaceChildren(...mine.map(one => el('button', {
      type: 'button', class: 'quiet', text: 'Leave this shared project',
      onclick: async () => {
        if (!window.confirm(`Stop seeing ${project.label}?`)) return;
        await call('POST', `/v1/shares/${encodeURIComponent(one.id)}/remove`).catch(() => undefined);
        await loadAll();
        showProject(null);
      },
    })));
    return;
  }
  const given = shares.given.filter(one => one.machine === project.machine && sameRoot(one.root, project.root));
  const list = given.length
    ? el('ul', { class: 'share-list' }, given.map(one => el('li', {}, [
      el('span', { text: one.person ? one.person : `team ${asText(one.team)}` }),
      el('span', { class: 'muted', text: one.stakeholder ? 'stakeholder: its stakeholder questions only'
        : !one.canAnswer ? 'sees' : one.straightThrough ? 'answers, straight through' : 'answers, with your OK' }),
      one.stakeholder && one.person ? el('label', { class: 'check' }, [el('input', { type: 'checkbox', checked: one.canUpload,
        'aria-label': `${one.person} may send files`, onchange: event => letSend(one, event.target) }), ' May send files, when a question asks for some']) : null,
      el('button', {
        type: 'button', class: 'quiet', text: 'Remove',
        onclick: async () => {
          if (!window.confirm(`Stop sharing ${project.name} with ${one.person || `team ${one.team}`}?`)) return;
          await call('POST', `/v1/shares/${encodeURIComponent(one.id)}/remove`).catch(() => undefined);
          fillSharing(box, project);
          loadWhom();
        },
      }),
    ])))
    : el('p', { class: 'muted', text: 'Not shared with anyone.' });
  const error = el('p', { class: 'error', role: 'alert' });
  const letSend = (one, box) => call('POST', '/v1/shares', { machine: one.machine, root: one.root, person: one.person, stakeholder: true, canUpload: box.checked })
    .then(() => loadStakeholder(true))
    .catch(failure => { error.textContent = asText(failure.message); box.checked = !box.checked; });
  const form = el('form', {
    class: 'share-form',
    onsubmit: async event => {
      event.preventDefault();
      const fields = event.target.elements;
      const who = fields.who.value;
      const stakeholder = fields.stakeholder.checked;
      const body = { machine: project.machine, root: project.root, canAnswer: !stakeholder && fields.answer.checked,
        straightThrough: !stakeholder && fields.answer.checked && fields.through.checked, stakeholder };
      if (who.startsWith('team:')) body.team = Number(who.slice(5));
      else body.person = fields.person.value.trim();
      if (!body.team && !body.person) return;
      try {
        await call('POST', '/v1/shares', body);
        fillSharing(box, project);
        loadWhom();
      } catch (failure) {
        error.textContent = asText(failure.message);
      }
    },
  }, [
    el('select', { name: 'who', 'aria-label': 'Share with' }, [
      el('option', { value: 'person', text: 'A person, by name' }),
      ...teams.teams.map(team => el('option', { value: `team:${team.id}`, text: `Team: ${team.name}` })),
    ]),
    el('input', { name: 'person', type: 'text', placeholder: 'Their name on this server', 'aria-label': 'Person', autocomplete: 'off' }),
    el('label', { class: 'check' }, [el('input', { name: 'answer', type: 'checkbox' }), ' Can answer']),
    el('label', { class: 'check' }, [el('input', { name: 'through', type: 'checkbox' }), ' Answers go straight to Claude (no OK from you)']),
    el('label', { class: 'check' }, [el('input', { name: 'stakeholder', type: 'checkbox' }),
      ' As a stakeholder instead: they see and answer this project\'s stakeholder questions only']),
    el('button', { type: 'submit', text: 'Share' }),
  ]);
  const approval = el('label', { class: 'check' }, [el('input', { type: 'checkbox', 'aria-label': 'Standing approval' }),
    ' Send this project\'s stakeholder questions without asking me first']);
  const looking = el('label', { class: 'check' }, [el('input', { type: 'checkbox', 'aria-label': 'Show me new custom pages first' }),
    ' But show me each new custom page first (a page Claude made itself)']);
  const session = project.sessions && project.sessions[0];
  const discord = el('div', { class: 'discord' });
  if (session) {
    const path = `/v1/targets/${encodeURIComponent(session.id)}/stakeholder-settings`;
    const box2 = approval.querySelector('input');
    const box3 = looking.querySelector('input');
    // Without standing approval everything waits, so there is nothing to except.
    const fit = () => { looking.hidden = !box2.checked; };
    call('GET', path, undefined, true).then(settings => {
      box2.checked = !settings.approveEach;
      box3.checked = settings.showNewPages;
      fit();
      drawDiscord(discord, path, settings, error);
    }).catch(() => { approval.hidden = true; looking.hidden = true; });
    const keeps = (box, body) => box.addEventListener('change', () => { fit(); call('PUT', path, body()).catch(failure => {
      error.textContent = asText(failure.message);
      box.checked = !box.checked;
      fit();
    }); });
    fit();
    keeps(box2, () => ({ approveEach: !box2.checked }));
    keeps(box3, () => ({ showNewPages: box3.checked }));
  }
  fill(box,
    el('h3', { text: 'Shared with' }), list, form, error, session ? approval : null, session ? looking : null, session ? discord : null,
    el('p', { class: 'hint', text: 'They see this project\'s questions and tasks, not your machine or folders. An answer from them is a prompt to your Claude: it waits for your OK unless you let it straight through.' }),
  );
}
