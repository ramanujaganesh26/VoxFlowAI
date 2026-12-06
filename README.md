# VoxFlow AI — Conversational AI Voice Receptionist & Booking System

VoxFlow AI is an AI receptionist, deterministic appointment booking engine, Twilio Programmable Voice telephony bridge, and full-stack operations console built for clinics, salons, and automobile service businesses.

---

## Implemented Architecture (Phases 1–5)

```text
   React Operations Console (/)                Twilio PSTN Telephone Call
   Vite + TypeScript + Tailwind + Lucide       POST /api/v1/twilio/voice/{inbound,gather,silence,status}
   & Standalone /voice-test Workbench          (Only these 4 POST webhooks permitted over ngrok tunnel)
   - Mic + Auto-VAD + Faster-Whisper INT8      - RequestValidator & Outbound HMAC Token Auth
   - window.speechSynthesis Local TTS          - TwiML <Gather>/<Say>/<Redirect> + Turn Cap
   - is_real_telephone_call = False            - is_real_telephone_call = True
               │                                           │
               └─────────────────────┬─────────────────────┘
                                     ▼
                    ┌─────────────────────────────────┐
                    │ ReceptionistAgent + Guardrails  │
                    │ - AI disclosure & safety rules  │
                    │ - Prompt-injection & leak guard │
                    │ - Explicit 6-tool allowlist     │
                    │ - Identity + 2-step confirm gate│
                    └────────────────┬────────────────┘
                                     │
              ┌──────────────────────┼──────────────────────┐
              ▼                                             ▼
┌────────────────────────────┐               ┌──────────────────────────────┐
│ OllamaProvider             │               │ BookingEngine                │
│ - qwen2.5:7b (GPU local)   │               │ - get_business_hours         │
│ - SSRF-checked http(s) URL │               │ - check_availability         │
└────────────────────────────┘               │ - create_booking (VF-...)    │
                                             │ - find / reschedule / cancel │
                                             └──────────────┬───────────────┘
                                                            ▼
                                             ┌──────────────────────────────┐
                                             │ SQLite (WAL + BEGIN IMMEDIATE)│
                                             └──────────────────────────────┘
```

### Channel & Capability Matrix

| Mode | Channel Value | What Actually Runs | Verified Status |
|---|---|---|---|
| **Local Browser Voice** | `browser` (`is_real_telephone_call=false`) | Browser mic + auto-VAD, `Faster-Whisper` CPU `int8` STT (`/api/v1/voice/transcribe`), local Ollama `qwen2.5:7b` (`ReceptionistAgent`), SQLite `BookingEngine`, browser `window.speechSynthesis` TTS | Implemented & tested locally + in automated pytest suite |
| **Twilio Outbound & Voice Webhooks** | `twilio_voice` (`is_real_telephone_call=true`) | Real Twilio Programmable Voice `calls.create`, `ngrok` HTTPS webhook tunnel, `RequestValidator` signature + HMAC `vftok` fallback for unsigned outbound webhooks, TwiML `<Gather>`/`<Say>`, live Call SID & transcript persistence | Verified against Twilio Free Trial + real outbound mobile call |
| **React SaaS Console** | `/` + `/voice-test` | React 19 + TypeScript + Vite 8 + Tailwind CSS 4 + Lucide dashboard (`Live Desk`, `Appointments`, `Call Logs & Analytics`, `Services & Hours`) | Typechecked (`tsc --noEmit`), built (`vite build`), and served via FastAPI |
| **Anthropic Claude / Google Gemini Adapters** | External LLM providers | Provider class scaffolding (`ClaudeProvider`, `GeminiProvider`) | **Deferred:** return `PROVIDER_NOT_CONFIGURED` / `PROVIDER_DEFERRED` in this release; local Ollama (`qwen2.5:7b`) is the active runtime brain |

---

## Hardware & Local Stack Tested

- **OS:** Windows 11 (64-bit)
- **CPU / RAM:** Intel Core Ultra 7 255H · 23.4 GB RAM
- **GPU:** NVIDIA GeForce RTX 5050 Laptop GPU (8 GB VRAM)
- **Backend:** Python `3.12.10` (`FastAPI 0.165.2`, `SQLAlchemy 2.1.10`, `Twilio 9.14.0`, `faster-whisper 1.2.1`)
- **Frontend:** Node.js `v26.13.1`, React `19.3.1`, TypeScript, Vite `8.4.1`, Tailwind CSS `4.3.5`
- **Local LLM:** Ollama `qwen2.5:7b` running on GPU (`OLLAMA_KEEP_ALIVE=30m`, `OLLAMA_NUM_CTX=4096`)

---

## Project Structure

```text
VoxFlowAI/
├── .github/
│   ├── dependabot.yml              # Weekly automated Python, npm, and GitHub Actions dependency updates
│   └── workflows/ci.yml            # Automated pytest, Bandit, pip-audit, Vite build, npm audit & Gitleaks CI
├── docs/screenshots/               # Sanitized UI previews (synthetic data only)
├── backend/
│   ├── app/
│   │   ├── main.py                 # FastAPI app, tunnel guard, size caps, security headers, CORS, SPA mount
│   │   ├── config.py               # Environment config, fail-closed auth defaults, E.164 normalization, SSRF checks
│   │   ├── security.py             # Constant-time X-API-Key guard, sliding-window rate limiter, ngrok detector
│   │   ├── database.py             # SQLite WAL engine & BEGIN IMMEDIATE write locking
│   │   ├── models/                 # Business, BusinessHour, Service, Customer, Appointment, CallSession, Turn, Idempotency
│   │   ├── schemas/                # Strict Pydantic request/response schemas
│   │   ├── routes/                 # health, businesses, appointments, calls, voice, twilio
│   │   ├── agents/                 # ReceptionistAgent, prompt boundaries, allowlisted tools & caller checks
│   │   ├── providers/              # Ollama (active default), deferred Claude & Gemini adapters
│   │   ├── services/               # BookingEngine, CallSessionService, Speech (PyAV + Faster-Whisper), Telephony
│   │   └── static/voice_test.html  # Standalone browser voice & Twilio outbound testbench (/voice-test)
│   ├── tests/                      # Automated API, booking, agent, Twilio, and security audit tests (38 tests)
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.tsx                 # Marine Ink rail shell, status telemetry, in-memory X-API-Key modal
│   │   ├── api.ts                  # Typed FastAPI client (strictly volatile in-memory X-API-Key only)
│   │   ├── types.ts                # TypeScript mirrors of backend Pydantic schemas
│   │   └── components/             # LiveDeskView, AppointmentsView, CallsAnalyticsView, BusinessConfigView
│   ├── package.json
│   └── vite.config.ts
├── .env.example
├── .gitignore
├── .gitattributes
├── LICENSE
├── SECURITY.md
└── README.md
```

---

## Interface Preview (Sanitized Synthetic Environment)

### Full React Operations Console (`/`)

![VoxFlow AI Operations Console](docs/screenshots/dashboard-live-desk.png)

### Standalone Voice & Twilio TestBench (`/voice-test`)

![VoxFlow AI Standalone Voice TestBench](docs/screenshots/voice-test-workbench.png)

---

## Installation & Execution (Local Windows PowerShell)

### 1. Prerequisites
1. **Python 3.12+** and **Node.js 20+**
2. **Ollama** running locally (`http://127.0.0.1:11434`) with `qwen2.5:7b`:
   ```powershell
   ollama pull qwen2.5:7b
   ```

### 2. Configure Environment (Fail-Closed by Default)
```powershell
git clone <YOUR_GITHUB_REPO_URL> VoxFlowAI
cd VoxFlowAI
Copy-Item .env.example .env
```

Generate a strong `ADMIN_API_KEY` and set it inside `.env` (keep `.env` untracked):
```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

### 3. Install Backend Dependencies & Run Tests
```powershell
python -m venv backend\.venv
.\backend\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r backend\requirements.txt

cd backend
.\.venv\Scripts\python.exe -m pytest -v
```

### 4. Build & Verify the Frontend
```powershell
cd ..\frontend
npm ci
npm run build
```

> During frontend development, run `npm run dev` on `http://localhost:5173` while FastAPI runs on `http://127.0.0.1:8000` (Vite proxies `/api/*` automatically).

### 5. Launch the Server Locally
```powershell
cd ..\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- **Operations Console (React):** `http://127.0.0.1:8000/`
- **Standalone Voice TestBench:** `http://127.0.0.1:8000/voice-test`
- **Swagger UI (Local Dev Only):** `http://127.0.0.1:8000/docs`
- **Health Endpoint:** `http://127.0.0.1:8000/api/v1/health`

---

## Core API Endpoints

| Group | Auth / Exposure | Endpoints |
|---|---|---|
| Health & Catalog | Local only (blocked on ngrok) | `GET /api/v1/health`, `GET /api/v1/businesses`, `GET /api/v1/businesses/{slug}`, `GET /api/v1/businesses/{slug}/hours`, `GET /api/v1/appointments/hours`, `POST /api/v1/appointments/availability` |
| Appointments & Admin | `X-API-Key` required (local only) | `GET/POST /api/v1/appointments`, `GET /api/v1/appointments/{ref}`, `POST /api/v1/appointments/{ref}/reschedule`, `POST /api/v1/appointments/{ref}/cancel`, `PUT /api/v1/businesses/{slug}/hours`, `POST /api/v1/businesses/{slug}/services` |
| Call Transcripts | `X-API-Key` required (local only) | `GET /api/v1/calls`, `GET /api/v1/calls/{identifier}` |
| Browser Voice | `X-API-Key` required (local only), rate-limited, channel-isolated | `POST /api/v1/voice/sessions`, `POST /api/v1/voice/sessions/{id}/turns`, `POST /api/v1/voice/transcribe`, `POST /api/v1/voice/sessions/{id}/recover`, `POST /api/v1/voice/sessions/{id}/end` |
| Twilio Webhooks | Public ngrok allowlist (`POST` only, signature/HMAC verified) | `POST /api/v1/twilio/voice/inbound`, `POST /api/v1/twilio/voice/gather`, `POST /api/v1/twilio/voice/silence`, `POST /api/v1/twilio/voice/status` |
| Twilio Test Controls | `X-API-Key` required (local only, rate-limited) | `GET /api/v1/twilio/status`, `POST /api/v1/twilio/voice/outbound-test`, `GET /api/v1/twilio/voice/calls/{sid}`, `POST /api/v1/twilio/voice/calls/{sid}/hangup` |

---

## Security Controls & Known Limitations

- **Fail-Closed Auth & Tunnel Protection:** `REQUIRE_ADMIN_AUTH=true` and `PUBLIC_WEBHOOK_ALLOW_ONLY=true` are enabled by default in `.env.example` and application defaults, preventing unauthenticated PII/transcript access and blocking `/docs`, `/`, `/voice-test`, `/api/v1/calls`, `/api/v1/appointments`, `/api/v1/voice`, and outbound dialing over `ngrok`.
- **Rate Limiting Scope:** Sliding-window rate limiting runs in-memory per FastAPI process; horizontally scaling across multiple workers requires backing the limiter with Redis.
- **Twilio Free Trial Limits (India):** Trial accounts can dial/receive only Verified Caller IDs (max 5), cannot provision Indian `+91` numbers without KYC upgrade, include an automated trial banner, and cap calls at 10 minutes (`twilio_max_conversation_turns` additionally bounds turn loops).
- **Administrative Guardrail:** Clinic profiles handle scheduling and operating hours strictly; clinical advice, triage, or medical diagnosis are explicitly prohibited.

See [SECURITY.md](SECURITY.md) for the full security architecture.

---

## License & Third-Party Compatibility

Released under the [MIT License](LICENSE). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for the complete dependency, AI model (`qwen2.5:7b` Apache-2.0, `faster-whisper-base.en` MIT), font (`SIL OFL-1.1`), and PyAV/FFmpeg (`av.libs`) binary redistribution notices.

- **Backend Python Packages (`backend/requirements.txt`):** All 15 direct packages (`MIT`, `BSD-3-Clause`, `Apache-2.0`) and 65 installed environment packages are MIT-compatible for source distribution (`certifi` and dual-licensed `tqdm` use `MPL-2.0`). *Binary Redistribution Note:* transitive package `av` (`BSD-3-Clause` Python bindings, pulled by `faster-whisper`) ships prebuilt PyPI FFmpeg native DLLs including `libx264` and `libx265`; keep `backend/.venv/` excluded from source distribution or use an LGPL-only FFmpeg build if redistributing compiled binary bundles.
- **Frontend Packages (`frontend/package-lock.json`):** All 103 runtime and build packages (`MIT`, `ISC`, `Apache-2.0`, `BSD-3-Clause`, `0BSD`, `BlueOak-1.0.0`, plus build-time `MPL-2.0` `lightningcss`) contain zero GPL/AGPL dependencies.
