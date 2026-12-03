import { signal } from '@preact/signals';
import { get, type Status } from './api/client';

/**
 * Five's live state, polled once a second: the status, so the page knows
 * whether five is online and busy answering.
 */

/** How often the status is polled. */
const POLL_MS = 1000;

export const status = signal<Status | null>(null);
/** Whether the last poll reached five. */
export const online = signal<'connecting' | 'live' | 'offline'>('connecting');

let timer: ReturnType<typeof setTimeout> | undefined;
let polling = false;
let inflight: Promise<void> | undefined;

/** One poll at a time: a refresh during a poll waits for it. */
function poll(): Promise<void> {
  inflight ??= pollOnce().finally(() => {
    inflight = undefined;
  });
  return inflight;
}

async function pollOnce(): Promise<void> {
  try {
    status.value = await get<Status>('/status');
    online.value = 'live';
  } catch {
    online.value = 'offline';
  }
}

/** Poll now, then every POLL_MS. */
export function startPolling(): void {
  if (polling) return;
  polling = true;
  const tick = async () => {
    await poll();
    if (polling) timer = setTimeout(tick, POLL_MS);
  };
  void tick();
}

export function stopPolling(): void {
  polling = false;
  clearTimeout(timer);
}

/** Poll now: after an action, so the page does not wait for the next tick. */
export function refresh(): Promise<void> {
  return poll();
}
