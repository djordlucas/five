import { useState } from 'preact/hooks';
import type { ChatPage } from '../api/types';
import { message, post } from '../api/client';
import { refresh, status } from '../live';
import styles from './Config.module.css';

/**
 * Five's configuration and dangerous actions: the status facts and the
 * conversation reset (a reset is a journal event; goals, processes, memories
 * and workspace files survive it).
 */
export function Config() {
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const s = status.value;

  const reset = async () => {
    setError(null);
    setDone(false);
    try {
      await post<ChatPage>('/reset');
      setDone(true);
      await refresh();
    } catch (err) {
      setError(message(err));
    }
  };

  return (
    <div class={styles.page}>
      <header class={styles.bar}>
        <div class={styles.title}>
          <h2>Config</h2>
          <span class="muted">{s ? `state: ${s.state}` : '…'}</span>
        </div>
      </header>
      {error && <p class="error">{error}</p>}

      <section>
        <h3>Status</h3>
        {s && (
          <dl class={styles.facts}>
            <dt>backend</dt>
            <dd>{s.backend}</dd>
            <dt>model</dt>
            <dd>{s.model}</dd>
            <dt>endpoint</dt>
            <dd>{s.endpoint}</dd>
            <dt>workspace</dt>
            <dd>{s.workspace}</dd>
            <dt>state</dt>
            <dd>{s.state}</dd>
            <dt>last seq</dt>
            <dd>{s.lastSeq}</dd>
          </dl>
        )}
      </section>

      <section>
        <h3>Danger zone</h3>
        <div class={styles.danger}>
          <p>
            Reset clears the conversation. Goals, processes, memories, approvals and workspace files are kept.
          </p>
          <button type="button" class={styles.dangerButton} onClick={() => void reset()}>
            Reset conversation
          </button>
          {done && <span class="muted">Conversation cleared.</span>}
        </div>
      </section>
    </div>
  );
}
