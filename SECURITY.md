# Security Policy & Architecture Controls

## 1. Credential & Local Data Hygiene

- Never commit `.env`, `.env.*`, SQLite databases (`backend/data/*.db*`), voice recordings, customer CSV exports, downloaded model weights, or private keys to Git.
- Always copy `.env.example` to `.env` locally and populate secrets exclusively inside `.env`.
- `REQUIRE_ADMIN_AUTH=true` defaults to failing closed (`503` when `ADMIN_API_KEY` is unset, `401` on missing/invalid `X-API-Key` compared with `secrets.compare_digest`). Production mode enforces `ADMIN_API_KEY` even if `REQUIRE_ADMIN_AUTH=false`.
- `TWILIO_ALLOW_OUTBOUND_TEST_CALLS=false` and `RECORD_CALLS_BY_DEFAULT=false` are disabled by default in public repository configuration.

## 2. Public Ingress & Network Controls

- `PUBLIC_WEBHOOK_ALLOW_ONLY=true` restricts proxy/ngrok ingress strictly to `POST` requests on Twilio's four required webhooks:
  - `/api/v1/twilio/voice/inbound`
  - `/api/v1/twilio/voice/gather`
  - `/api/v1/twilio/voice/silence`
  - `/api/v1/twilio/voice/status`
- Swagger (`/docs`, `/openapi.json`), `/` React dashboard, `/voice-test`, `/api/v1/appointments*`, `/api/v1/calls*`, `/api/v1/businesses*`, `/api/v1/voice*`, `/api/v1/health`, and `/api/v1/twilio/voice/outbound-test` return `403 PUBLIC_TUNNEL_RESTRICTED` over ngrok tunnels.
- Security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Cache-Control: no-store` on `/api/*`, CSP on HTML pages), bounded upload limits (`MAX_AUDIO_UPLOAD_BYTES=10MB`, `MAX_JSON_BODY_BYTES=1MB`), strict audio container extension validation, CORS origin allowlists, and sliding-window rate limiting protect local and webhook endpoints.

## 3. Twilio Programmable Voice Security

- All Twilio webhook callbacks enforce `TWILIO_VALIDATE_SIGNATURE=true` via Twilio's official `RequestValidator` against canonical `PUBLIC_BASE_URL` HTTPS URLs + query strings + POST form parameters.
- For outbound trial webhooks where Twilio's edge proxy omits `X-Twilio-Signature`, requests are accepted ONLY when presenting a short-lived (900s) server-signed HMAC-SHA256 `vftok` derived from `TWILIO_AUTH_TOKEN`, matching `AccountSid`, matching `business_slug`, and matching an active persisted `CallSession(channel="twilio_voice")` created by `place_authorized_test_call`.
- Every `CallSid` is bound strictly to `channel="twilio_voice"` and its original `business_slug`; browser `/api/v1/voice/*` routes cannot hijack, inject turns into, recover, or end real telephone sessions (`403 CHANNEL_ISOLATION_VIOLATION`).
- `twilio_max_conversation_turns` caps loop length per telephone session.

## 4. AI Receptionist Guardrails

- Untrusted caller utterances are framed cleanly inside `<caller_utterance>` delimiters; explicit prompt-override, system-prompt extraction, secret-dumping, SQLi, and XSS inputs are blocked before tool execution.
- Tool execution enforces an explicit allowlist (`PERMITTED_TOOLS`), strict argument sanitization, cross-business booking isolation, wildcard lookup denial, masked phone display in AI tool output, caller identity corroboration prior to booking modification/cancellation, mandatory two-step caller confirmation, and output scrubbing against leaked SIDs/keys or unverified `VF-YYYYMMDD-XXXX` references.

## Reporting a Vulnerability

If you discover a vulnerability, rotate affected Twilio Auth Tokens or API keys immediately and avoid posting secrets or exploit traces in public issues.
