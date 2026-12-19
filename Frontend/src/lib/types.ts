export type Intent =
  | "policy_question"
  | "policy_value_lookup"
  | "no_retrieval"
  | "out_of_scope"
  | "needs_clarification"
  | "blocked";

export type Outcome =
  | "answered"
  | "partial"
  | "not_found"
  | "ticket_offered"
  | "ticket_created"
  | "ticket_updated"
  | "ticket_declined"
  | "direct_reply"
  | "out_of_scope"
  | "clarification"
  | "blocked"
  | "";

export interface DocumentCitation {
  ref: number;
  source_id: string;
  type: "document";
  doc_id: string;
  file_name: string;
  section: string | null;
  page: number | null;
  score?: number;
}

export interface TableCitation {
  ref: number;
  source_id: string;
  type: "policy_table";
  category: string;
  attribute: string;
  source: string | null;
}

export type Citation = DocumentCitation | TableCitation;

export interface TicketOfferInterrupt {
  type: "ticket_offer";
  message: string;
  unanswered_parts: string[];
  existing_ticket_id: number | null;
}

export interface ChatResponse {
  thread_id: string;
  status: "completed" | "awaiting_ticket_decision";
  outcome: Outcome;
  reply: string;
  answer: string;
  citations: Citation[];
  intents: Intent[];
  unanswered_parts: string[];
  ticket_id: number | null;
  interrupt: TicketOfferInterrupt | null;
  alerts: string[];
  /** The message as processed by the server (PII redacted). Only on /chat. */
  message?: string;
}

// ----- client-side conversation model -----

export interface UserTurn {
  id: string;
  role: "user";
  text: string;
  redacted?: boolean;
  createdAt: number;
}

export interface AssistantTurn {
  id: string;
  role: "assistant";
  response?: ChatResponse;
  error?: string;
  createdAt: number;
}

export type Turn = UserTurn | AssistantTurn;

export interface Thread {
  id: string;
  title: string;
  turns: Turn[];
  createdAt: number;
  updatedAt: number;
}

export interface VoiceAdapter {
  state: 'idle' | 'connecting' | 'listening' | 'thinking' | 'speaking' | 'error';
  inputVolume: number;
  outputVolume: number;
}

// Full Web Speech types come from @types/dom-speech-recognition. assistant-ui also declares
// window.SpeechRecognition with a cut-down type (no onresult/onerror/onend); declaring it here
// with the full type makes window.SpeechRecognition expose every handler. Keep these optional:
// assistant-ui's declarations are optional and all declarations must use the same modifiers.
declare global {
  interface Window {
    SpeechRecognition?: typeof SpeechRecognition;
    webkitSpeechRecognition?: typeof SpeechRecognition;
  }
}
