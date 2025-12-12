# Quick Reference Guide

## 🚀 Quick Start

> **Prerequisite:** Install Python 3.12 and make it available as `python3.12`. All helper scripts prefer this interpreter so Kokoro TTS can be installed.

```bash
# Terminal 1 - Server
cd server
pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 8080

# Terminal 2 - Client
cd client
npm install
npm run dev
```

Open http://localhost:8000

## 📁 File Guide

### Need to modify...

**UI Layout/Styling?**  
→ `client/src/style.css` & `client/index.html`

**Audio Capture?**  
→ `client/src/audioManager.ts` (lines 20-60)

**Audio Playback?**  
→ `client/src/audioManager.ts` (lines 70-130)

**WebSocket Logic?**  
→ `client/src/websocketClient.ts`

**UI State/Messages?**  
→ `client/src/uiState.ts`

**App Coordination?**  
→ `client/src/main.ts`

**Server URL?**  
→ `./.env.local` (copied to `client/.env.local` automatically)

**Audio Settings?**  
→ `client/src/audioManager.ts` line 28

## 🎨 UI Customization

### Colors
```css
/* style.css */
.state-listening { @apply bg-red-500; }    /* Change listening color */
.state-playing { @apply bg-green-500; }    /* Change playing color */
.message-user { bg-blue-600/30; }          /* User message color */
.message-assistant { bg-purple-600/30; }   /* Assistant color */
```

### Visual States
```typescript
// uiState.ts - updateStateIndicator()
'listening' → Red pulsing
'processing' → Yellow pulsing
'playing' → Green pulsing
'idle' → Gray
```

## 🔧 Configuration

### Audio Quality
```typescript
// audioManager.ts
sampleRate: 16000,        // Match server
echoCancellation: true,   // Remove echo
noiseSuppression: true,   // Reduce noise
autoGainControl: true     // Normalize volume
```

### Reconnection
```typescript
// websocketClient.ts
maxReconnectAttempts: 5   // Change retry limit
```

## 🐛 Common Issues

**Microphone not working?**
- Check browser permissions
- Requires HTTPS in production
- Check console for errors

**WebSocket won't connect?**
- Verify server is running on port 8080
- Check `./.env.local` has correct URL
- Look for CORS errors in console

**Audio choppy/distorted?**
- Check sample rate matches server (16kHz)
- Verify network bandwidth
- Check browser Audio API support

**CSS not working?**
- Run `npm install` to get Tailwind
- Restart dev server after .env changes
- Check PostCSS is processing correctly

## 📊 Module Sizes

```
main.ts              230 lines  (App orchestrator)
uiState.ts          180 lines  (UI management)
websocketClient.ts   150 lines  (Network)
audioManager.ts      140 lines  (Audio I/O)
style.css           195 lines  (Styles)
utils.ts             15 lines  (Helpers)
types.ts             25 lines  (Types)
```

**Total: ~940 lines of code**

## 🎯 Adding Features

### Add a new message type:
1. Define type in `types.ts`
2. Handle in `websocketClient.ts` → `handleMessage()`
3. Update UI in `uiState.ts` → `addMessage()`

### Add a new UI state:
1. Add to `AppState` type in `uiState.ts`
2. Update `updateStateIndicator()`
3. Add CSS in `style.css`

### Modify audio format:
1. Change sample rate in `audioManager.ts` line 28
2. Update conversion logic in `onaudioprocess` handler
3. Ensure server expects same format

## 📝 Code Patterns

### Adding event listeners:
```typescript
// main.ts → setupEventListeners()
const btn = document.getElementById('my-btn');
btn?.addEventListener('click', () => this.myHandler());
```

### Updating UI state:
```typescript
// Use uiState methods
this.uiState.setState('listening');
this.uiState.addMessage('user', 'Hello!');
this.uiState.showError('Something went wrong');
```

### Sending to server:
```typescript
// Text
this.wsClient.sendText('Hello');

// Audio
this.wsClient.sendAudio(arrayBuffer);
```

## 🔍 Debugging

### Enable verbose logging:
```typescript
// websocketClient.ts - uncomment console.log statements
// audioManager.ts - add console.log in onaudioprocess
```

### Check WebSocket messages:
Browser DevTools → Network → WS → Messages tab

### Monitor audio levels:
```typescript
// audioManager.ts → onaudioprocess
console.log('Audio level:', Math.max(...inputData));
```

## 📦 Dependencies

```json
"vite": "^5.0.10"              // Build tool
"typescript": "^5.3.3"         // Type safety
"tailwindcss": "^3.4.0"        // Styling
"socket.io-client": "^4.6.0"   // Not used (WebSocket native)
```

Note: socket.io-client is listed but not used. Native WebSocket API is used instead.

## 🚢 Deployment

### Build for production:
```bash
cd client
npm run build
# Output in dist/
```

### Serve production build:
```bash
npm run preview
# Or use any static file server
```

### Environment variables:
Production `.env.production`:
```env
VITE_SERVER_URL=wss://your-domain.com
```
