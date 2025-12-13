/**
 * Main application entry point
 */

import { AudioManager } from './audioManager';
import { WebRTCClient } from './webrtcClient';
import { WebSocketClient } from './websocketClient';
import { UIState } from './uiState';
import { generateUUID } from './utils';
import type { ServerStateMessage, TTSStatusMessage } from './types';

class VoiceConversationApp {
  private audioManager: AudioManager;
  private wsClient: WebSocketClient;
  private webrtcClient: WebRTCClient | null = null;
  private uiState: UIState;
  private sessionId: string;
  private serverUrl: string;
  private isRecording = false;
  private isStartingRecording = false;
  private recordingGeneration = 0;
  private ttsEnabled = true;
  private speakerEnabled = true;
  private lastVoiceSummary?: string;
  private lastLLMSummary?: string;
  private audioTransportPreference: 'websocket' | 'webrtc' | 'auto';
  private activeAudioTransport: 'websocket' | 'webrtc' = 'websocket';
  private latestAudioConfig?: ServerStateMessage['audio'];
  private pendingMediaStream: MediaStream | null = null;
  private suppressAutoResume = false;

  constructor() {
    // Generate unique session ID
    this.sessionId = generateUUID();

    const pref = (import.meta.env.VITE_AUDIO_TRANSPORT || 'websocket').toLowerCase();
    this.audioTransportPreference = pref === 'webrtc'
      ? 'webrtc'
      : pref === 'auto'
        ? 'auto'
        : 'websocket';
    
    // Initialize UI state
    this.uiState = new UIState();
    
    // Initialize audio manager
    this.audioManager = new AudioManager({
      onAudioData: (data) => this.handleAudioData(data),
      onError: (error) => this.handleError(error),
      onStreamAvailable: (stream) => this.handleLocalStreamAvailable(stream),
    });
    this.audioManager.setPlaybackEnabled(this.speakerEnabled);

    // Setup playback state callback
    this.audioManager.onPlaybackStateChange((isPlaying) => {
      if (isPlaying) {
        this.uiState.setState('playing');
        // Stop recording while playing
        if (this.isRecording) {
          this.stopRecording();
        }
      } else {
        this.uiState.setState('idle');
        if (this.suppressAutoResume) {
          this.suppressAutoResume = false;
          return;
        }
        if (this.uiState.getInputMode() === 'voice' && !this.isRecording) {
          void this.startRecording();
        }
      }
    });

    // Get server URL from environment
    this.serverUrl = import.meta.env.VITE_SERVER_URL || 'ws://localhost:8080';
    const serverUrl = this.serverUrl;

    if (this.audioTransportPreference !== 'websocket') {
      this.webrtcClient = new WebRTCClient(serverUrl, {
        onRemoteStream: (stream) => this.audioManager.setRemoteStream(stream),
        onStatus: (status, info) => this.handleWebRTCStatus(status, info),
        onError: (error) => this.handleWebRTCError(error),
      });
    }

    // Initialize WebSocket client
    this.wsClient = new WebSocketClient(serverUrl, this.sessionId, {
      onSessionCreated: (sessionId) => this.handleSessionCreated(sessionId),
      onUtterance: (data) => this.handleUtterance(data),
      onTranscription: (data) => this.handleTranscription(data),
      onLLMResponse: (data) => this.handleLLMResponse(data),
      onLLMStatus: (data) => this.handleLLMStatus(data),
      onTTSStatus: (data) => this.handleTTSStatus(data as TTSStatusMessage),
      onServerState: (data) => this.handleServerState(data as ServerStateMessage),
      onAudioResponse: (blob) => this.handleAudioResponse(blob),
      onBargeIn: (data) => this.handleBargeIn(data),
      onMessage: (message) => this.handleMessage(message),
      onError: (error) => this.handleError(error),
      onConnected: () => this.handleConnected(),
      onDisconnected: () => this.handleDisconnected(),
    });

    // Initialize app
    this.init();
  }

  /**
   * Initialize application
   */
  private init(): void {
    // Connect to server
    this.wsClient.connect();
    
    // Setup event listeners
    this.setupEventListeners();
    
    // Add welcome message
    this.uiState.addMessage('system', 'Welcome! Tap voice to speak or just start typing.');
    this.uiState.setSpeakerEnabled(this.speakerEnabled);
  }

  /**
   * Setup DOM event listeners
   */
  private setupEventListeners(): void {
    // Voice mode toggle
    const voiceBtn = document.getElementById('voice-btn');
    voiceBtn?.addEventListener('click', () => {
      void this.toggleVoiceMode();
    });

    const speakerBtn = document.getElementById('speaker-btn');
    speakerBtn?.addEventListener('click', () => {
      void this.toggleSpeaker();
    });

    const stopBtn = document.getElementById('stop-btn');
    stopBtn?.addEventListener('click', () => this.stopInteraction());

    // Input form submission
    const form = document.getElementById('input-form');
    form?.addEventListener('submit', (e) => {
      e.preventDefault();
      this.handleTextSubmit();
    });

    // Enter key in input field
    const inputField = document.getElementById('input-field') as HTMLInputElement;
    inputField?.addEventListener('keypress', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        this.handleTextSubmit();
      }
    });
  }

  /**
   * Switch to voice mode
   */
  private async toggleVoiceMode(): Promise<void> {
    if (this.uiState.getInputMode() === 'voice') {
      this.switchToTextMode();
      return;
    }

    await this.switchToVoiceMode();
  }

  /**
   * Switch to voice mode
   */
  private async switchToVoiceMode(): Promise<void> {
    if (this.uiState.getInputMode() === 'voice') return;

    this.uiState.setInputMode('voice');
    await this.startRecording();
  }

  /**
   * Switch to text mode
   */
  private switchToTextMode(): void {
    if (this.uiState.getInputMode() === 'text') return;

    this.uiState.setInputMode('text');
    this.stopRecording();
  }

  /**
   * Start recording audio
   */
  private async startRecording(): Promise<void> {
    if (this.isRecording || this.isStartingRecording) {
      return;
    }

    // Don't start if already playing
    if (this.audioManager.isPlayingAudio()) {
      this.cancelPlaybackWithoutAutoResume();
    }

    const startGeneration = ++this.recordingGeneration;
    this.isStartingRecording = true;

    try {
      this.cancelPlaybackWithoutAutoResume();
      await this.audioManager.startRecording();
      if (startGeneration !== this.recordingGeneration) {
        return;
      }

      this.isRecording = true;
      this.uiState.setState('listening');
      this.uiState.addMessage('system', 'Microphone activated. Speak now...');
    } catch (error) {
      this.handleError(error as Error);
      // Fall back to text mode
      this.switchToTextMode();
    } finally {
      this.isStartingRecording = false;
    }
  }

  /**
   * Stop recording audio
   */
  private stopRecording(): void {
    if (!this.isRecording && !this.isStartingRecording) {
      return;
    }
    
    this.recordingGeneration++;
    this.audioManager.stopRecording();
    this.isRecording = false;
    this.isStartingRecording = false;
    this.uiState.setState('idle');
  }

  /**
   * Handle audio data from microphone
   */
  private handleAudioData(data: ArrayBuffer): void {
    if (this.activeAudioTransport !== 'websocket') {
      return;
    }
    if (this.wsClient.isConnected() && this.isRecording) {
      this.wsClient.sendAudio(data);
    }
  }

  /**
   * Handle text input submission
   */
  private handleTextSubmit(): void {
    const text = this.uiState.getInputValue().trim();
    if (!text) return;

      this.cancelPlaybackWithoutAutoResume();
    // Add user message to UI
    this.uiState.addMessage('user', text);
    
    // Send to server
    this.wsClient.sendText(text);
    
    // Clear input
    this.uiState.clearInput();
    
    // Update state
    this.uiState.setState('processing');
  }

  /**
   * Handle session created
   */
  private handleSessionCreated(sessionId: string): void {
    this.sessionId = sessionId;
    const sessionEl = document.getElementById('session-id');
    if (sessionEl) {
      sessionEl.textContent = `Session: ${sessionId.substring(0, 8)}...`;
    }
  }
  /**
   * Handle utterance detected
   */
  private handleUtterance(data: any): void {
    this.cancelPlaybackWithoutAutoResume();
    const message = `Utterance detected: ${data.duration_seconds.toFixed(2)}s`;
    this.uiState.addMessage('system', message);
    this.uiState.setState('processing');
  }
  /**
   * Handle transcription from server
   */
  private handleTranscription(data: any): void {
    // Add transcribed text as user message (what they said)
    this.uiState.addMessage('user', data.text);
    this.uiState.setStatusMessage('Parsing your speech...');
  }

  /**
   * Handle LLM response from server
   */
  private handleLLMResponse(data: any): void {
    // Add LLM response as assistant message
    this.uiState.addMessage('assistant', data.text);
    this.uiState.setState('idle');
  }

  /**
   * Handle LLM status updates (e.g., thinking)
   */
  private handleLLMStatus(data: any): void {
    switch (data.status) {
      case 'loading': {
        this.uiState.setState('processing');
        const message = data.message || 'Loading assistant model...';
        this.uiState.setStatusMessage(message);
        this.uiState.addMessage('system', message);
        break;
      }
      case 'thinking': {
        this.uiState.setState('processing');
        const message = data.message || 'Assistant is thinking...';
        this.uiState.setStatusMessage(message);
        this.uiState.addMessage('system', message);
        break;
      }
      case 'speaking': {
        this.uiState.setState('processing');
        const message = data.message || 'Generating spoken response...';
        this.uiState.setStatusMessage(message);
        break;
      }
      case 'ready': {
        this.uiState.setState('idle');
        const message = data.message || 'Assistant is ready.';
        this.uiState.setStatusMessage(message);
        this.uiState.addMessage('system', message);
        break;
      }
      case 'complete': {
        this.uiState.setStatusMessage('Response ready');
        break;
      }
      case 'cancelled': {
        const message = data.message || 'Assistant response interrupted.';
        this.uiState.setStatusMessage(message);
        this.uiState.addMessage('system', message);
        break;
      }
      default:
        break;
    }
  }

  /**
   * Handle TTS status updates
   */
  private handleTTSStatus(data: TTSStatusMessage): void {
    this.ttsEnabled = data.enabled;
    const message = data.enabled
    ? 'Voice playback is enabled.'
    : 'Voice playback is currently disabled on the server.';
    this.uiState.addMessage('system', message);
    if (!data.enabled) {
    this.uiState.setStatusMessage('Assistant will reply with text only.');
    }
  }

  /**
   * Handle server state snapshot (e.g., voice/LLM configuration)
   */
  private handleServerState(data: ServerStateMessage): void {
    if (data.tts) {
      if (typeof data.tts.enabled === 'boolean') {
        this.ttsEnabled = data.tts.enabled;
      }

      const backend = data.tts.backend ?? 'unknown backend';
      const voice = data.tts.voice ?? 'default voice';
      const langSuffix = data.tts.language ? ` (${data.tts.language})` : '';
      const voiceSummary = `Server voice: ${voice}${langSuffix} via ${backend}`;

      if (voiceSummary !== this.lastVoiceSummary) {
        this.lastVoiceSummary = voiceSummary;
        this.uiState.addMessage('system', voiceSummary);
      }
    }

    if (data.llm) {
      const backend = data.llm.backend ?? 'unknown backend';
      const readiness = data.llm.ready ? 'ready' : 'initializing';
      const llmSummary = data.llm.model_id
        ? `Assistant model: ${data.llm.model_id} (${backend}, ${readiness})`
        : `Assistant backend: ${backend} (${readiness})`;

      if (llmSummary !== this.lastLLMSummary) {
        this.lastLLMSummary = llmSummary;
        this.uiState.addMessage('system', llmSummary);
      }
    }

    if (data.audio) {
      this.latestAudioConfig = data.audio;
      if (data.audio.active_transport === 'webrtc' && this.activeAudioTransport !== 'webrtc') {
        this.activeAudioTransport = 'webrtc';
      }
      void this.tryEstablishWebRTC();
    }
  }

  private handleLocalStreamAvailable(stream: MediaStream | null): void {
    this.pendingMediaStream = stream;
    this.webrtcClient?.setLocalStream(stream);
    if (stream) {
      void this.tryEstablishWebRTC();
    }
  }

  private shouldAttemptWebRTC(): boolean {
    if (!this.webrtcClient) {
      return false;
    }
    if (this.audioTransportPreference === 'webrtc') {
      return true;
    }
    if (this.audioTransportPreference === 'auto') {
      return Boolean(this.latestAudioConfig?.webrtc?.available);
    }
    return false;
  }

  private async tryEstablishWebRTC(): Promise<void> {
    if (!this.shouldAttemptWebRTC()) {
      return;
    }
    if (!this.pendingMediaStream || !this.webrtcClient) {
      return;
    }
    if (!this.latestAudioConfig?.webrtc?.available) {
      return;
    }
    if (this.webrtcClient.isConnected() || this.webrtcClient.isConnecting()) {
      return;
    }
    this.webrtcClient.setIceServers(this.latestAudioConfig.webrtc?.ice_servers || []);
    try {
      const connected = await this.webrtcClient.connect(this.sessionId);
      if (connected) {
        this.activeAudioTransport = 'webrtc';
      }
    } catch (error) {
      this.handleWebRTCError(error as Error);
    }
  }

  private handleWebRTCStatus(status: 'connecting' | 'connected' | 'failed' | 'disconnected', info?: string): void {
    switch (status) {
      case 'connecting':
        this.uiState.addMessage('system', 'Negotiating WebRTC audio path...');
        break;
      case 'connected':
        this.activeAudioTransport = 'webrtc';
        this.uiState.addMessage('system', 'WebRTC audio path established.');
        break;
      case 'failed':
        this.activeAudioTransport = 'websocket';
        if (info) {
          this.uiState.addMessage('system', `WebRTC negotiation failed: ${info}`);
        } else {
          this.uiState.addMessage('system', 'WebRTC negotiation failed. Falling back to WebSocket audio.');
        }
        break;
      case 'disconnected':
        this.activeAudioTransport = 'websocket';
        this.uiState.addMessage('system', 'WebRTC connection closed. Using WebSocket audio.');
        break;
      default:
        break;
    }
  }

  private handleWebRTCError(error: Error): void {
    console.warn('WebRTC error', error);
    this.uiState.addMessage('system', `WebRTC error: ${error.message}`);
  }

  /**
   * Handle barge-in notifications from server
   */
  private handleBargeIn(data: any): void {
    this.cancelPlaybackWithoutAutoResume();
    const message = data.reason === 'text'
      ? 'Interrupting to handle new text input.'
      : 'Interrupting previous response for new speech.';
    this.uiState.addMessage('system', message);
    this.uiState.setStatusMessage('Processing new request...');
    this.uiState.setState('processing');
  }

  /**
   * Handle audio response from server
   */
  private handleAudioResponse(audioBlob: Blob): void {
    if(this.ttsEnabled && this.speakerEnabled) {
        this.audioManager.queueAudio(audioBlob);
    }
  }

  /**
   * Handle generic message from server
   */
  private handleMessage(message: any): void {
    if (message.type === 'system') {
      const body = message.message || message.text;
      if (body) {
        this.uiState.addMessage('system', body);
      }
      return;
    }

    if (message.text) {
      this.uiState.addMessage('assistant', message.text);
      this.uiState.setState('idle');
    } else {
      console.log('Received message:', message);
    }
  }

  /**
   * Handle connection established
   */
  private handleConnected(): void {
    this.uiState.setConnected(true);
    this.uiState.addMessage('system', 'Connected to server');
  }

  /**
   * Handle connection lost
   */
  private handleDisconnected(): void {
    this.uiState.setConnected(false);
    this.stopRecording();
    void this.webrtcClient?.disconnect();
    this.audioManager.setRemoteStream(null);
    this.activeAudioTransport = 'websocket';
  }

  /**
   * Handle errors
   */
  private handleError(error: Error): void {
    console.error('Error:', error);
    this.uiState.showError(error.message);
    this.uiState.setState('idle');
  }

  private async toggleSpeaker(): Promise<void> {
    this.speakerEnabled = !this.speakerEnabled;
    this.audioManager.setPlaybackEnabled(this.speakerEnabled);
    this.uiState.setSpeakerEnabled(this.speakerEnabled);

    if (this.speakerEnabled) {
      this.uiState.addMessage('system', 'Speaker enabled.');
      try {
        await this.audioManager.playActivationTone();
      } catch (error) {
        console.warn('Unable to play activation tone', error);
      }
    } else {
      this.uiState.addMessage('system', 'Speaker muted.');
    }
  }

  private stopInteraction(): void {
    this.cancelPlaybackWithoutAutoResume();
    this.switchToTextMode();
    if (this.wsClient.isConnected()) {
      this.wsClient.sendStop();
    }
    this.uiState.addMessage('system', 'Stop requested.');
    this.uiState.setStatusMessage('Stopped.');
    this.uiState.setState('idle');
  }

  private cancelPlaybackWithoutAutoResume(): void {
    this.suppressAutoResume = true;
    this.audioManager.cancelPlayback();
  }
}
// Initialize app when DOM is ready
document.addEventListener('DOMContentLoaded', () => {
  new VoiceConversationApp();
});
