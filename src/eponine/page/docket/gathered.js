// What a project's stakeholders voted and wrote on a question's files, put
// together for its owner: under each file, and as a count of them all.

import { asText, el } from '../shared/dom.js';

const saidOf = (question, number) => question.answers
  .map(answer => ({ person: answer.person, ...answer.votes.find(one => one.file === number) }))
  .filter(one => one.vote || one.comment);
const count = (said, vote) => said.filter(one => one.vote === vote).length;

function countWords(question, said) {
  if (question.files.vote === 'one') return `${count(said, 'yes')} chose this`;
  return question.files.vote === 'each' ? `${count(said, 'yes')} yes, ${count(said, 'no')} no` : null;
}

// Under one file: how many, and who said what.
export function besideOwn(question, number) {
  const said = saidOf(question, number);
  const words = countWords(question, said);
  return el('div', { class: 'gathered' }, [
    words ? el('p', { class: 'count', text: words }) : null,
    said.length ? el('ul', {}, said.map(one => el('li', { class: 'said' }, [
      el('strong', { text: one.person }),
      [question.files.vote === 'each' && one.vote ? `: ${one.vote}` : '', one.comment ? `: ${one.comment}` : ''].join(''),
    ]))) : null,
  ]);
}

// How many took an option that is no file.
export const chose = (question, option) => `${question.answers.filter(one => one.choice === option).length} chose this`;

// All the votes as they stand, a line each.
export function tally(question) {
  const lines = question.files.vote === null ? [] : question.files.items.map((one, number) => {
    const said = saidOf(question, number);
    return `${asText(one.label)}: ${question.files.vote === 'one' ? count(said, 'yes') : countWords(question, said)}`;
  });
  for (const option of question.options) {
    const chosen = question.answers.filter(one => one.choice === option).length;
    if (chosen) lines.push(`${option}: ${chosen}`);
  }
  return `Votes, ${question.answers.length} of ${question.to.length} answered:\n${lines.join('\n')}`;
}
