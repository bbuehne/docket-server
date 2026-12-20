// The docket page's service worker: shows the notifications the server sends,
// and opens the docket when one is tapped. It only shows what it is sent, as
// text, and opens only this server's own docket page.

'use strict';

self.addEventListener('push', event => {
  let message = {};
  try {
    message = event.data ? event.data.json() : {};
  } catch {
    message = {};
  }
  const title = typeof message.title === 'string' ? message.title.slice(0, 100) : 'Eponine';
  const body = typeof message.body === 'string' ? message.body.slice(0, 300) : 'Something waits for you.';
  event.waitUntil(self.registration.showNotification(title, {
    body,
    tag: 'docket',
    renotify: true,
    icon: '/docket/icon.svg',
    badge: '/docket/icon.svg',
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const docket = open.find(client => new URL(client.url).pathname.startsWith('/docket'));
    if (docket) return docket.focus();
    return self.clients.openWindow('/docket');
  })());
});
