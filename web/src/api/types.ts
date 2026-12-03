// The API's response and request shapes, shared by the server and the web UI.

export interface Status {
  backend: string;
  model: string;
  endpoint: string;
  think: boolean;
  workspace: string;
  /** Five is answering a message. */
  busy: boolean;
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
