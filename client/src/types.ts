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
  status: 'loading' | 'thinking' | 'speaking' | 'ready' | 'complete' | 'cancelled';
  message?: string;
}

export interface TTSStatusMessage {
  type: 'tts_status';
  session_id: string;
  enabled: boolean;
}

export interface ServerStateMessage {
  type: 'server_state';
  session_id: string;
  tts?: {
    enabled?: boolean;
    backend?: string;
    voice?: string;
    language?: string;
    speed?: number;
  };
  llm?: {
    backend?: string;
    model_id?: string;
    ready?: boolean;
  };
  audio?: {
    sample_rate?: number;
    frame_size?: number;
    transport_mode?: 'websocket' | 'webrtc' | 'dual';
    active_transport?: 'websocket' | 'webrtc';
    webrtc?: {
      available?: boolean;
      ice_servers?: string[];
      output_sample_rate?: number;
    };
  };
}

export interface TextMessage {
  type: 'text';
  text: string;
  session_id: string;
}

export interface SystemMessage {
  type: 'system';
  session_id: string;
  message?: string;
  text?: string;
}

export interface BargeInMessage {
  type: 'barge_in';
  session_id: string;
  reason: string;
  cancelled_utterance_ids: number[];
  new_utterance_id?: number;
}

export type ServerMessage =
  | SessionMessage
  | UtteranceMessage
  | TranscriptionMessage
  | LLMResponseMessage
  | LLMStatusMessage
  | TTSStatusMessage
  | ServerStateMessage
  | BargeInMessage
  | TextMessage
  | SystemMessage;
