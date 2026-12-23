// JSON in its one canonical form (RFC 8785), so this page, the server, a
// session and an app all make the same bytes from the same question.

// Written out by hand rather than by sorting an object and stringifying it:
// an object always lists keys such as "10" and "9" first and as numbers,
// whatever order they were added in.
function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value !== null && typeof value === 'object') {
    const pairs = Object.keys(value).sort().map(name => `${JSON.stringify(name)}:${canonical(value[name])}`);
    return `{${pairs.join(',')}}`;
  }
  return JSON.stringify(value);
}

// What `asked` says: the SHA-256, in hex, of the question a device showed.
export async function askedDigest(item) {
  const text = canonical({ kind: item.kind, title: item.title, content: item.content ?? {} });
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join('');
}
