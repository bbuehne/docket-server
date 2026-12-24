// This browser's own push subscription, if notifications were turned on in it:
// what turns them on, and what signs out, both need it.

import { call } from './api.js';

export const PUSH_FOR = 'docket.pushFor';  // who turned them on here

export async function pushSubscription() {
  if (!('serviceWorker' in navigator && 'PushManager' in window)) return null;
  const registration = await navigator.serviceWorker.getRegistration('/docket/');
  return registration ? registration.pushManager.getSubscription() : null;
}

// Ends this browser's notifications, on the server and here.
export async function endPush() {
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
}
