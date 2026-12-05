import type { JournalEvent } from '../api/types';
import { Badge } from '../components/ui';
import { clock, pretty } from '../format';
import { events, lastSeq } from '../live';
import styles from './Events.module.css';

/**
 * The journal, live: every event from the SSE stream, newest first — turns,
 * model calls, tool calls, processes, approvals, resets.
 */
export function Events() {
  const evs = events.value;
  const shown = [...evs].reverse().slice(0, 200);
  return (
    <div class={styles.page}>
      <header class={styles.bar}>
        <div class={styles.title}>
          <h2>Events</h2>
          <span class="muted">live journal · last seq {lastSeq.value || '…'}</span>
        </div>
      </header>
      {shown.length === 0 && <p class="muted">Waiting for events…</p>}
      <ul class={styles.list}>
        {shown.map((e) => (
          <EventRow key={e.seq} e={e} />
        ))}
      </ul>
    </div>
  );
}

function EventRow({ e }: { e: JournalEvent }) {
  const payload = Object.fromEntries(
    Object.entries(e).filter(([k]) => !['seq', 'agent', 'turn', 'span', 'parentSpan', 'type', 'at'].includes(k)),
  );
  return (
    <li class={styles.row}>
      <span class={styles.seq}>#{e.seq}</span>
      <Badge state={badgeState(e.type)}>{e.type}</Badge>
      <span class={styles.span}>{e.span}</span>
      <span class="muted">{clock(e.at)}</span>
      {Object.keys(payload).length > 0 && <pre class={styles.payload}>{pretty(payload)}</pre>}
    </li>
  );
}

/** Map an event type onto a badge colour. */
function badgeState(type: string): string {
  if (type.endsWith('_end') || type === 'done' || type === 'reset') return 'done';
  if (type.endsWith('_start') || type.endsWith('_run') || type === 'tool_end') return 'running';
  if (type.includes('error') || type.includes('fail')) return 'failed';
  return 'info';
}
