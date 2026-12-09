import { useEffect, useState } from 'preact/hooks';
import { get, message } from '../api/client';
import { Markdown } from '../markdown';
import styles from './Library.module.css';

interface DocMeta {
  id: string;
  title: string;
  tags: string;
  chars: number;
}

interface Doc extends DocMeta {
  content: string;
}

/**
 * The knowledge library: the guides in library/, browsable and searchable
 * by the person. The agent uses the same docs via its library_* tools.
 */
export function Library() {
  const [docs, setDocs] = useState<DocMeta[]>([]);
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<Doc | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    void get<{ docs: DocMeta[] }>('/library')
      .then((p) => setDocs(p.docs))
      .catch((e) => setError(message(e)))
      .finally(() => setLoaded(true));
  }, []);

  const open = async (id: string) => {
    setError(null);
    try {
      setSelected(await get<Doc>(`/library/${id}`));
    } catch (e) {
      setError(message(e));
    }
  };

  const shown = query.trim()
    ? docs.filter((d) => (d.id + ' ' + d.title + ' ' + d.tags).toLowerCase().includes(query.trim().toLowerCase()))
    : docs;

  return (
    <div class={styles.page}>
      <header class={styles.bar}>
        <div class={styles.title}>
          <h2>Library</h2>
          <span class="muted">{docs.length} docs</span>
        </div>
        <input
          type="search"
          value={query}
          placeholder="Filter…"
          aria-label="Filter library"
          onInput={(e) => setQuery(e.currentTarget.value)}
        />
      </header>
      {error && <p class="error">{error}</p>}
      {!loaded && <p class="muted">Loading…</p>}
      <div class={styles.columns}>
        <ul class={styles.list}>
          {shown.map((d) => (
            <li key={d.id}>
              <button
                type="button"
                class={`${styles.item} ${selected?.id === d.id ? styles.current : ''}`}
                onClick={() => void open(d.id)}
              >
                <span class={styles.docTitle}>{d.title}</span>
                <span class="muted">
                  {d.id} · {d.chars.toLocaleString()} chars{d.tags ? ` · ${d.tags}` : ''}
                </span>
              </button>
            </li>
          ))}
          {loaded && shown.length === 0 && <li class="muted">No matches.</li>}
        </ul>
        <section class={styles.reader}>
          {selected ? (
            <>
              <h3>{selected.title}</h3>
              <Markdown text={selected.content} class={styles.md} />
            </>
          ) : (
            <p class="muted">Select a document to read it.</p>
          )}
        </section>
      </div>
    </div>
  );
}
