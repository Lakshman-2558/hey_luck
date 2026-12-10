# Hey Luck — Deployment & Operations Guide

This guide covers how to deploy and run **Hey Luck** reliably on Windows (desktop + local FastAPI backend + LAN mobile PWA), based on the current architecture after Tasks 1.1, 1.2, and 1.3.

---

## 1. Prerequisites

- **OS**: Windows 10/11 (primary desktop + automation target). Linux/macOS can run the FastAPI backend + mobile PWA without Windows-only desktop automation (`pywin32` is gated via `sys_platform == "win32"` in `requirements.txt`).
- **Python**: `3.11` or `3.12` (current verified environment: Python `3.12.1`).
- **Optional Local LLM**: [Ollama](https://ollama.com/) if running `AI_MODE=local`, `local_only`, or offline fallback (`llama3.2:latest` by default).
- **Network**: PC and mobile device must share the same Wi-Fi/LAN for mobile PWA access.

---

## 2. Environment Setup & Dependency Installation

From the project root (`d:\Hey Luck`):

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install runtime dependencies
pip install --upgrade pip
pip install -r requirements.txt
```

> **Windows PyAudio note:** If `PyAudio` fails to compile from source, install a matching prebuilt wheel for your Python version before re-running `pip install -r requirements.txt`.

Verify core imports without launching the UI:

```powershell
python -c "import backend.main, scripts.run_backend, frontend.ui.main_window; print('IMPORTS_OK')"
```

---

## 3. Configuration (`.env`)

Copy `.env.example` to `.env` (never commit `.env` to Git):

```powershell
Copy-Item .env.example .env
```

Key settings read by `Settings` in [config.py](file:///d:/Hey%20Luck/backend/core/config.py):

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` / `CLOUD_API_KEY` | `""` | Google Gemini API key (cloud AI, multimodal vision & audio transcription) |
| `GEMINI_MODEL` / `CLOUD_MODEL` | `gemini-3.5-flash-lite` | Primary Gemini model |
| `AI_MODE` | `auto` | `auto` \| `local` \| `cloud` \| `local_only` \| `cloud_only` |
| `LOCAL_BASE_URL` | `http://127.0.0.1:11434` | Ollama REST endpoint |
| `LOCAL_MODEL` | `llama3.2:latest` | Ollama model (use a tool-capable model if relying on local tool calls) |
| `HEY_LUCK_HOST` / `API_HOST` | `127.0.0.1` | Use `127.0.0.1` for local-only, `0.0.0.0` for LAN/mobile access |
| `HEY_LUCK_PORT` / `API_PORT` | `8000` | Backend HTTP/HTTPS port |
| `HEY_LUCK_SSL` | `false` | Enable HTTPS by default without passing `--ssl` |
| `SSL_DIR` | `data/ssl` | Storage folder for auto-generated `cert.pem` / `key.pem` |
| `SSL_CERTFILE` / `SSL_KEYFILE` | `""` | Optional custom PEM certificate & private key paths |
| `STT_LANGUAGE` | `auto` | `auto` \| `te-IN` \| `en-IN` \| `hi-IN` \| `ta-IN` |
| `TTS_ENGINE` | `edge` | `edge` (free neural voices) \| `pyttsx3` (offline) \| `elevenlabs` |
| `TTS_VOICE` | `te-IN-ShrutiNeural` | Default fallback Edge voice (`te-IN-ShrutiNeural` handles Roman Telugu + English) |
| `PRIVACY_MODE` | `NORMAL` | `NORMAL` \| `PRIVATE` \| `BLACKOUT` |
| `DEVICE_AUTH_REQUIRED_FOR_HIGH_RISK` | `false` | Require PIN/auth on high-risk actions |
| `DEVICE_AUTH_PIN_HASH` | `""` | Pre-hashed `salt_hex:hash_hex` PIN for device pairing & exiting `BLACKOUT` |
| `RATE_LIMIT_ENABLED` | `true` | Built-in sliding-window rate limiter on auth, chat, mobile, WS |

> **Language Behavior:** Whenever Hey Luck replies in Telugu, it outputs **Roman Telugu** (e.g., `"Nenu mee request ni process chestunnanu. Konchem time ivvandi."`) by default across Gemini, Ollama, streaming, fast-path, and mobile, switching to Telugu script only when explicitly requested.

---

## 4. Deployment Modes

### Mode A — Local Desktop Only (PC Only)

1. Keep `HEY_LUCK_HOST=127.0.0.1` and `API_BASE_URL=http://127.0.0.1:8000`.
2. Start the FastAPI backend in Terminal 1:
   ```powershell
   .\.venv\Scripts\python.exe scripts\run_backend.py --host 127.0.0.1 --port 8000
   ```
3. Start the CustomTkinter desktop client in Terminal 2:
   ```powershell
   .\.venv\Scripts\python.exe scripts\run_frontend.py
   ```
   *(Desktop `APIClient` automatically authenticates against loopback backends using the local bootstrap secret at `data/auth/local_api.key`.)*

---

### Mode B — PC + LAN Mobile PWA (Recommended for Phone + Laptop)

#### Option 1: LAN HTTP (Quickest)
```powershell
.\.venv\Scripts\python.exe scripts\run_backend.py --host 0.0.0.0 --port 8000
```
- Uses native phone keyboard voice input and native phone camera capture fallback.

#### Option 2: LAN HTTPS with `--ssl` (Unlocks Live In-Browser Camera & Continuous Mic)
```powershell
.\.venv\Scripts\python.exe scripts\run_backend.py --host 0.0.0.0 --port 8000 --ssl
```
What happens automatically:
- Auto-generates & validates a 2048-bit self-signed TLS pair at `data/ssl/cert.pem` and `data/ssl/key.pem` containing `localhost`, `127.0.0.1`, and your PC's Wi-Fi IP(s) in SANs.
- **No silent downgrade**: if `--ssl` (or `HEY_LUCK_SSL=true`) is active and certificates fail validation or generation, startup aborts with exit code `1` instead of silently serving plain HTTP.
- If using your own CA/mkcert certificate, set `SSL_CERTFILE` and `SSL_KEYFILE` in `.env`.

#### Pairing Your Phone
1. On startup, the backend terminal prints your mobile URL, one-time pairing code (`?pair=...`), and ASCII QR code.
2. Open the printed URL on your phone browser (`https://<PC-WIFI-IP>:8000/mobile?pair=<CODE>`).
3. If using self-signed HTTPS, Chrome shows a local warning: tap **Advanced** → **Proceed to site (unsafe)** so camera/mic permissions unlock cleanly.
4. The mobile PWA exchanges the single-use pairing code at `POST /api/v1/auth/pair` for a signed `hlk.` Bearer token and connects over authenticated WebSocket `/api/v1/stream` (`Sec-WebSocket-Protocol: hey-luck-v1, bearer.<token>`).
5. You can also launch the desktop client alongside the LAN backend:
   ```powershell
   .\.venv\Scripts\python.exe scripts\run_frontend.py
   ```

---

## 5. Windows Firewall Rule (If Mobile Cannot Reach Backend)

Run once in an **Administrator PowerShell**:

```powershell
netsh advfirewall firewall add rule name="Hey Luck Mobile (Port 8000)" dir=in action=allow protocol=TCP localport=8000
```

Diagnose Wi-Fi IP binding and local sockets anytime with:

```powershell
.\.venv\Scripts\python.exe scripts\mobile_network_info.py
```

---

## 6. Post-Deploy Verification & Smoke Checks

1. **Public Health Check (no auth required):**
   ```powershell
   curl.exe -k https://127.0.0.1:8000/health
   # Expected: {"status":"ok","service":"hey-luck-backend"}
   ```
2. **Verify Authentication Enforcement (unauthenticated protected routes must return `401`):**
   ```powershell
   curl.exe -i http://127.0.0.1:8000/api/v1/platform/status
   # Expected: HTTP/1.1 401 Unauthorized
   ```
3. **Run Automated Regression Suite (optional check before deploying updates):**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/test_task1_3_stability.py tests/security tests/api/test_api_security.py tests/ai tests/agent -q
   .\.venv\Scripts\python.exe -m pytest tests/voice tests/test_stt_language_order.py -q
   ```

---

## 7. Security, Data Persistence & Backup Notes

- **Persistent Runtime Data (`data/`):**
  - `data/hey_luck.db`: SQLite memories, user profile, reminders, RAG documents/chunks.
  - `data/auth/local_api.key`: Auto-generated HMAC signing secret for API tokens (never commit or share).
  - `data/ssl/cert.pem`, `data/ssl/key.pem`: Local HTTPS cert & private key (blocked from RAG ingestion and `.gitignore`d).
  - `data/workspace/`: Approved sandbox directory for RAG ingestion and file tools (`enforce_workspace=True` by default).
- **Privacy & Control:**
  - Setting `BLACKOUT` (`POST /api/v1/security/privacy-mode`) immediately disables mic capture, camera capture, cloud AI calls, mobile transcription/TTS, and high-risk/external tools.
  - Remote callers cannot disable `BLACKOUT` without a configured valid PIN (locked out for `300s` after `5` failed PIN attempts).
  - You can revoke an active mobile/API Bearer token via `POST /api/v1/auth/revoke`.
- **Backup Recommendation:** Before major upgrades or moving to another machine, back up `data\hey_luck.db` and `.env` securely (encrypted storage — never plain Git repositories).

---

## 8. Exposing Beyond Home Wi-Fi (Caution)

Hey Luck is currently designed for **trusted localhost or home Wi-Fi LAN deployment** with local computer-control tools. Do **not** port-forward port `8000` directly to the public internet without placing it behind a hardened VPN/tunnel (such as Tailscale or WireGuard), configuring a strong `DEVICE_AUTH_PIN_HASH`, and issuing CA-trusted TLS certificates (`SSL_CERTFILE` / `SSL_KEYFILE`).
