type WebRTCStatus = 'connecting' | 'connected' | 'failed' | 'disconnected';

export type WebRTCClientCallbacks = {
  onRemoteStream: (stream: MediaStream | null) => void;
  onStatus: (status: WebRTCStatus, info?: string) => void;
  onError: (error: Error) => void;
};

export class WebRTCClient {
  private readonly httpBaseUrl: string;
  private readonly callbacks: WebRTCClientCallbacks;
  private pc: RTCPeerConnection | null = null;
  private localStream: MediaStream | null = null;
  private remoteStream: MediaStream | null = null;
  private audioSender: RTCRtpSender | null = null;
  private iceServers: RTCIceServer[] = [];
  private negotiating = false;

  constructor(serverUrl: string, callbacks: WebRTCClientCallbacks) {
    this.httpBaseUrl = this.deriveHttpBase(serverUrl);
    this.callbacks = callbacks;
  }

  isConnected(): boolean {
    return this.pc?.connectionState === 'connected';
  }

  isConnecting(): boolean {
    return this.negotiating;
  }

  setIceServers(servers: string[] | undefined): void {
    if (!servers) {
      this.iceServers = [];
      return;
    }
    this.iceServers = servers
      .map((entry) => entry.trim())
      .filter(Boolean)
      .map((urls) => ({ urls }));
  }

  setLocalStream(stream: MediaStream | null): void {
    this.localStream = stream;
    if (this.audioSender) {
      const track = stream?.getAudioTracks()[0] ?? null;
      void this.audioSender.replaceTrack(track).catch((error) => {
        console.warn('Failed to swap WebRTC track', error);
      });
    }
  }

  async connect(sessionId: string): Promise<boolean> {
    if (this.isConnected()) {
      return true;
    }
    if (this.negotiating) {
      return false;
    }
    if (!this.localStream) {
      throw new Error('Microphone stream required for WebRTC.');
    }

    this.negotiating = true;
    this.callbacks.onStatus('connecting');

    try {
      await this.disconnect();

      const configuration: RTCConfiguration = this.iceServers.length
        ? { iceServers: this.iceServers }
        : {};
      const pc = new RTCPeerConnection(configuration);
      this.pc = pc;

      pc.onconnectionstatechange = () => {
        if (!this.pc) {
          return;
        }
        switch (this.pc.connectionState) {
          case 'connected':
            this.callbacks.onStatus('connected');
            break;
          case 'failed':
          case 'disconnected':
          case 'closed':
            this.callbacks.onStatus('disconnected');
            this.callbacks.onRemoteStream(null);
            this.remoteStream = null;
            break;
          default:
            break;
        }
      };

      pc.ontrack = (event) => {
        const [stream] = event.streams;
        this.remoteStream = stream ?? new MediaStream([event.track]);
        this.callbacks.onRemoteStream(this.remoteStream);
      };

      const track = this.localStream.getAudioTracks()[0];
      if (!track) {
        throw new Error('Unable to find audio track for WebRTC.');
      }
      this.audioSender = pc.addTrack(track, this.localStream);

      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      await this.waitForIceGatheringComplete(pc);

      const localDescription = pc.localDescription;
      if (!localDescription) {
        throw new Error('Failed to gather ICE candidates for WebRTC offer.');
      }

      const payload = {
        session_id: sessionId,
        sdp: localDescription.sdp,
        type: localDescription.type,
      };

      const response = await fetch(`${this.httpBaseUrl}/webrtc/offer`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        throw new Error(`Server rejected WebRTC offer (${response.status})`);
      }

      const answerPayload = await response.json();
      const remoteDescription: RTCSessionDescriptionInit = {
        sdp: answerPayload.sdp,
        type: answerPayload.type,
      };
      await pc.setRemoteDescription(remoteDescription);
      return true;
    } catch (error) {
      this.callbacks.onStatus('failed', (error as Error).message);
      await this.disconnect();
      this.callbacks.onError(error as Error);
      return false;
    } finally {
      this.negotiating = false;
    }
  }

  async disconnect(): Promise<void> {
    if (this.audioSender) {
      try {
        await this.audioSender.replaceTrack(null);
      } catch {
        // ignore
      }
      this.audioSender = null;
    }
    if (this.pc) {
      this.pc.ontrack = null;
      this.pc.onconnectionstatechange = null;
      this.pc.close();
      this.pc = null;
    }
    if (this.remoteStream) {
      this.callbacks.onRemoteStream(null);
      this.remoteStream = null;
    }
  }

  private async waitForIceGatheringComplete(pc: RTCPeerConnection): Promise<void> {
    if (pc.iceGatheringState === 'complete') {
      return;
    }
    await new Promise<void>((resolve) => {
      const timeout = window.setTimeout(() => {
        pc.removeEventListener('icegatheringstatechange', checkState);
        resolve();
      }, 2000);

      const checkState = () => {
        if (pc.iceGatheringState === 'complete') {
          window.clearTimeout(timeout);
          pc.removeEventListener('icegatheringstatechange', checkState);
          resolve();
        }
      };

      pc.addEventListener('icegatheringstatechange', checkState);
    });
  }

  private deriveHttpBase(url: string): string {
    const trimmed = url.replace(/\/+$/, '');
    if (trimmed.startsWith('wss://')) {
      return `https://${trimmed.slice(6)}`;
    }
    if (trimmed.startsWith('ws://')) {
      return `http://${trimmed.slice(5)}`;
    }
    return trimmed;
  }
}
