/**
 * WebSocketClient: Manages WebSocket connection to server
 */

export type MessageHandler = (message: any) => void;

export type WebSocketCallbacks = {
  onSessionCreated: (sessionId: string) => void;
  onUtterance: (data: any) => void;
  onTranscription: (data: any) => void;
  onLLMResponse: (data: any) => void;
  onLLMStatus: (data: any) => void;
  onTTSStatus: (data: any) => void;
  onServerState?: (data: any) => void;
  onAudioResponse: (audioBlob: Blob) => void;
  onBargeIn: (data: any) => void;
  onMessage: (message: any) => void;
  onError: (error: Error) => void;
  onConnected: () => void;
  onDisconnected: () => void;
};

export class WebSocketClient {
  private ws: WebSocket | null = null;
  private sessionId: string;
  private serverUrl: string;
  private callbacks: WebSocketCallbacks;
  private reconnectAttempts = 0;
  private maxReconnectAttempts = 5;

  constructor(serverUrl: string, sessionId: string, callbacks: WebSocketCallbacks) {
    this.serverUrl = serverUrl;
    this.sessionId = sessionId;
    this.callbacks = callbacks;
  }

  /**
   * Connect to WebSocket server
   */
  connect(): void {
    try {
      const url = `${this.serverUrl}/ws/audio?session_id=${this.sessionId}`;
      this.ws = new WebSocket(url);

      this.ws.onopen = () => {
        console.log('[WS] Connected', { url });
        this.reconnectAttempts = 0;
        this.callbacks.onConnected();
      };

      this.ws.onmessage = (event) => {
        this.handleMessage(event);
      };

      this.ws.onerror = (error) => {
        console.error('WebSocket error:', error);
        this.callbacks.onError(new Error('WebSocket connection error'));
      };

      this.ws.onclose = () => {
        console.log('WebSocket disconnected');
        this.callbacks.onDisconnected();
        this.attemptReconnect();
      };

    } catch (error) {
      this.callbacks.onError(error as Error);
    }
  }

  /**
   * Handle incoming WebSocket message
   */
  private handleMessage(event: MessageEvent): void {
    try {
      // Check if it's binary data (audio response)
      if (event.data instanceof Blob) {
        const audioBlob = event.data.type
          ? event.data
          : new Blob([event.data], { type: 'audio/wav' });
        console.log('[WS] Received audio response', { bytes: audioBlob.size });
        this.callbacks.onAudioResponse(audioBlob);
        return;
      }

      // Parse JSON message
      const message = JSON.parse(event.data);
      console.log('[WS] Received message', message);
      
      // Handle different message types
      switch (message.type) {
        case 'session':
          this.sessionId = message.session_id;
          this.callbacks.onSessionCreated(message.session_id);
          break;
        
        case 'utterance':
          this.callbacks.onUtterance(message);
          break;
        
        case 'transcription':
          this.callbacks.onTranscription(message);
          break;
        
        case 'llm_response':
          this.callbacks.onLLMResponse(message);
          break;

        case 'llm_status':
          this.callbacks.onLLMStatus(message);
          break;

        case 'tts_status':
          this.callbacks.onTTSStatus(message);
          break;

        case 'server_state':
          this.callbacks.onServerState?.(message);
          break;

        case 'barge_in':
          this.callbacks.onBargeIn(message);
          break;

        case 'system':
          this.callbacks.onMessage(message);
          break;
        
        default:
          this.callbacks.onMessage(message);
      }
      
    } catch (error) {
      console.error('Error handling message:', error);
    }
  }

  /**
   * Send audio data to server
   */
  sendAudio(audioData: ArrayBuffer): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      console.log('[WS] Sending audio chunk', { bytes: audioData.byteLength });
      this.ws.send(audioData);
    }
  }

  /**
   * Send text message to server
   */
  sendText(text: string): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      const payload = {
        type: 'text',
        text: text,
        session_id: this.sessionId,
      };
      console.log('[WS] Sending text message', { ...payload });
      this.ws.send(JSON.stringify(payload));
    }
  }

  sendStop(): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      const payload = {
        type: 'command',
        command: 'stop',
        session_id: this.sessionId,
      };
      console.log('[WS] Sending stop command');
      this.ws.send(JSON.stringify(payload));
    }
  }

  /**
   * Attempt to reconnect
   */
  private attemptReconnect(): void {
    if (this.reconnectAttempts < this.maxReconnectAttempts) {
      this.reconnectAttempts++;
      const delay = Math.min(1000 * Math.pow(2, this.reconnectAttempts), 30000);
      console.log(`Reconnecting in ${delay}ms (attempt ${this.reconnectAttempts})`);
      setTimeout(() => this.connect(), delay);
    }
  }

  /**
   * Disconnect from server
   */
  disconnect(): void {
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }

  /**
   * Check if connected
   */
  isConnected(): boolean {
    return this.ws !== null && this.ws.readyState === WebSocket.OPEN;
  }

  /**
   * Get session ID
   */
  getSessionId(): string {
    return this.sessionId;
  }
}
