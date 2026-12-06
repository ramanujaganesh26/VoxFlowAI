import { useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Cpu,
  Mic,
  MicOff,
  PhoneCall,
  PhoneOff,
  Radio,
  Send,
  ShieldAlert,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { ApiError, voxflowApi } from '../api';
import type {
  BusinessOut,
  HealthResponse,
  TwilioCallLiveState,
  TwilioStatusResponse,
} from '../types';

interface LiveDeskViewProps {
  businesses: BusinessOut[];
  activeSlug: string;
  onSelectSlug: (slug: string) => void;
  health: HealthResponse | null;
  twilioStatus: TwilioStatusResponse | null;
  adminApiKey: string;
  onRequireAdminKey: () => void;
  onBookingCreated: () => void;
}

interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  meta: string;
}

export function LiveDeskView({
  businesses,
  activeSlug,
  onSelectSlug,
  health,
  twilioStatus,
  adminApiKey,
  onRequireAdminKey,
  onBookingCreated,
}: LiveDeskViewProps) {
  // --- Free Local Browser Voice Test State ---
  const [callerName, setCallerName] = useState('');
  const [sttMode, setSttMode] = useState<'whisper' | 'webspeech'>('whisper');
  const [ttsEnabled, setTtsEnabled] = useState(true);
  const [sessionUuid, setSessionUuid] = useState<string | null>(null);
  const [turnSeq, setTurnSeq] = useState(0);
  const [listening, setListening] = useState(false);
  const [busyTurn, setBusyTurn] = useState(false);
  const [browserStatus, setBrowserStatus] = useState('Ready — start a local browser session when ready.');
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [typedText, setTypedText] = useState('');
  const [collectedState, setCollectedState] = useState<Record<string, unknown>>({});
  const [bookingRef, setBookingRef] = useState<string | null>(null);
  const [metrics, setMetrics] = useState({ stt: '-', llm: '-', tts: '-', total: '-' });

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const rafRef = useRef<number | null>(null);
  const speechRecRef = useRef<any>(null);
  const sessionUuidRef = useRef<string | null>(null);
  const turnSeqRef = useRef(0);
  const ttsEnabledRef = useRef(true);
  const listeningRef = useRef(false);

  sessionUuidRef.current = sessionUuid;
  turnSeqRef.current = turnSeq;
  ttsEnabledRef.current = ttsEnabled;
  listeningRef.current = listening;

  // --- Outbound Twilio Telephone State ---
  const [phoneInput, setPhoneInput] = useState('');
  const [callBusy, setCallBusy] = useState(false);
  const [activeCallSid, setActiveCallSid] = useState<string | null>(null);
  const [twilioLive, setTwilioLive] = useState<TwilioCallLiveState | null>(null);
  const [twilioFeedback, setTwilioFeedback] = useState<string>(
    'Manual initiation only. Only verified numbers listed in TWILIO_AUTHORIZED_TEST_NUMBERS can be dialed.',
  );
  const [twilioError, setTwilioError] = useState<string | null>(null);
  const pollTimerRef = useRef<number | null>(null);

  const drawIdleWaveform = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const { width, height } = canvas;
    ctx.fillStyle = '#0F1B2D';
    ctx.fillRect(0, 0, width, height);
    ctx.strokeStyle = '#1E3352';
    ctx.lineWidth = 1;
    for (let x = 0; x < width; x += 24) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, height);
      ctx.stroke();
    }
    ctx.strokeStyle = '#14B8A6';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(0, height / 2);
    ctx.lineTo(width, height / 2);
    ctx.stroke();
  };

  const stopListening = () => {
    listeningRef.current = false;
    setListening(false);
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (mediaRecorderRef.current && mediaRecorderRef.current.state === 'recording') {
      mediaRecorderRef.current.stop();
    }
    if (speechRecRef.current) {
      try {
        speechRecRef.current.stop();
      } catch {
        // Ignore stop errors on unmounted SpeechRecognition
      }
      speechRecRef.current = null;
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => {});
      audioCtxRef.current = null;
    }
    analyserRef.current = null;
    drawIdleWaveform();
  };

  useEffect(() => {
    drawIdleWaveform();
    return () => {
      stopListening();
      if ('speechSynthesis' in window) {
        window.speechSynthesis.cancel();
      }
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
      }
    };
  }, []);

  const speakLocalTts = (text: string, turnIndex: number | null, activeSess: string | null) =>
    new Promise<number>((resolve) => {
      if (!ttsEnabledRef.current || !('speechSynthesis' in window)) {
        setMetrics((prev) => ({ ...prev, tts: 'Muted' }));
        resolve(0);
        return;
      }
      window.speechSynthesis.cancel();
      const started = performance.now();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = 'en-IN';
      utterance.rate = 1.02;
      let firstSoundMs: number | null = null;
      utterance.onstart = () => {
        firstSoundMs = Math.round(performance.now() - started);
      };
      utterance.onend = () => {
        const ttsMs = firstSoundMs ?? Math.round(performance.now() - started);
        setMetrics((prev) => ({ ...prev, tts: `${ttsMs} ms` }));
        if (activeSess && turnIndex) {
          voxflowApi.recordTtsLatency(activeSess, turnIndex, ttsMs, adminApiKey).catch(() => {});
        }
        resolve(ttsMs);
      };
      utterance.onerror = () => resolve(0);
      window.speechSynthesis.speak(utterance);
    });

  const appendChat = (role: 'user' | 'assistant', content: string, meta: string) => {
    setMessages((prev) => [
      ...prev,
      { id: `${Date.now()}-${Math.random().toString(16).slice(2)}`, role, content, meta },
    ]);
  };

  const submitVoiceTurn = async (text: string, sttMs: number | null) => {
    const activeSess = sessionUuidRef.current;
    if (!activeSess || !text.trim()) return;
    const nextSeq = turnSeqRef.current + 1;
    turnSeqRef.current = nextSeq;
    setTurnSeq(nextSeq);
    setBusyTurn(true);
    appendChat(
      'user',
      text.trim(),
      sttMs !== null ? `Faster-Whisper STT: ${sttMs} ms` : 'Typed fallback input',
    );
    setBrowserStatus(`Running ${health?.llm_model || 'Qwen2.5'} + SQLite booking engine...`);

    const t0 = performance.now();
    try {
      const resp = await voxflowApi.sendVoiceTurn(
        activeSess,
        {
          message: text.trim(),
          turn_sequence: nextSeq,
          stt_latency_ms: sttMs,
        },
        adminApiKey,
      );
      const llmMs = resp.llm_latency_ms ?? resp.latency_ms;
      const toolsUsed =
        resp.tool_executions.map((t) => t.tool_name).join(', ') || 'none';
      setMetrics((prev) => ({
        ...prev,
        stt: sttMs !== null ? `${sttMs} ms` : '0 ms',
        llm: `${llmMs} ms`,
      }));
      setCollectedState(resp.collected_state || {});
      if (resp.booking_reference) {
        setBookingRef(resp.booking_reference);
        onBookingCreated();
      }
      appendChat(
        'assistant',
        resp.assistant_message,
        `Tools: ${toolsUsed} · LLM: ${llmMs} ms · Stage: ${resp.status}`,
      );
      const ttsMs = await speakLocalTts(resp.assistant_message, resp.turn_index, activeSess);
      const totalMs = (sttMs || 0) + (resp.latency_ms || Math.round(performance.now() - t0)) + ttsMs;
      setMetrics((prev) => ({ ...prev, total: `${totalMs} ms` }));
      setBrowserStatus(`Turn ${nextSeq} completed in ${totalMs} ms.`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Turn failed.';
      setBrowserStatus(`Error: ${msg}`);
    } finally {
      setBusyTurn(false);
    }
  };

  const handleStartBrowserCall = async () => {
    setMessages([]);
    setCollectedState({});
    setBookingRef(null);
    setTurnSeq(0);
    turnSeqRef.current = 0;
    setMetrics({ stt: '-', llm: '-', tts: '-', total: '-' });
    setBrowserStatus('Starting local browser voice session...');

    try {
      const started = await voxflowApi.startVoiceSession(
        {
          business_slug: activeSlug,
          channel: 'browser',
          caller_name: callerName.trim() || null,
        },
        adminApiKey,
      );
      setSessionUuid(started.session_uuid);
      sessionUuidRef.current = started.session_uuid;
      setCollectedState(started.collected_state || {});
      appendChat(
        'assistant',
        started.assistant_message,
        'AI identity disclosed · Channel: browser (free local simulation)',
      );
      await speakLocalTts(started.assistant_message, 1, started.session_uuid);
      setBrowserStatus('Session live — click Start Listening or send a typed utterance.');
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onRequireAdminKey();
      }
      setBrowserStatus(
        err instanceof Error ? `Failed to start session: ${err.message}` : 'Failed to start session.',
      );
    }
  };

  const handleEndBrowserCall = async () => {
    stopListening();
    if (!sessionUuid) return;
    try {
      const ended = await voxflowApi.endVoiceSession(sessionUuid, 'caller_ended', adminApiKey);
      appendChat('assistant', `Session closed: ${ended.summary}`, `Status: ${ended.status}`);
      setBrowserStatus('Browser voice session saved to SQLite.');
    } catch (err) {
      setBrowserStatus(err instanceof Error ? err.message : 'Could not end session.');
    } finally {
      setSessionUuid(null);
      sessionUuidRef.current = null;
    }
  };

  const handleToggleListening = async () => {
    if (listening) {
      stopListening();
      return;
    }

    if (sttMode === 'webspeech') {
      const win = window as any;
      const SR = win.SpeechRecognition || win.webkitSpeechRecognition;
      if (!SR) {
        setBrowserStatus('Web Speech API unavailable here. Use Faster-Whisper or typed fallback.');
        return;
      }
      setListening(true);
      listeningRef.current = true;
      const tStart = performance.now();
      const rec = new SR();
      rec.lang = 'en-IN';
      rec.interimResults = false;
      rec.onresult = async (ev: any) => {
        const transcript = ev.results[0][0].transcript;
        const sttMs = Math.round(performance.now() - tStart);
        stopListening();
        await submitVoiceTurn(transcript, sttMs);
      };
      rec.onerror = (ev: any) => {
        setBrowserStatus(`SpeechRecognition error: ${ev.error}`);
        stopListening();
      };
      speechRecRef.current = rec;
      rec.start();
      setBrowserStatus('Listening via Web Speech API...');
      return;
    }

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      setBrowserStatus(
        `Microphone unavailable (${err instanceof Error ? err.message : 'permission denied'}). Use typed fallback.`,
      );
      return;
    }

    mediaStreamRef.current = stream;
    setListening(true);
    listeningRef.current = true;

    const AudioContextCtor = window.AudioContext || (window as any).webkitAudioContext;
    const ctxAudio = new AudioContextCtor();
    audioCtxRef.current = ctxAudio;
    const source = ctxAudio.createMediaStreamSource(stream);
    const analyser = ctxAudio.createAnalyser();
    analyser.fftSize = 1024;
    source.connect(analyser);
    analyserRef.current = analyser;

    chunksRef.current = [];
    const recorder = new MediaRecorder(stream);
    mediaRecorderRef.current = recorder;
    recorder.ondataavailable = (ev) => {
      if (ev.data.size > 0) chunksRef.current.push(ev.data);
    };
    recorder.onstop = async () => {
      if (!chunksRef.current.length) return;
      const blob = new Blob(chunksRef.current, { type: recorder.mimeType || 'audio/webm' });
      setBrowserStatus('Transcribing locally with Faster-Whisper CPU INT8...');
      try {
        const stt = await voxflowApi.transcribeAudio(blob, 'mic_turn.webm', adminApiKey);
        if (stt.text) {
          await submitVoiceTurn(stt.text, stt.stt_latency_ms);
        } else {
          setBrowserStatus('No speech detected in audio clip.');
        }
      } catch (err) {
        setBrowserStatus(
          err instanceof Error ? err.message : 'Local transcription did not detect speech.',
        );
      }
    };
    recorder.start();

    const buf = new Uint8Array(analyser.frequencyBinCount);
    let speechStarted = false;
    let silenceFrames = 0;

    const tick = () => {
      if (!listeningRef.current || !analyserRef.current || !canvasRef.current) return;
      analyserRef.current.getByteTimeDomainData(buf);
      const canvas = canvasRef.current;
      const ctx = canvas.getContext('2d');
      if (ctx) {
        ctx.fillStyle = '#0F1B2D';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.strokeStyle = '#14B8A6';
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        const slice = canvas.width / buf.length;
        let sumSq = 0;
        for (let i = 0; i < buf.length; i += 1) {
          const norm = (buf[i] - 128) / 128;
          sumSq += norm * norm;
          const y = (norm * 0.45 + 0.5) * canvas.height;
          if (i === 0) ctx.moveTo(0, y);
          else ctx.lineTo(i * slice, y);
        }
        ctx.stroke();

        const rms = Math.sqrt(sumSq / buf.length);
        if (rms > 0.03) {
          speechStarted = true;
          silenceFrames = 0;
        } else if (speechStarted) {
          silenceFrames += 1;
          if (silenceFrames > 75) {
            stopListening();
            return;
          }
        }
      }
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
    setBrowserStatus('Listening with auto-VAD — speak naturally or click Stop...');
  };

  // --- Outbound PSTN Polling ---
  const pollTwilio = async (callSid: string) => {
    try {
      const state = await voxflowApi.getTwilioLiveState(callSid, adminApiKey);
      setTwilioLive(state);
      if (state.booking_reference) {
        onBookingCreated();
      }
      if (state.status === 'completed' || state.status === 'disconnected') {
        if (pollTimerRef.current !== null) {
          window.clearInterval(pollTimerRef.current);
          pollTimerRef.current = null;
        }
        setCallBusy(false);
        setTwilioFeedback(state.summary || `Call ended (${state.status}).`);
      }
    } catch {
      // Transient polling errors are ignored during active call
    }
  };

  const handlePlaceOutboundCall = async () => {
    const cleaned = phoneInput.trim();
    if (!cleaned) {
      setTwilioError('Enter an authorized E.164 phone number (e.g. +91XXXXXXXXXX).');
      return;
    }
    setTwilioError(null);
    setCallBusy(true);
    setTwilioLive(null);
    setTwilioFeedback('Sending outbound call request to Twilio Programmable Voice...');

    try {
      const placed = await voxflowApi.placeOutboundTestCall(
        { to_number: cleaned, business_slug: activeSlug },
        adminApiKey,
      );
      setActiveCallSid(placed.call_sid);
      setTwilioFeedback('Twilio call placed. Answer your mobile phone to talk to VoxFlow AI.');
      await pollTwilio(placed.call_sid);
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
      }
      pollTimerRef.current = window.setInterval(() => {
        void pollTwilio(placed.call_sid);
      }, 1500);
    } catch (err) {
      setCallBusy(false);
      if (err instanceof ApiError && err.status === 401) {
        onRequireAdminKey();
      }
      const message =
        err instanceof ApiError
          ? `${err.errorCode ? `[${err.errorCode}] ` : ''}${err.message}`
          : err instanceof Error
            ? err.message
            : 'Call initiation failed.';
      setTwilioError(message);
      setTwilioFeedback('Outbound call blocked or rejected.');
    }
  };

  const handleHangupTwilioCall = async () => {
    if (!activeCallSid) return;
    setTwilioFeedback('Hanging up active Twilio call...');
    try {
      await voxflowApi.hangupTwilioCall(activeCallSid, adminApiKey);
      await pollTwilio(activeCallSid);
    } catch (err) {
      setTwilioError(err instanceof Error ? err.message : 'Failed to hang up call.');
    } finally {
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      setCallBusy(false);
    }
  };

  const extractedEntries = Object.entries(collectedState).filter(
    ([, val]) => val !== null && val !== undefined && String(val).trim() !== '',
  );

  const twilioReady = Boolean(
    twilioStatus?.enabled &&
      twilioStatus?.public_base_url_configured &&
      twilioStatus?.outbound_test_enabled,
  );

  return (
    <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
      {/* LEFT PANEL: Free Local Browser Voice Test */}
      <section className="flex flex-col rounded-xl border border-line bg-surface xl:col-span-7">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-200 bg-amber-50 px-5 py-3 text-xs font-semibold text-amber-900 rounded-t-xl">
          <div className="flex items-center gap-2">
            <Cpu className="h-4 w-4 text-amber-700" />
            <span>Local Browser Voice Test (Zero Paid APIs · Faster-Whisper + Qwen2.5)</span>
          </div>
          <span className="rounded-full bg-amber-100 px-2.5 py-0.5 font-mono text-[11px] text-amber-900">
            channel: browser (not PSTN)
          </span>
        </div>

        <div className="flex-1 space-y-4 p-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="font-display text-lg font-semibold text-ink">
                Interactive Reception Studio
              </h2>
              <p className="text-sm text-muted">
                Shares the same ReceptionistAgent and SQLite BookingEngine as real phone calls.
              </p>
            </div>
            {sessionUuid && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-800">
                <Radio className="h-3.5 w-3.5 animate-pulse" />
                Live Session
              </span>
            )}
          </div>

          {/* Configuration Grid */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label
                htmlFor="studio-biz"
                className="mb-1 block text-xs font-medium text-muted"
              >
                Business profile
              </label>
              <select
                id="studio-biz"
                value={activeSlug}
                onChange={(e) => onSelectSlug(e.target.value)}
                disabled={Boolean(sessionUuid)}
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink disabled:bg-slate-50"
              >
                {businesses.map((b) => (
                  <option key={b.slug} value={b.slug}>
                    {b.name}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="studio-caller"
                className="mb-1 block text-xs font-medium text-muted"
              >
                Caller name (optional)
              </label>
              <input
                id="studio-caller"
                type="text"
                value={callerName}
                onChange={(e) => setCallerName(e.target.value)}
                placeholder="e.g. Riya Sharma"
                disabled={Boolean(sessionUuid)}
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink disabled:bg-slate-50"
              />
            </div>

            <div>
              <label
                htmlFor="studio-stt"
                className="mb-1 block text-xs font-medium text-muted"
              >
                Speech recognition
              </label>
              <select
                id="studio-stt"
                value={sttMode}
                onChange={(e) => setSttMode(e.target.value as 'whisper' | 'webspeech')}
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
              >
                <option value="whisper">Faster-Whisper (CPU INT8)</option>
                <option value="webspeech">Browser Web Speech API</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="studio-tts"
                className="mb-1 block text-xs font-medium text-muted"
              >
                Spoken response
              </label>
              <button
                id="studio-tts"
                type="button"
                onClick={() => setTtsEnabled((v) => !v)}
                className={`flex w-full cursor-pointer items-center justify-center gap-2 rounded-lg border px-3 py-2 text-sm font-medium ${
                  ttsEnabled
                    ? 'border-teal/30 bg-teal/10 text-teal'
                    : 'border-line bg-slate-50 text-muted'
                }`}
              >
                {ttsEnabled ? <Volume2 className="h-4 w-4" /> : <VolumeX className="h-4 w-4" />}
                {ttsEnabled ? 'Speech On' : 'Muted'}
              </button>
            </div>
          </div>

          {/* Acoustic Waveform Canvas */}
          <div className="overflow-hidden rounded-lg border border-slate-800 bg-rail p-2">
            <div className="mb-1.5 flex items-center justify-between px-1 text-[11px] font-mono text-slate-300">
              <span>{listening ? 'SIGNAL: ACTIVE MICROPHONE CAPTURE (AUTO-VAD)' : 'SIGNAL: STANDBY'}</span>
              <span>{sessionUuid ? `UUID ${sessionUuid.slice(0, 8)}` : 'IDLE'}</span>
            </div>
            <canvas
              ref={canvasRef}
              width={720}
              height={68}
              className="block h-[68px] w-full rounded"
            />
          </div>

          {/* Primary Call Controls */}
          <div className="flex flex-wrap items-center gap-2.5">
            {!sessionUuid ? (
              <button
                type="button"
                onClick={() => void handleStartBrowserCall()}
                className="inline-flex cursor-pointer items-center gap-2 rounded-lg bg-teal px-4 py-2.5 text-sm font-semibold text-white hover:bg-teal-hover"
              >
                <Mic className="h-4 w-4" />
                Start Browser Voice Call
              </button>
            ) : (
              <>
                <button
                  type="button"
                  disabled={busyTurn}
                  onClick={() => void handleToggleListening()}
                  className={`inline-flex cursor-pointer items-center gap-2 rounded-lg px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50 ${
                    listening ? 'bg-amber-600 hover:bg-amber-700' : 'bg-teal hover:bg-teal-hover'
                  }`}
                >
                  {listening ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
                  {listening ? 'Stop & Transcribe' : 'Start Listening (Mic)'}
                </button>
                <button
                  type="button"
                  onClick={() => void handleEndBrowserCall()}
                  className="inline-flex cursor-pointer items-center gap-2 rounded-lg bg-crimson px-4 py-2.5 text-sm font-semibold text-white hover:bg-red-700"
                >
                  <PhoneOff className="h-4 w-4" />
                  End Call
                </button>
              </>
            )}
            <span className="text-xs text-muted">{browserStatus}</span>
          </div>

          {/* Per-turn Latency Telemetry */}
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
            {[
              ['STT Latency', metrics.stt],
              ['LLM Inference', metrics.llm],
              ['Local TTS', metrics.tts],
              ['Total Turn', metrics.total],
            ].map(([label, val]) => (
              <div key={label} className="rounded-lg border border-line bg-canvas px-3 py-2">
                <div className="text-[11px] font-medium text-muted">{label}</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-ink">{val}</div>
              </div>
            ))}
          </div>

          {/* Extracted State & Confirmed Booking Pill */}
          {(bookingRef || extractedEntries.length > 0) && (
            <div className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-canvas p-3">
              {bookingRef && (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-300 bg-emerald-50 px-3 py-1 font-mono text-xs font-semibold text-emerald-800">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  Booking Ref: {bookingRef}
                </span>
              )}
              {extractedEntries.slice(0, 6).map(([k, v]) => (
                <span
                  key={k}
                  className="rounded-md border border-line bg-surface px-2 py-0.5 text-xs text-muted"
                >
                  <span className="font-medium text-ink">{k}:</span> {String(v)}
                </span>
              ))}
            </div>
          )}

          {/* Live Transcript Thread */}
          <div className="rounded-lg border border-line bg-canvas p-3">
            <div className="mb-2 flex items-center justify-between text-xs font-semibold text-muted">
              <span>Conversation Transcript</span>
              <span>{messages.length} turns</span>
            </div>
            <div className="max-h-72 space-y-2.5 overflow-y-auto pr-1">
              {messages.length === 0 ? (
                <p className="py-8 text-center text-sm text-muted">
                  Click &ldquo;Start Browser Voice Call&rdquo; to hear the AI disclosure greeting and begin speaking.
                </p>
              ) : (
                messages.map((m) => (
                  <div
                    key={m.id}
                    className={`flex flex-col rounded-lg px-3.5 py-2.5 text-sm ${
                      m.role === 'user'
                        ? 'ml-8 border border-teal/25 bg-emerald-50 text-emerald-950'
                        : 'mr-8 border border-line bg-surface text-ink'
                    }`}
                  >
                    <p className="whitespace-pre-wrap leading-relaxed">{m.content}</p>
                    <span className="mt-1 font-mono text-[11px] text-muted">{m.meta}</span>
                  </div>
                ))
              )}
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!typedText.trim()) return;
                const copy = typedText;
                setTypedText('');
                void submitVoiceTurn(copy, 0);
              }}
              className="mt-3 flex gap-2"
            >
              <input
                type="text"
                disabled={!sessionUuid || busyTurn}
                value={typedText}
                onChange={(e) => setTypedText(e.target.value)}
                placeholder="Type an utterance fallback if testing without a microphone..."
                className="flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink disabled:bg-slate-100"
              />
              <button
                type="submit"
                disabled={!sessionUuid || busyTurn || !typedText.trim()}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-rail px-3.5 py-2 text-sm font-medium text-white hover:bg-rail-soft disabled:opacity-40"
              >
                <Send className="h-4 w-4" />
                Send
              </button>
            </form>
          </div>
        </div>
      </section>

      {/* RIGHT PANEL: Real PSTN Outbound Telephone Call Desk */}
      <section className="flex flex-col rounded-xl border border-line bg-surface xl:col-span-5">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-t-xl border-b border-blue-200 bg-blue-50 px-5 py-3 text-xs font-semibold text-blue-900">
          <div className="flex items-center gap-2">
            <PhoneCall className="h-4 w-4 text-cobalt" />
            <span>Real PSTN Telephone Desk (Twilio + ngrok)</span>
          </div>
          <span className="rounded-full bg-blue-100 px-2.5 py-0.5 font-mono text-[11px] text-blue-900">
            {twilioReady ? `${twilioStatus?.voice_language} · ready` : 'check config'}
          </span>
        </div>

        <div className="flex-1 space-y-4 p-5">
          <div>
            <h2 className="font-display text-lg font-semibold text-ink">
              Outbound Telephone Call
            </h2>
            <p className="text-sm text-muted">
              Places an authorized real Twilio Programmable Voice call and connects answered speech via TwiML Gather and Say.
            </p>
          </div>

          <div className="space-y-3">
            <div>
              <label
                htmlFor="twilio-biz"
                className="mb-1 block text-xs font-medium text-muted"
              >
                Receptionist business profile
              </label>
              <select
                id="twilio-biz"
                value={activeSlug}
                onChange={(e) => onSelectSlug(e.target.value)}
                disabled={callBusy}
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink disabled:bg-slate-50"
              >
                {businesses.map((b) => (
                  <option key={b.slug} value={b.slug}>
                    {b.name}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="twilio-phone"
                className="mb-1 block text-xs font-medium text-muted"
              >
                Authorized verified mobile number (E.164)
              </label>
              <input
                id="twilio-phone"
                type="tel"
                value={phoneInput}
                onChange={(e) => setPhoneInput(e.target.value)}
                placeholder="+91XXXXXXXXXX"
                disabled={callBusy}
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm text-ink disabled:bg-slate-50"
              />
            </div>

            <div className="flex flex-wrap gap-2.5 pt-1">
              <button
                type="button"
                disabled={callBusy}
                onClick={() => void handlePlaceOutboundCall()}
                className="inline-flex flex-1 cursor-pointer items-center justify-center gap-2 rounded-lg bg-cobalt px-4 py-2.5 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50"
              >
                <PhoneCall className="h-4 w-4" />
                {callBusy ? 'Call Active...' : 'Call My Phone'}
              </button>
              <button
                type="button"
                disabled={!activeCallSid || !callBusy}
                onClick={() => void handleHangupTwilioCall()}
                className="inline-flex cursor-pointer items-center justify-center gap-2 rounded-lg bg-crimson px-4 py-2.5 text-sm font-semibold text-white hover:bg-red-700 disabled:opacity-40"
              >
                <PhoneOff className="h-4 w-4" />
                End Call
              </button>
            </div>
          </div>

          {twilioError && (
            <div className="flex items-start gap-2 rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-900">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-crimson" />
              <span>{twilioError}</span>
            </div>
          )}

          <p className="text-xs text-muted">{twilioFeedback}</p>

          {/* Telemetry Boxes */}
          <div className="grid grid-cols-2 gap-2.5">
            <div className="rounded-lg border border-line bg-canvas px-3 py-2">
              <div className="text-[11px] font-medium text-muted">Twilio Status</div>
              <div className="mt-0.5 font-mono text-sm font-semibold text-ink">
                {twilioLive?.last_call_status || twilioLive?.status || 'idle'}
              </div>
            </div>
            <div className="rounded-lg border border-line bg-canvas px-3 py-2">
              <div className="text-[11px] font-medium text-muted">Duration</div>
              <div className="mt-0.5 font-mono text-sm font-semibold text-ink">
                {twilioLive?.duration_seconds !== null && twilioLive?.duration_seconds !== undefined
                  ? `${twilioLive.duration_seconds}s`
                  : activeCallSid
                    ? 'live'
                    : '0s'}
              </div>
            </div>
            <div className="col-span-2 rounded-lg border border-line bg-canvas px-3 py-2">
              <div className="text-[11px] font-medium text-muted">Call SID</div>
              <div className="mt-0.5 break-all font-mono text-xs font-medium text-ink">
                {twilioLive?.call_sid || activeCallSid || '-'}
              </div>
            </div>
          </div>

          {twilioLive?.booking_reference && (
            <div className="flex items-center gap-2 rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-2 font-mono text-xs font-semibold text-emerald-800">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              PSTN Confirmed Reference: {twilioLive.booking_reference}
            </div>
          )}

          {/* Live Telephone Transcript */}
          <div className="rounded-lg border border-line bg-canvas p-3">
            <div className="mb-2 flex items-center justify-between text-xs font-semibold text-muted">
              <span>Live Telephone Transcript</span>
              <span className="font-mono">
                {twilioLive ? `${twilioLive.turns.length} turns` : 'waiting'}
              </span>
            </div>
            <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
              {!twilioLive || twilioLive.turns.length === 0 ? (
                <p className="py-6 text-center text-xs text-muted">
                  Real telephone conversation turns will appear here as you speak with VoxFlow AI on your phone.
                </p>
              ) : (
                twilioLive.turns.map((turn) => (
                  <div
                    key={turn.turn_index}
                    className={`rounded-lg px-3 py-2 text-xs ${
                      turn.role === 'user'
                        ? 'ml-6 border border-blue-200 bg-blue-50 text-blue-950'
                        : 'mr-6 border border-line bg-surface text-ink'
                    }`}
                  >
                    <p className="leading-relaxed">{turn.content}</p>
                    <span className="mt-1 block font-mono text-[10px] text-muted">
                      {turn.role === 'user' ? 'Caller (Gather)' : 'VoxFlow AI (Say)'}
                      {turn.llm_latency_ms ? ` · LLM ${turn.llm_latency_ms} ms` : ''}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>

          {twilioStatus?.note && (
            <div className="flex items-start gap-2 rounded-lg border border-line bg-canvas p-3 text-xs text-muted">
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
              <span>{twilioStatus.note}</span>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
