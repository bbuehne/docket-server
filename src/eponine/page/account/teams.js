// The person's teams, below their keys.

import { call } from '../shared/api.js';
import { $, asText, el } from '../shared/dom.js';

export async function showTeams() {
  $('teams-error').textContent = '';
  let listed;
  try {
    listed = await call('GET', '/v1/teams');
  } catch (error) {
    $('teams-error').textContent = asText(error.message);
    return;
  }
  $('teams-part').hidden = listed.teams.length === 0;
  $('team-list').replaceChildren(...listed.teams.map(drawTeam));
}

function drawTeam(team) {
  const keeps = team.retentionDays ? `keeps ${team.retentionDays} days` : "keeps the server's default";
  const members = team.members.map(member => el('li', {}, [
    el('span', { text: member.name }),
    member.admin ? el('span', { class: 'chip', text: 'admin' }) : null,
    team.admin ? el('button', {
      class: 'quiet', type: 'button', text: member.admin ? 'Make member' : 'Make admin',
      onclick: () => teamCall(team, 'PUT', 'members', { person: member.name, admin: !member.admin }),
    }) : null,
    team.admin ? el('button', {
      class: 'quiet', type: 'button', text: 'Remove',
      onclick: () => window.confirm(`Remove ${member.name} from ${team.name}?`)
        && teamCall(team, 'POST', 'members/remove', { person: member.name }),
    }) : null,
  ]));
  const adminTools = team.admin ? el('form', {
    class: 'team-add',
    onsubmit: event => {
      event.preventDefault();
      const name = event.target.elements.person.value.trim();
      if (name) teamCall(team, 'PUT', 'members', { person: name, admin: false });
    },
  }, [
    el('input', { name: 'person', type: 'text', placeholder: 'Add a person by name', autocomplete: 'off', 'aria-label': `Add a person to ${team.name}` }),
    el('button', { type: 'submit', text: 'Add' }),
    el('select', {
      'aria-label': `How long ${team.name} keeps what is settled`,
      onchange: event => teamCall(team, 'PUT', 'retention', { days: event.target.value ? Number(event.target.value) : null }),
    }, [['', "Server's default"], ['30', '30 days'], ['90', '90 days'], ['365', 'A year'], ['1095', 'Three years']]
      .map(([value, words]) => el('option', {
        value, text: words, selected: String(team.retentionDays ?? '') === value,
      }))),
  ]) : el('button', {
    class: 'quiet', type: 'button', text: 'Leave this team',
    onclick: () => window.confirm(`Leave ${team.name}?`) && leaveTeam(team),
  });
  return el('div', { class: 'team' }, [
    el('div', {}, [el('strong', { text: team.name }), team.admin ? el('span', { class: 'chip', text: 'you admin it' }) : null]),
    el('div', { class: 'hint', text: keeps }),
    el('ul', { class: 'members' }, members),
    adminTools,
  ]);
}

async function teamCall(team, method, path, body) {
  $('teams-error').textContent = '';
  try {
    await call(method, `/v1/teams/${encodeURIComponent(team.id)}/${path}`, body);
  } catch (error) {
    $('teams-error').textContent = asText(error.message);
  }
  showTeams();
}

async function leaveTeam(team) {
  let me;
  try {
    me = await call('GET', '/v1/me');
  } catch (error) {
    $('teams-error').textContent = asText(error.message);
    return;
  }
  teamCall(team, 'POST', 'members/remove', { person: me.person });
}
