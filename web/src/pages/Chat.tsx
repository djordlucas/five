import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks';
import { memo } from 'preact/compat';
import type { Approval } from '../api/types';
import { type ApprovalsPage, type ChatMessage, type ChatPage, get, message, post } from '../api/client';
import { clock, duration } from '../format';
import { events, online, refresh, resetSignal, status } from '../live';
import { Icon } from '../components/Icon';
import { Markdown } from '../markdown';
import styles from './Chat.module.css';

/** The chat with five: the conversation, newest at the bottom, and the box to write in. */
export function Chat() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  // Auto-scroll on new messages, as a lock toggle (on by default).
  const [locked, setLocked] = useState<boolean>(() => localStorage.getItem('five.chat.scrollLock') !== 'off');
  const s = status.value;

  // The conversation once, then after every action.
  const load = () =>
    void get<ChatPage>('/chat')
      .then((p) => setMessages(p.messages))
      .finally(() => setLoaded(true));
  useEffect(() => {
    load();
  }, []);
  // Live: a finished turn brings the new reply; a reset clears the view.
  const nEvents = events.value.length;
  const nResets = resetSignal.value;
  useEffect(() => {
    const last = events.value[events.value.length - 1];
    if (last && (last.type === 'turn_end' || last.type === 'reset')) load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nEvents, nResets]);

  // Pending tool activations (self-modification approvals).
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const loadApprovals = () =>
    void get<ApprovalsPage>('/approvals?status=pending').then((p) => setApprovals(p.approvals)).catch(() => {});
  useEffect(() => {
    loadApprovals();
    const t = setInterval(loadApprovals, 3000);
    return () => clearInterval(t);
  }, []);
  const decide = async (id: string, decision: 'approved' | 'refused') => {
    try {
      await post(`/approvals/${id}`, { decision });
      await loadApprovals();
      await refresh();
    } catch (err) {
      setError(message(err));
    }
  };

  // Follow the bottom as messages arrive, while the scroll lock is on.
  useLayoutEffect(() => {
    if (locked) bottom.current?.scrollIntoView({ block: 'end' });
  }, [messages.length, error, locked]);
  const toggleLock = () =>
    setLocked((v) => {
      localStorage.setItem('five.chat.scrollLock', v ? 'off' : 'on');
      return !v;
    });

  const busy = s?.busy ?? false;

  return (
    <div class={styles.page}>
      <header class={styles.bar}>
        <button
          type="button"
          class={styles.lock}
          onClick={toggleLock}
          aria-pressed={locked}
          title={locked ? 'Auto-scroll on (locked) — click to unlock' : 'Auto-scroll off — click to lock'}
          aria-label={locked ? 'Auto-scroll locked on' : 'Auto-scroll off'}
        >
          <Icon name={locked ? 'lock' : 'unlock'} size={16} />
        </button>
        <div class={styles.title}>
          <h2>
            five · {s?.model ?? '…'}
            {s?.think && ' · thinking'}
          </h2>
          <span class="muted">
            {online.value === 'offline' ? 'offline' : busy ? 'answering…' : 'ready'}
          </span>
        </div>
      </header>
      {approvals.length > 0 && (
        <section class={styles.approvals} aria-label="Pending tool approvals">
          {approvals.map((a) => (
            <div key={a.id} class={styles.approval}>
              <span>
                <strong>{a.tool}</strong> wants to become a tool (trialed OK) · {clock(a.requested_at)}
              </span>
              <span class={styles.approvalActions}>
                <button type="button" onClick={() => void decide(a.id, 'approved')}>Approve</button>
                <button type="button" onClick={() => void decide(a.id, 'refused')}>Refuse</button>
              </span>
            </div>
          ))}
        </section>
      )}
      {!loaded && <p class="muted">Loading…</p>}
      {loaded && messages.length === 0 && <p class="muted">Nothing yet. Say something below.</p>}
      {messages.map((m) => (m.role === 'user' ? <You key={m.id} m={m} /> : <Five key={m.id} m={m} />))}
      {error && <Notice text={error} />}
      {busy && (
        <div class={styles.working} role="status" aria-live="polite">
          <div class={styles.workingHead}>
            <span class={styles.pulse} aria-hidden="true" />
            <span>{liveActivity() || 'five is thinking…'}</span>
          </div>
        </div>
      )}
      <div ref={bottom} />
      <Composer onSent={setMessages} onError={setError} />
    </div>
  );
}

/** An error as a message in the conversation (client-side only: a failed
 *  turn is never persisted server-side). */
function Notice({ text }: { text: string }) {
  return (
    <div class={styles.notice} role="alert">
      {text}
    </div>
  );
}

/** What five is doing right now, from the newest journal events (the SSE stream). */
function liveActivity(): string {
  const evs = events.value;
  for (let i = evs.length - 1; i >= 0; i--) {
    const e = evs[i];
    if (e.type === 'tool_end') return `running ${String(e.tool ?? 'tool')}…`;
    if (e.type === 'llm_response') {
      const calls = Array.isArray(e.toolCalls) ? (e.toolCalls as string[]) : [];
      return calls.length ? `calling ${calls.join(', ')}…` : 'thinking…';
    }
    if (e.type === 'turn_start') return 'processing…';
  }
  return '';
}

/** The person's message, on the right. Memoized: the 1s status poll re-renders
 *  the page, and re-parsing every markdown bubble each second froze the page. */
const You = memo(function You({ m }: { m: ChatMessage }) {
  return (
    <div class={styles.you}>
      {m.content}
      <span class={styles.bubbleMeta}>you · {clock(m.at)}</span>
    </div>
  );
});

/** Replies longer than this render collapsed first, so a huge dump (a pasted
 *  page, say) doesn't block the first paint for seconds. */
const LONG_MESSAGE_CHARS = 4000;

/** Five's reply, on the left: a bubble, the thinking behind it folded. */
const Five = memo(function Five({ m }: { m: ChatMessage }) {
  const [expanded, setExpanded] = useState(false);
  const long = m.content.length > LONG_MESSAGE_CHARS;
  const text = long && !expanded ? m.content.slice(0, LONG_MESSAGE_CHARS) : m.content;
  return (
    <div class={styles.five}>
      {m.thinking && (
        <details class={styles.thinking}>
          <summary>Thinking</summary>
          <pre class={styles.pre}>{m.thinking}</pre>
        </details>
      )}
      <Markdown text={text} class={styles.md} />
      {long && (
        <button type="button" class={styles.expand} onClick={() => setExpanded(!expanded)}>
          {expanded ? 'Show less' : `Show all ${m.content.length.toLocaleString()} chars`}
        </button>
      )}
      <span class={styles.bubbleMeta}>
        five · {clock(m.at)}
        {m.durationMs !== undefined && ` · ${duration(m.durationMs)}`}
      </span>
    </div>
  );
});

/** Where the person writes to five. Enter sends; the reply comes back with the whole conversation. */
function Composer({ onSent, onError }: { onSent: (messages: ChatMessage[]) => void; onError: (e: string | null) => void }) {
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const send = async () => {
    const t = text.trim();
    if (!t || sending) return;
    setSending(true);
    onError(null);
    setText('');  // the message leaves the box as soon as it is sent
    try {
      const page = await post<ChatPage>('/chat', { text: t });
      onSent(page.messages);
      await refresh();
    } catch (err) {
      onError(message(err));
    } finally {
      setSending(false);
    }
  };
  return (
    <form
      class={styles.composer}
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
    >
      <div class={styles.composerRow}>
        <textarea
          rows={2}
          value={text}
          placeholder="Chat with five…"
          aria-label="Chat with five"
          onInput={(e) => setText(e.currentTarget.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
              e.preventDefault();
              void send();
            }
          }}
        />
      </div>
    </form>
  );
}
