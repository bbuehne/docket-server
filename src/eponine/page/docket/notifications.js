// Notifications on this device, from the browser's own push service.

import { call, session } from '../shared/api.js';
import { $, asText } from '../shared/dom.js';
import { endPush, inTurn, PUSH_FOR, pushSubscription } from '../shared/push.js';

const PUSH_TEXT = 'docket.pushText';
const PUSH_AT = 'docket.pushAt';
const canPush = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;

function fromBase64Url(text) {
  const padded = text.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (text.length % 4)) % 4);
  return Uint8Array.from(atob(padded), char => char.charCodeAt(0));
}

// Its own worker, running: the page itself is outside the worker's part of the
// site, so the browser's own "ready" would never come.
function running(registration) {
  const worker = registration.active || registration.waiting || registration.installing;
  if (!worker || worker.state === 'activated') return Promise.resolve();
  return new Promise((resolve, reject) => {
    worker.addEventListener('statechange', () => {
      if (worker.state === 'activated') resolve();
      else if (worker.state === 'redundant') reject(new Error('the browser did not keep what shows them'));
    });
  });
}

function turnedOnBy() {
  try {
    return localStorage.getItem(PUSH_FOR);
  } catch {
    return null;
  }
}

// Shown once it is known who is signed in. The server holds a device's
// notifications for the sign-in that turned them on, so a new sign-in of the
// same person takes them over; anyone else's here are ended.
export async function showNotify() {
  if (!canPush()) return;
  $('notify').hidden = false;
  try {
    $('notify-text').checked = localStorage.getItem(PUSH_TEXT) === 'yes';
    const at = localStorage.getItem(PUSH_AT);
    if (['low', 'medium', 'high', 'blocked'].includes(at)) $('notify-at').value = at;
  } catch {
    $('notify-text').checked = false;
  }
  const subscription = await pushSubscription().catch(() => null);
  if (subscription && turnedOnBy() !== session.me) {
    await endPush();
    drawNotify(false);
    return;
  }
  try {
    drawNotify(await sendSubscription());
  } catch (error) {
    drawNotify(false, `Not on just now: ${asText(error.message)}`);
  }
}

function drawNotify(on, words) {
  $('notify-toggle').textContent = on ? 'Turn off' : 'Turn on';
  $('notify-toggle').dataset.on = on ? 'yes' : 'no';
  $('notify-state').textContent = words ?? (on ? 'On for this device.' : 'Off for this device.');
}

// Tells the server of this browser's subscription as it is when its turn
// comes, and says whether there still was one.
const sendSubscription = () => inTurn(async () => {
  const subscription = await pushSubscription().catch(() => null);
  if (!subscription) return false;
  const given = subscription.toJSON();
  const stored = await call('PUT', '/v1/push/subscription', {
    endpoint: given.endpoint,
    keys: { p256dh: given.keys.p256dh, auth: given.keys.auth },
    showText: $('notify-text').checked,
    notifyAt: $('notify-at').value,
  });
  if (stored && stored.notifyAt) $('notify-at').value = stored.notifyAt;
  return true;
});

export async function toggleNotify() {
  $('notify-toggle').disabled = true;
  try {
    if ($('notify-toggle').dataset.on === 'yes') {
      await endPush();
      drawNotify(false);
      return;
    }
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') {
      drawNotify(false, 'This browser was not allowed to show notifications. Allow them in its settings for this site.');
      return;
    }
    const registration = await navigator.serviceWorker.register('/docket/sw.js', { scope: '/docket/' });
    await running(registration);
    const { publicKey } = await call('GET', '/v1/push/key');
    await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: fromBase64Url(publicKey),
    });
    if (!await sendSubscription()) throw new Error('the browser did not keep them');
    try {
      localStorage.setItem(PUSH_FOR, session.me);
    } catch {
      // On until the next visit then.
    }
    drawNotify(true);
  } catch (error) {
    drawNotify(false, `Could not turn notifications on: ${asText(error.message)}`);
  } finally {
    $('notify-toggle').disabled = false;
  }
}

export async function changeNotifyText() {
  try {
    localStorage.setItem(PUSH_TEXT, $('notify-text').checked ? 'yes' : 'no');
    localStorage.setItem(PUSH_AT, $('notify-at').value);
  } catch {
    // Kept for this visit only.
  }
  try {
    if (await sendSubscription()) drawNotify(true);
  } catch (error) {
    drawNotify(true, `Could not change it: ${asText(error.message)}`);
  }
}
