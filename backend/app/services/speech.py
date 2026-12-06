"""Local CPU INT8 Faster-Whisper speech recognition for free browser voice testing."""

from pathlib import Path
import tempfile
import threading
import time
from typing import Any

import av
from faster_whisper import WhisperModel
import numpy as np

from app.services.booking import BookingError

_MODEL_LOCK = threading.Lock()
_LOADED_MODELS: dict[str, WhisperModel] = {}
ALLOWED_AUDIO_EXTENSIONS = frozenset({".webm", ".wav", ".ogg", ".mp3", ".m4a", ".mp4"})
DEFAULT_MAX_AUDIO_BYTES = 10 * 1024 * 1024


def _get_whisper_model(model_size: str) -> WhisperModel:
    """Lazy-load and cache a CPU int8 Faster-Whisper model instance."""
    with _MODEL_LOCK:
        if model_size not in _LOADED_MODELS:
            _LOADED_MODELS[model_size] = WhisperModel(
                model_size,
                device="cpu",
                compute_type="int8",
            )
        return _LOADED_MODELS[model_size]


def _decode_audio_to_16k_mono(file_path: Path) -> np.ndarray:
    """Decode WAV/WebM/Ogg/MP3 audio via PyAV (compatible with av>=14..19) to 16kHz mono float32."""
    resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
    chunks: list[np.ndarray] = []

    with av.open(str(file_path), mode="r") as container:
        audio_streams = [s for s in container.streams if s.type == "audio"]
        if not audio_streams:
            raise ValueError("No audio stream found in uploaded recording.")
        stream = audio_streams[0]
        for frame in container.decode(stream):
            for resampled in resampler.resample(frame):
                arr = resampled.to_ndarray()
                chunks.append(arr.reshape(-1))
        for resampled in resampler.resample(None):
            arr = resampled.to_ndarray()
            chunks.append(arr.reshape(-1))

    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32, copy=False)


def transcribe_audio_bytes(
    audio_bytes: bytes,
    filename: str = "recording.webm",
    model_size: str = "base.en",
    max_bytes: int = DEFAULT_MAX_AUDIO_BYTES,
) -> dict[str, Any]:
    """Transcribe bounded local microphone audio bytes with zero paid API dependencies."""
    if not audio_bytes or len(audio_bytes) < 64:
        raise BookingError("EMPTY_AUDIO", "Recorded audio buffer is empty.", 422)
    if len(audio_bytes) > max_bytes:
        raise BookingError("PAYLOAD_TOO_LARGE", "Audio recording exceeds maximum allowed upload size.", 413)

    # Strict filename extension sanitization (prevents untrusted suffix/path injection into tempfile)
    raw_suffix = Path(Path(filename or "recording.webm").name).suffix.lower()
    if raw_suffix not in ALLOWED_AUDIO_EXTENSIONS:
        raise BookingError("UNSUPPORTED_AUDIO_FORMAT", "Unsupported audio container format.", 415)

    started = time.perf_counter()
    with tempfile.NamedTemporaryFile(suffix=raw_suffix, delete=False) as tmp:
        tmp.write(audio_bytes)
        tmp_path = Path(tmp.name)

    try:
        audio_array = _decode_audio_to_16k_mono(tmp_path)
        if audio_array.size == 0:
            raise BookingError("EMPTY_AUDIO", "Audio file contained zero decoded samples.", 422)

        model = _get_whisper_model(model_size)
        segments, info = model.transcribe(
            audio_array,
            beam_size=1,
            vad_filter=True,
        )
        text = " ".join(segment.text.strip() for segment in segments if segment.text.strip()).strip()
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return {
            "text": text,
            "language": getattr(info, "language", "en") or "en",
            "language_probability": round(float(getattr(info, "language_probability", 1.0)), 4),
            "stt_latency_ms": elapsed_ms,
            "model": model_size,
        }
    except BookingError:
        raise
    except Exception as exc:
        raise BookingError("STT_FAILED", "Local speech recognition could not decode the uploaded audio.", 422) from exc
    finally:
        tmp_path.unlink(missing_ok=True)
