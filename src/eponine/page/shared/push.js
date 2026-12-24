// This browser's own push subscription, if notifications were turned on in it:
// what turns them on, and what signs out, both need it.

import { call } from './api.js';

export const PUSH_FOR = 'docket.pushFor';  // who turned them on here

export async function pushSubscription() {
  if (!('serviceWorker' in navigator && 'PushManager' in window)) return null;
  const registration = await navigator.serviceWorker.getRegistration('/docket/');
  return registration ? registration.pushManager.getSubscription() : null;
}

// Telling the server of them and ending them take turns: one overtaking the
// other would leave a device on that its person had turned off.
let last = Promise.resolve();
export function inTurn(work) {
  const mine = last.then(work);
  last = mine.catch(() => undefined);
  return mine;
}

// Ends this browser's notifications, on the server and here.
export const endPush = () => inTurn(async () => {
  const subscription = await pushSubscription().catch(() => null);
  if (subscription) {
    await call('POST', '/v1/push/unsubscribe', { endpoint: subscription.endpoint }, true).catch(() => undefined);
    await subscription.unsubscribe().catch(() => undefined);
  }
  try {
    localStorage.removeItem(PUSH_FOR);
  } catch {
    // Nothing was kept then.
  }
});
