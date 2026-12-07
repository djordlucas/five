import { signal } from '@preact/signals';
import { get, type JournalEvent, type Status } from './api/client';

/**
 * Five's live state: the status polled once a second, plus the journal
 * followed as an SSE stream (the source of the live turn view). Pages react
 * through these signals.
 */

/** How often the status is polled. */
const POLL_MS = 1000;

export const status = signal<Status | null>(null);
/** Whether the last poll reached five. */
export const online = signal<'connecting' | 'live' | 'offline'>('connecting');
/** The journal events seen on the stream, oldest first. */
export const events = signal<JournalEvent[]>([]);
/** The seq of the newest event on the stream. */
export const lastSeq = signal(0);
/** Bumped when a `reset` event arrives, so pages can clear their view. */
export const resetSignal = signal(0);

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

let source: EventSource | undefined;

/** Follow /api/v1/events/stream from the newest seq, appending to `events`.
 *  Fetches the status directly first: sharing the polling tick's promise can
 *  resolve while status is still null (a failed first poll), which would open
 *  the stream at after=0 and backfill the whole journal into the signals. */
export async function startEvents(): Promise<void> {
  if (source) return;
  const s = await get<Status>('/status').catch(() => null);
  const from = s?.lastSeq ?? lastSeq.value;
  source = new EventSource(`/api/v1/events/stream?after=${from}`);
  source.onmessage = (e) => {
    try {
      const ev = JSON.parse(e.data as string) as JournalEvent;
      if (ev.seq <= lastSeq.value) return;  // duplicate frame after a reconnect
      events.value = [...events.value, ev].slice(-500);
      lastSeq.value = ev.seq;
      if (ev.type === 'reset') resetSignal.value++;
    } catch {
      // A malformed frame is skipped; the stream reconnects on its own.
    }
  };
  source.onerror = () => {
    online.value = 'connecting';
  };
}

export function stopEvents(): void {
  source?.close();
  source = undefined;
}
