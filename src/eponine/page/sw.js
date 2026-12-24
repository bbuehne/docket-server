// The docket page's service worker: shows the notifications the server sends,
// and opens what one is about when it is tapped. It only shows what it is sent, as
// text, and opens only this server's own docket page.

'use strict';

self.addEventListener('push', event => {
  let message = {};
  try {
    message = event.data ? event.data.json() : {};
  } catch {
    message = {};
  }
  const title = typeof message.title === 'string' ? message.title.slice(0, 100) : 'Docket';
  const body = typeof message.body === 'string' ? message.body.slice(0, 300) : 'Something waits for you.';
  // Only this page's own address, and in it only an item: never elsewhere.
  const url = typeof message.url === 'string' && /^\/docket(#[\w/:.-]{1,200})?$/.test(message.url) ? message.url : '/docket';
  event.waitUntil(self.registration.showNotification(title, {
    body,
    data: { url },
    // The server's own notices stand beside a docket notice, not in its place.
    tag: ['backup', 'files'].includes(message.tag) ? message.tag : 'docket',
    renotify: true,
    icon: '/docket/icon.svg',
    badge: '/docket/icon.svg',
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/docket';
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const docket = open.find(client => new URL(client.url).pathname === '/docket');
    if (docket) {
      // Told rather than sent there: loading it again would lose what is typed.
      docket.postMessage({ open: url.slice('/docket'.length) });
      return docket.focus();
    }
    return self.clients.openWindow(url);
  })());
});
