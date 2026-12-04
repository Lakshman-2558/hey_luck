# Hey Luck — Mobile Client Wi-Fi Setup Guide

Connect any Android phone (or mobile device) on the **same Wi-Fi network** to your Hey Luck PC assistant for hands-free chat, voice interaction, mobile camera vision analysis, and real-time synchronization.

---

## Prerequisites

1. **Same Wi-Fi Network**: Both your PC and your Android phone must be connected to the same Wi-Fi router/hotspot.
2. **Backend Configured for Wi-Fi**: FastAPI must listen on `0.0.0.0` (all local network interfaces).

---

## Quick Start (3 Steps)

### Step 1: Start Hey Luck Backend on your PC

Choose either mode:

**Mode A: Fast & Simple (HTTP — Default)**
```powershell
python scripts/run_backend.py --host 0.0.0.0 --port 8000
```
- **Camera**: Tapping the camera icon opens your phone's native camera app to snap a photo and sends it to Hey Luck for AI vision analysis.
- **Voice**: Tap the chat bar and use the **🎙️ microphone key on your phone keyboard** (Gboard / Samsung) to speak in any language with zero delay.

**Mode B: Full In-Browser Live Viewfinder & Mic (HTTPS)**
```powershell
python scripts/run_backend.py --host 0.0.0.0 --port 8000 --ssl
```
- Auto-generates a local self-signed TLS certificate with your Wi-Fi IP in Subject Alternative Names.
- On your phone, visit `https://<PC-WIFI-IP>:8000/mobile`, tap **Advanced** -> **Proceed to site (unsafe)**.
- Unlocks the **continuous live viewfinder directly inside the web page** and **continuous in-browser voice recognition**!

The terminal will display your detected PC Wi-Fi IPv4 address, mobile URL, and an **ASCII QR Code**:

```
==================================================================
  HEY LUCK AI ASSISTANT — WI-FI MOBILE ACCESS
==================================================================
  [STATUS] Wi-Fi Connection: ENABLED (0.0.0.0)
  [PC Wi-Fi IP] 192.168.55.103
  [PORT]        8000
  [MOBILE URL]  http://192.168.55.103:8000/mobile (or https:// with --ssl)
```

### Step 2: Open Mobile Client on your Android Phone
Choose either method:
- **Option A (Instant)**: Point your Android camera at the QR code in the PC terminal and tap the link.
- **Option B (Manual)**: Open Chrome on your phone and navigate to:
  ```
  http://<PC-WIFI-IP>:8000/mobile
  ```
  *(Example: `http://192.168.55.103:8000/mobile` or `https://192.168.55.103:8000/mobile` if using `--ssl`)*

### Step 3: Use Hey Luck on Mobile
Once the page loads, you will see **🟢 Connected**:
- **💬 Chat**: Type any query into the message box and press send.
- **🎙 Voice**:
  - *Option 1 (Fastest & Most Accurate)*: Tap into the chat box, tap the **🎙️ microphone button on your phone keyboard** (Gboard / Samsung), and speak. Android's native speech recognition transcribes your words instantly in any language.
  - *Option 2*: Tap Hey Luck's 🎙️ mic button and select **"Record Audio Clip"** to record a voice message.
  - *Option 3 (HTTPS)*: If connected via `https://`, tap the 🎙️ mic button for continuous live in-browser listening.
- **📷 Camera Vision**:
  - *HTTP*: Tap the 📷 camera button to snap a photo with your phone's camera. Hey Luck shows the photo preview thumbnail in chat, analyzes it with AI, and speaks the description aloud.
  - *HTTPS*: Tap the 📷 camera button to open the live in-browser viewfinder, aim at anything, and tap **"📸 Capture & Analyze"**.
- **📱 Install PWA**: In Chrome on Android, tap the three dots menu (⋮) -> **"Add to Home screen"** / **"Install app"** for a full native app experience.

---

## Wi-Fi Diagnostics & Troubleshooting

To check your connection details and test network listening anytime, run:

```powershell
python scripts/mobile_network_info.py
```

### Issue: "🔴 Backend Unreachable" on your phone
If your phone cannot load the page:

1. **Verify Wi-Fi Match**: Ensure your phone is not on cellular data (4G/5G) or guest Wi-Fi. It must be on the exact same Wi-Fi router/SSID as your PC.
2. **Verify Host Binding**: Ensure the backend was started with `--host 0.0.0.0`. If started with `127.0.0.1`, only the PC can connect.
3. **Windows Defender Firewall**: If Windows Firewall blocks inbound local traffic on port 8000, open **Administrator PowerShell** and run:
   ```powershell
   netsh advfirewall firewall add rule name="Hey Luck Mobile (Port 8000)" dir=in action=allow protocol=TCP localport=8000
   ```
4. **Test Reachability**: In your phone browser, navigate to:
   ```
   http://<PC-WIFI-IP>:8000/health
   ```
   You should see: `{"status": "ok", "service": "hey-luck-backend"}`.

---

## Security & Privacy Architecture

- **In-Memory Camera (Rule 12 & Rule 16)**: Camera frames are captured into memory, verified, sent to `VisionService`, analyzed by `AIProvider`, and immediately discarded. Raw frames are never written to disk or logged.
- **No Cloud Leakage**: Local Wi-Fi communication stays strictly inside your home network.
- **BLACKOUT Privacy Mode**: When Hey Luck is set to `BLACKOUT`, all mobile camera, microphone, and cloud AI operations are instantly blocked and disabled.
- **No Direct Shell/OS Access**: The mobile client communicates through the validated API boundary and cannot execute arbitrary terminal commands.
