# Third-Party Licenses & External Asset Notices

VoxFlow AI is published as source code under the [MIT License](LICENSE). None of the runtime dependencies, compiled wheels, downloaded AI model weights, or customer databases are committed to this repository.

## 1. Direct Backend Python Dependencies (`backend/requirements.txt`)

- `fastapi==0.165.2`, `faster-whisper==1.2.1`, `ollama==0.6.5`, `pydantic==2.14.4`, `pydantic-settings==2.16.4`, `pytest==9.2.0`, `SQLAlchemy==2.1.10`, `twilio==9.14.0`: **MIT**
- `httpx==0.29.0`, `httpx2==2.18.0`, `python-dotenv==1.2.4`, `uvicorn[standard]==0.55.0`: **BSD-3-Clause**
- `pytest-asyncio==1.5.0`, `python-multipart==0.0.34`, `tzdata==2026.6`: **Apache-2.0**

Transitive Python packages (`65` total verified via `importlib.metadata`) use permissive `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `Apache-2.0`, and `PSF-2.0` licenses, except weak file-level copyleft `MPL-2.0` (`certifi` and dual-licensed `MPL-2.0 AND MIT` `tqdm`), which remain compatible with MIT source distribution.

## 2. PyAV / FFmpeg Binary Redistribution Limitation

- `faster-whisper==1.2.1` depends transitively on `av` (`PyAV`, Python bindings licensed under **BSD-3-Clause**).
- Standard prebuilt PyPI wheels for `av` bundle native FFmpeg shared libraries in `av.libs` including `libx264` and `libx265` (licensed under **GPL**).
- **Source-only repository impact:** Publishing VoxFlow AI source files (`requirements.txt` only; virtual environments excluded via `.gitignore`) does not redistribute FFmpeg binaries.
- **Binary redistribution limitation:** If you build or distribute a pre-packaged Docker image, Windows executable, or bundle containing `av.libs`, copyleft obligations apply to that distributed binary unless `av` is compiled against an LGPL-only FFmpeg build (without `--enable-gpl` / `x264` / `x265`) or audio decoding is replaced.

## 3. Frontend JavaScript Dependencies (`frontend/package.json` & `package-lock.json`)

All `103` npm dependencies are MIT-compatible (`0` GPL/AGPL packages):
- **Direct runtime dependencies:** `react` (`MIT`), `react-dom` (`MIT`), `@types/react` (`MIT`), `lucide-react` (`ISC`)
- **Direct devDependencies:** `vite` (`MIT`), `@vitejs/plugin-react` (`MIT`), `tailwindcss` (`MIT`), `@tailwindcss/vite` (`MIT`), `@types/react-dom` (`MIT`), `typescript` (`Apache-2.0`)
- **Notable transitive dev/optional tools:** `lightningcss` (`MPL-2.0`, CSS compiler used at Vite build time only), `tslib` (`0BSD`), `graceful-fs` (`BlueOak-1.0.0`)

## 4. AI Models & External Web Assets (Downloaded / Invoked Separately)

| Asset | Purpose | Verified License / Terms |
|---|---|---|
| **Ollama `qwen2.5:7b`** | Default local LLM runtime (GGUF, downloaded via `ollama pull qwen2.5:7b`) | **Apache-2.0** (verified from local Ollama `/api/show` metadata & Hugging Face `Qwen2.5-7B-Instruct` model card) |
| **Faster-Whisper `base.en`** | Default local STT model (`Systran/faster-whisper-base.en` / OpenAI Whisper) | **MIT** |
| **Google Fonts (`Space Grotesk`, `Inter`, `JetBrains Mono`)** | UI typography loaded via stylesheet CDN links | **SIL Open Font License 1.1 (`OFL-1.1`)** |
| **Twilio Programmable Voice & `Polly.Aditi`** | Optional PSTN telephony & speech synthesis (no credentials/voices bundled) | Runtime commercial/trial service terms governed by the user's own Twilio & AWS Polly account terms |
| **Optional `ClaudeProvider` / `GeminiProvider` adapters** | Deferred provider stubs (`PROVIDER_DEFERRED`) | Runtime external API service terms apply only if implemented and configured separately |
