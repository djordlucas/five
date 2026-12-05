import { useEffect, useState } from 'preact/hooks';
import type { Goal, ProcessesPage, GoalsPage, Process } from '../api/types';
import { get, message, post } from '../api/client';
import { Badge, Facts } from '../components/ui';
import { ago } from '../format';
import { events, refresh, status } from '../live';
import styles from './Work.module.css';

/**
 * Five's monitored work: the scheduler's processes (pursue/reflect) and the
 * goals behind them, plus pause/resume. Follows the event stream so the
 * lists refresh as the tick runs.
 */
export function Work() {
  const [processes, setProcesses] = useState<Process[]>([]);
  const [goals, setGoals] = useState<Goal[]>([]);
  const [error, setError] = useState<string | null>(null);
  const s = status.value;

  const load = () => {
    void get<ProcessesPage>('/processes').then((p) => setProcesses(p.processes)).catch(() => {});
    void get<GoalsPage>('/goals').then((p) => setGoals(p.goals)).catch(() => {});
  };
  useEffect(() => {
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, []);
  // The tick writes state; refresh the lists when the stream moves.
  const n = events.value.length;
  useEffect(() => {
    load();
  }, [n]);

  const paused = s?.state === 'paused';
  const toggle = async () => {
    setError(null);
    try {
      await post(paused ? '/resume' : '/pause');
      await refresh();
      load();
    } catch (err) {
      setError(message(err));
    }
  };

  return (
    <div class={styles.page}>
      <header class={styles.bar}>
        <div class={styles.title}>
          <h2>Work</h2>
          <span class="muted">
            {s ? `state: ${s.state}` : '…'}
          </span>
        </div>
        <button type="button" onClick={() => void toggle()}>
          {paused ? 'Resume' : 'Pause'}
        </button>
      </header>
      {error && <p class="error">{error}</p>}

      {s && (
        <Facts
          rows={[
            ['backend', s.backend],
            ['model', s.model],
            ['workspace', s.workspace],
            ['busy', String(s.busy)],
            ['last seq', String(s.lastSeq)],
          ]}
        />
      )}

      <section>
        <h3>Goals</h3>
        <GoalForm onCreated={load} onError={setError} />
        {goals.length === 0 && <p class="muted">No goals yet.</p>}
        <ul class={styles.list}>
          {goals.map((g) => (
            <li key={g.id} class={styles.row}>
              <span class={styles.id}>{g.id}</span>
              <span>{g.description}</span>
              <Badge state={g.status}>{g.status}</Badge>
            </li>
          ))}
        </ul>
      </section>

      <section>
        <h3>Processes</h3>
        {processes.length === 0 && <p class="muted">Nothing scheduled.</p>}
        <ul class={styles.list}>
          {processes.map((p) => (
            <li key={p.id} class={styles.row}>
              <span class={styles.id}>{p.id}</span>
              <span class="muted">{p.kind ?? ''}</span>
              <Badge state={p.state}>{p.state}</Badge>
              <span class="muted">next {ago((p.next_at ?? p.nextAt) as string | undefined)}</span>
              {p.failures > 0 && <span class="muted">failures {p.failures}</span>}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

/** Create a goal: the tick gives it a pursue process (id = goal id). */
function GoalForm({ onCreated, onError }: { onCreated: () => void; onError: (e: string | null) => void }) {
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const submit = async () => {
    const description = text.trim();
    if (!description || sending) return;
    setSending(true);
    onError(null);
    try {
      await post('/goals', { description });
      setText('');
      onCreated();
      await refresh();
    } catch (err) {
      onError(message(err));
    } finally {
      setSending(false);
    }
  };
  return (
    <form
      class={styles.goalForm}
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <input
        type="text"
        value={text}
        placeholder="New goal for five to pursue…"
        aria-label="New goal"
        onInput={(e) => setText(e.currentTarget.value)}
      />
      <button type="submit" disabled={!text.trim() || sending}>
        Add goal
      </button>
    </form>
  );
}
