/**
 * UIState: Manages application state and UI updates
 */

import { formatTimestamp } from './utils';

export type MessageType = 'user' | 'assistant' | 'system';
export type InputMode = 'text' | 'voice';
export type AppState = 'idle' | 'listening' | 'processing' | 'playing';

export interface Message {
  id: string;
  type: MessageType;
  content: string;
  timestamp: string;
}

export class UIState {
  private state: AppState = 'idle';
  private inputMode: InputMode = 'text';
  private messages: Message[] = [];
  private customStatusText: string | null = null;
  
  // DOM elements
  private stateIndicator: HTMLElement | null = null;
  private messagesContainer: HTMLElement | null = null;
  private inputField: HTMLInputElement | null = null;
  private voiceButton: HTMLButtonElement | null = null;
  private textButton: HTMLButtonElement | null = null;
  private sendButton: HTMLButtonElement | null = null;
  private statusText: HTMLElement | null = null;
  private speakerButton: HTMLButtonElement | null = null;

  constructor() {
    this.bindElements();
  }

  /**
   * Bind DOM elements
   */
  private bindElements(): void {
    this.stateIndicator = document.getElementById('state-indicator');
    this.messagesContainer = document.getElementById('messages');
    this.inputField = document.getElementById('input-field') as HTMLInputElement;
    this.voiceButton = document.getElementById('voice-btn') as HTMLButtonElement;
    this.textButton = document.getElementById('text-btn') as HTMLButtonElement;
    this.sendButton = document.getElementById('send-btn') as HTMLButtonElement;
    this.statusText = document.getElementById('status-text');
    this.speakerButton = document.getElementById('speaker-btn') as HTMLButtonElement;
  }

  /**
   * Set application state and update UI
   */
  setState(newState: AppState): void {
    this.state = newState;
    this.customStatusText = null;
    this.updateStateIndicator();
  }

  /**
   * Get current state
   */
  getState(): AppState {
    return this.state;
  }

  /**
   * Set input mode
   */
  setInputMode(mode: InputMode): void {
    this.inputMode = mode;
    this.updateInputMode();
  }

  /**
   * Get input mode
   */
  getInputMode(): InputMode {
    return this.inputMode;
  }

  /**
   * Update state indicator
   */
  private updateStateIndicator(): void {
    if (!this.stateIndicator || !this.statusText) return;

    // Remove all state classes
    this.stateIndicator.className = 'state-indicator';
    
    switch (this.state) {
      case 'idle':
        this.stateIndicator.classList.add('state-idle');
        this.statusText.textContent = this.customStatusText || 'Ready';
        break;
      case 'listening':
        this.stateIndicator.classList.add('state-listening');
        this.statusText.textContent = this.customStatusText || 'Listening...';
        break;
      case 'processing':
        this.stateIndicator.classList.add('state-processing');
        this.statusText.textContent = this.customStatusText || 'Processing...';
        break;
      case 'playing':
        this.stateIndicator.classList.add('state-playing');
        this.statusText.textContent = this.customStatusText || 'Playing response';
        break;
    }
  }

  /**
   * Update input mode UI
   */
  private updateInputMode(): void {
    if (!this.voiceButton || !this.textButton || !this.inputField || !this.sendButton) return;

    if (this.inputMode === 'voice') {
      this.voiceButton.classList.add('active');
      this.textButton.classList.remove('active');
      this.inputField.disabled = true;
      this.sendButton.disabled = true;
      this.inputField.placeholder = 'Voice mode active';
    } else {
      this.voiceButton.classList.remove('active');
      this.textButton.classList.add('active');
      this.inputField.disabled = false;
      this.sendButton.disabled = false;
      this.inputField.placeholder = 'Type your message...';
    }
  }

  /**
   * Add message to chat
   */
  addMessage(type: MessageType, content: string): void {
    const message: Message = {
      id: crypto.randomUUID(),
      type,
      content,
      timestamp: formatTimestamp(),
    };
    
    this.messages.push(message);
    this.renderMessage(message);
    this.scrollToBottom();
  }

  /**
   * Render a single message
   */
  private renderMessage(message: Message): void {
    if (!this.messagesContainer) return;

    const messageEl = document.createElement('div');
    messageEl.className = `message message-${message.type}`;
    messageEl.dataset.id = message.id;
    
    const contentEl = document.createElement('div');
    contentEl.className = 'message-content';
    contentEl.textContent = message.content;
    
    const timeEl = document.createElement('div');
    timeEl.className = 'message-time';
    timeEl.textContent = message.timestamp;
    
    messageEl.appendChild(contentEl);
    messageEl.appendChild(timeEl);
    
    this.messagesContainer.appendChild(messageEl);
  }

  /**
   * Scroll messages to bottom
   */
  private scrollToBottom(): void {
    if (this.messagesContainer) {
      this.messagesContainer.scrollTop = this.messagesContainer.scrollHeight;
    }
  }

  /**
   * Clear input field
   */
  clearInput(): void {
    if (this.inputField) {
      this.inputField.value = '';
    }
  }

  /**
   * Get input value
   */
  getInputValue(): string {
    return this.inputField?.value || '';
  }

  /**
   * Set connection status
   */
  setConnected(connected: boolean): void {
    if (!connected) {
      this.addMessage('system', 'Disconnected from server');
    }
  }

  /**
   * Show error message
   */
  showError(error: string): void {
    this.addMessage('system', `Error: ${error}`);
  }

  setStatusMessage(message: string): void {
    this.customStatusText = message;
    if (this.statusText) {
      this.statusText.textContent = message;
    }
  }

  setSpeakerEnabled(enabled: boolean): void {
    if (!this.speakerButton) return;
    this.speakerButton.classList.toggle('active', enabled);
    this.speakerButton.setAttribute('aria-pressed', enabled ? 'true' : 'false');
    this.speakerButton.title = enabled ? 'Speaker on' : 'Speaker muted';
    const label = this.speakerButton.querySelector('span');
    if (label) {
      label.textContent = enabled ? 'Speaker' : 'Muted';
    }
  }
}
