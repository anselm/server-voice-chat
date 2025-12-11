/**
 * Type definitions for the application
 */

// Server message types
export interface SessionMessage {
  type: 'session';
  session_id: string;
}

export interface UtteranceMessage {
  type: 'utterance';
  session_id: string;
  utterance_id: number;
  sample_rate: number;
  num_samples: number;
  duration_seconds: number;
}

export interface TranscriptionMessage {
  type: 'transcription';
  session_id: string;
  utterance_id: number;
  text: string;
}

export interface LLMResponseMessage {
  type: 'llm_response';
  session_id: string;
  utterance_id: number;
  text: string;
}

export interface LLMStatusMessage {
  type: 'llm_status';
  session_id: string;
  utterance_id: number;
  status: 'loading' | 'thinking' | 'ready' | 'complete';
  message?: string;
}

export interface TextMessage {
  type: 'text';
  text: string;
  session_id: string;
}

export type ServerMessage =
  | SessionMessage
  | UtteranceMessage
  | TranscriptionMessage
  | LLMResponseMessage
  | LLMStatusMessage
  | TextMessage;
