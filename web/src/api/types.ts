// The API's response and request shapes, shared by the server and the web UI.

export interface Status {
  backend: string;
  model: string;
  endpoint: string;
  think: boolean;
  workspace: string;
  /** Five is answering a message. */
  busy: boolean;
  /** "running" while a turn is in flight, else "idle" (paused later). */
  state: string;
  /** The last journal event's seq. */
  lastSeq: number;
}

/** One journal event, as /api/v1/events serves it. */
export interface JournalEvent {
  seq: number;
  agent: string;
  turn: number;
  span: string;
  parentSpan: string | null;
  type: string;
  at: string;
  [key: string]: unknown;
}

export interface EventsPage {
  events: JournalEvent[];
  last: number;
}

/** One message of the conversation with five. */
export interface ChatMessage {
  id: number;
  at: string;
  role: 'user' | 'assistant';
  content: string;
  /** A thinking model's reasoning behind its reply. */
  thinking?: string;
  durationMs?: number;
}

export interface ChatPage {
  messages: ChatMessage[];
}

export interface ErrorBody {
  error: { message: string };
}

export interface Approval {
  id: string;
  tool: string;
  status: string;
  requested_at: string;
  decided_at: string | null;
  decided_by: string | null;
}

export interface ApprovalsPage {
  approvals: Approval[];
}
