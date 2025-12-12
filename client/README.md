# Voice Conversation Client

A beautiful, glassmorphic voice conversation interface built with TypeScript, Vite, and Tailwind CSS.

## Features

- **Dual Input Modes**: Switch between text and voice input seamlessly
- **Real-time Audio Streaming**: Captures and streams audio to the server using WebSocket
- **Audio Playback Queue**: Manages server audio responses with automatic playback
- **Visual Feedback**: Clear state indicators for listening, processing, and playing states
- **Glassmorphic Design**: Modern, dark mode UI with floating elements
- **Mobile Friendly**: Responsive design that works on all devices
- **Session Management**: Unique UUID-based session tracking

## Architecture

The client is organized into small, modular TypeScript files:

```
┌─────────────┐
│   main.ts   │  ← Orchestrator
└──────┬──────┘
       │
   ┌───┴────────────────┬────────────────┐
   │                    │                │
┌──▼───────────┐  ┌────▼─────┐  ┌───────▼──────┐
│ audioManager │  │ wsClient │  │   uiState    │
└──────────────┘  └──────────┘  └──────────────┘
   Audio I/O        Network       DOM & State
```

- **`main.ts`** (230 lines): Application entry point and orchestrator
- **`audioManager.ts`** (140 lines): Handles microphone input and audio playback
- **`websocketClient.ts`** (150 lines): Manages server communication
- **`uiState.ts`** (190 lines): Controls UI state and DOM updates
- **`utils.ts`** (15 lines): Helper functions (UUID generation, formatting)
- **`types.ts`** (30 lines): TypeScript type definitions

## Setup

1. **Install dependencies**:
   ```bash
   cd client
   npm install
   ```

2. **Configure environment**:
   From the repository root, copy `.env.local.example` to `.env.local` and adjust values (e.g. `VITE_SERVER_URL=ws://localhost:8080`). The root helper scripts automatically mirror the file into `client/.env.local` when required.

3. **Start development server**:
   ```bash
   npm run dev
   ```
   
   The app will be available at `http://localhost:8000`

## Building for Production

```bash
npm run build
npm run preview
```

## Usage

### Text Mode
1. Click the "Text" button
2. Type your message in the input field
3. Press Enter or click Send

### Voice Mode
1. Click the "Voice" button
2. Allow microphone access when prompted
3. Speak naturally - the app will stream audio to the server
4. Visual indicator shows when listening, processing, or playing responses

## State Indicators

- **Gray**: Idle/Ready
- **Red (pulsing)**: Listening for voice input
- **Yellow (pulsing)**: Processing on server
- **Green (pulsing)**: Playing audio response

## Technical Details

- **Sample Rate**: 16kHz (matches server requirements)
- **Audio Format**: PCM16 (Int16 array)
- **WebSocket Protocol**: Binary for audio, JSON for messages
- **Session Management**: UUID-based session ID sent in WebSocket URL
- **Auto-reconnect**: Exponential backoff up to 5 attempts
- **Silence Suppression**: RMS-based energy check skips near-silent microphone chunks (while sending brief keepalives every ~1.2s) to avoid wasting bandwidth on quiet periods

### Audio Transport Modes

Set `VITE_AUDIO_TRANSPORT` in `.env.local` to choose how the browser streams microphone audio:

- `websocket` *(default)* – current behavior; audio is captured via `AudioContext`, compressed to PCM16, and streamed over the control WebSocket.
- `webrtc` – once the server advertises WebRTC availability, the client negotiates a PeerConnection for audio in/out, unlocking browser-native echo cancellation and Opus compression. Control messages still flow over WebSocket.
- `auto` – attempt WebRTC when the server exposes ICE servers, otherwise fall back to WebSocket.

The app automatically falls back to the legacy WebSocket path if WebRTC negotiation fails.

## Browser Compatibility

Requires modern browsers with support for:
- WebSocket API
- Web Audio API
- MediaDevices.getUserMedia
- ES2020+ features
