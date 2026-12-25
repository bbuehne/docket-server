// Words a tool wrote, with their web addresses as links and a Copy button
// beside what is there to be pasted. The rules are the ones the pane uses.

import { asText, el } from '../shared/dom.js';

export const optionLabel = option => asText(option && typeof option === 'object' ? (option.label ?? option.text ?? '') : option);

// An address is always shown as it is, so words can't hide where a link goes.
// Not made a link: one with a name before an `@`, which can pass for another
// site, and one that was cut short.
function partsOf(text) {
  const parts = [];
  let from = 0;
  for (const found of text.matchAll(/https?:\/\/[\x21-\x7e]+/gi)) {
    // What closes the sentence around an address isn't part of it, nor is a
    // bracket that was opened before it.
    let href = found[0].replace(/["'<>`\\^{|}].*$/, '');
    while (/[.,;:!?*_)\]]$/.test(href)
      && !(href.endsWith(')') && href.split('(').length >= href.split(')').length)) href = href.slice(0, -1);
    const host = (/^https?:\/\/([^/?#]+)/i.exec(href) || [])[1] || '';
    const end = found.index + href.length;
    const next = text.slice(end, end + 2);
    const isCutShort = next.startsWith('…') || (/^[^\x00-\x7f]/.test(next) && /^[\p{L}\p{N}]/u.test(next));
    if (!host || host.includes('@') || isCutShort || href.length > 2048) continue;
    parts.push(text.slice(from, found.index));
    parts.push(el('a', { target: '_blank', rel: 'noopener noreferrer', href, text: href }));
    from = end;
  }
  parts.push(text.slice(from));
  return parts;
}

function copyButton(what) {
  return el('button', {
    type: 'button', class: 'quiet copy', text: 'Copy', 'aria-label': `Copy ${what}`,
    onclick: async event => {
      const button = event.currentTarget;
      try {
        await navigator.clipboard.writeText(what);
        button.textContent = 'Copied';
      } catch {
        button.textContent = 'Select it to copy';
      }
      setTimeout(() => { button.textContent = 'Copy'; }, 2000);
    },
  });
}

// One run of words. What stands in backticks shows as code, with Copy where it
// is worth it: a command or a path, not a plain word such as `main`.
export function linked(given) {
  const nodes = [];
  asText(given).split(/`([^`\n]+)`/).forEach((piece, index) => {
    const code = piece.trim();
    if (index % 2 === 0) nodes.push(...partsOf(piece));
    else if (/^https?:\/\/\S+$/i.test(code)) nodes.push(...partsOf(code));
    else {
      nodes.push(el('code', { text: code }));
      if (/[^\p{L}\p{N}]/u.test(code)) nodes.push(' ', copyButton(code));
    }
  });
  return nodes.filter(node => node !== '');
}

// Several lines: words, and blocks between lines of three backticks, each
// copied whole. A block that is never closed is only text.
export function written(text) {
  const parts = [];
  let lines = [];
  let code = null;
  const words = () => {
    const said = lines.join('\n').trim();
    if (said) parts.push(el('p', { class: 'text' }, linked(said)));
    lines = [];
  };
  for (const line of asText(text).split('\n')) {
    if (line.trim() !== '```') (code || lines).push(line);
    else if (!code) code = [];
    else {
      words();
      // No line break at the end: pasted in a terminal, that would run it.
      const block = code.join('\n').replace(/^\n+|\s+$/g, '');
      if (block) parts.push(el('div', { class: 'code-block' }, [el('pre', {}, el('code', { text: block })), copyButton(block)]));
      code = null;
    }
  }
  if (code) lines.push('```', ...code);
  words();
  return parts;
}
