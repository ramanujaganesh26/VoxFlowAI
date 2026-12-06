import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  Bot,
  Cpu,
  PhoneCall,
  RefreshCw,
  Terminal,
  User,
} from 'lucide-react';
import { ApiError, voxflowApi } from '../api';
import type { CallSessionDetailOut, CallSessionOut } from '../types';

interface CallsAnalyticsViewProps {
  adminApiKey: string;
  onRequireAdminKey: () => void;
  refreshSignal: number;
}

export function CallsAnalyticsView({
  adminApiKey,
  onRequireAdminKey,
  refreshSignal,
}: CallsAnalyticsViewProps) {
  const [calls, setCalls] = useState<CallSessionOut[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<CallSessionDetailOut | null>(null);
  const [channelFilter, setChannelFilter] = useState<'all' | 'twilio_voice' | 'browser' | 'api'>('all');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadCalls = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const items = await voxflowApi.listCalls(50, adminApiKey);
      setCalls(items);
      if (items.length > 0 && !selectedId) {
        setSelectedId(items[0].session_uuid);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onRequireAdminKey();
      }
      setError(err instanceof Error ? err.message : 'Failed to load call logs.');
    } finally {
      setLoading(false);
    }
  }, [adminApiKey, onRequireAdminKey, selectedId]);

  useEffect(() => {
    void loadCalls();
  }, [loadCalls, refreshSignal]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    voxflowApi
      .getCallDetail(selectedId, adminApiKey)
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch(() => {
        if (!cancelled) setDetail(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId, adminApiKey, refreshSignal]);

  const filtered = calls.filter((c) =>
    channelFilter === 'all' ? true : c.channel === channelFilter,
  );
  const realPstnCount = calls.filter((c) => c.is_real_telephone_call).length;
  const browserCount = calls.filter((c) => c.channel === 'browser').length;
  const completedCount = calls.filter((c) => c.status === 'completed').length;

  const detailLatencies =
    detail?.turns.map((t) => t.llm_latency_ms ?? t.latency_ms).filter((v): v is number => v !== null) || [];
  const avgSelectedLlmMs =
    detailLatencies.length > 0
      ? Math.round(detailLatencies.reduce((acc, v) => acc + v, 0) / detailLatencies.length)
      : null;

  return (
    <div className="space-y-6">
      {/* Real Metric Summary Cards */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <div className="rounded-xl border border-line bg-surface p-4">
          <div className="text-xs font-medium text-muted">Persisted Sessions</div>
          <div className="mt-1 font-display text-2xl font-bold text-ink">{calls.length}</div>
        </div>
        <div className="rounded-xl border border-line bg-surface p-4">
          <div className="text-xs font-medium text-muted">Real PSTN Calls (Twilio)</div>
          <div className="mt-1 font-display text-2xl font-bold text-cobalt">{realPstnCount}</div>
        </div>
        <div className="rounded-xl border border-line bg-surface p-4">
          <div className="text-xs font-medium text-muted">Local Browser Tests</div>
          <div className="mt-1 font-display text-2xl font-bold text-amber-700">{browserCount}</div>
        </div>
        <div className="rounded-xl border border-line bg-surface p-4">
          <div className="text-xs font-medium text-muted">Completed Sessions</div>
          <div className="mt-1 font-display text-2xl font-bold text-teal">{completedCount}</div>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        {/* LEFT: Session List */}
        <section className="rounded-xl border border-line bg-surface p-5 xl:col-span-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
            <h2 className="font-display text-lg font-semibold text-ink">Call History</h2>
            <button
              type="button"
              onClick={() => void loadCalls()}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-line bg-canvas px-3 py-1.5 text-xs font-semibold text-ink hover:bg-slate-200/60"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>

          <div className="mt-3 flex flex-wrap gap-1.5">
            {(['all', 'twilio_voice', 'browser', 'api'] as const).map((f) => (
              <button
                key={f}
                type="button"
                onClick={() => setChannelFilter(f)}
                className={`cursor-pointer rounded-md px-2.5 py-1 text-xs font-medium ${
                  channelFilter === f
                    ? 'bg-rail text-white'
                    : 'border border-line bg-canvas text-muted hover:text-ink'
                }`}
              >
                {f === 'all'
                  ? 'All Channels'
                  : f === 'twilio_voice'
                    ? 'Real PSTN'
                    : f === 'browser'
                      ? 'Browser Test'
                      : 'REST API'}
              </button>
            ))}
          </div>

          <div className="mt-4 max-h-[540px] space-y-2 overflow-y-auto pr-1">
            {filtered.length === 0 ? (
              <p className="py-10 text-center text-sm text-muted">No recorded calls in this channel.</p>
            ) : (
              filtered.map((c) => {
                const selected = c.session_uuid === selectedId;
                return (
                  <button
                    key={c.session_uuid}
                    type="button"
                    onClick={() => setSelectedId(c.session_uuid)}
                    className={`w-full cursor-pointer rounded-lg border p-3 text-left ${
                      selected
                        ? 'border-teal bg-teal/5'
                        : 'border-line bg-canvas hover:border-slate-300'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      {c.is_real_telephone_call ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-blue-100 px-2 py-0.5 text-[11px] font-semibold text-cobalt">
                          <PhoneCall className="h-3 w-3" />
                          Real PSTN Call
                        </span>
                      ) : c.channel === 'browser' ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-900">
                          <Cpu className="h-3 w-3" />
                          Local Browser Test
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded-full bg-slate-200 px-2 py-0.5 text-[11px] font-semibold text-slate-700">
                          REST API
                        </span>
                      )}
                      <span className="font-mono text-[11px] text-muted">{c.status}</span>
                    </div>

                    <div className="mt-1.5 text-sm font-semibold text-ink">
                      {c.caller_name || c.caller_phone || c.business_slug}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                      <span>{c.business_slug}</span>
                      <span className="font-mono">
                        {c.duration_seconds !== null ? `${c.duration_seconds}s` : c.llm_model}
                      </span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </section>

        {/* RIGHT: Transcript, Tool Trace & Turn Latencies */}
        <section className="rounded-xl border border-line bg-surface p-5 xl:col-span-7">
          {!detail ? (
            <div className="flex h-full min-h-[320px] items-center justify-center text-sm text-muted">
              Select a call session on the left to inspect its transcript, tool executions, and latency trace.
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line pb-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="font-display text-lg font-semibold text-ink">
                      {detail.business_slug}
                    </h2>
                    <span className="rounded-full bg-canvas px-2.5 py-0.5 font-mono text-xs text-muted border border-line">
                      {detail.channel}
                    </span>
                  </div>
                  <p className="mt-1 font-mono text-xs text-muted break-all">
                    Session: {detail.session_uuid}
                    {detail.external_call_sid ? ` · CallSid: ${detail.external_call_sid}` : ''}
                  </p>
                </div>

                {avgSelectedLlmMs !== null && (
                  <div className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-canvas px-3 py-1.5 font-mono text-xs font-semibold text-ink">
                    <Activity className="h-3.5 w-3.5 text-teal" />
                    Mean LLM: {avgSelectedLlmMs} ms
                  </div>
                )}
              </div>

              {detail.summary && (
                <div className="rounded-lg border border-line bg-canvas p-3 text-xs leading-relaxed text-ink">
                  <span className="font-semibold">Call Summary:</span> {detail.summary}
                </div>
              )}

              {Object.keys(detail.collected_state || {}).length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(detail.collected_state)
                    .filter(([, val]) => val !== null && val !== undefined && String(val) !== '')
                    .map(([key, val]) => (
                      <span
                        key={key}
                        className="rounded-md border border-line bg-canvas px-2.5 py-1 font-mono text-[11px] text-ink"
                      >
                        {key}={String(val)}
                      </span>
                    ))}
                </div>
              )}

              <div className="max-h-[420px] space-y-2.5 overflow-y-auto pr-1">
                {detail.turns.map((turn) => (
                  <div
                    key={turn.turn_index}
                    className={`rounded-lg border p-3 text-sm ${
                      turn.role === 'user'
                        ? 'border-blue-200 bg-blue-50/70'
                        : turn.role === 'tool'
                          ? 'border-slate-200 bg-slate-50 font-mono text-xs'
                          : 'border-line bg-surface'
                    }`}
                  >
                    <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                      <span className="inline-flex items-center gap-1.5 font-semibold text-ink">
                        {turn.role === 'user' ? (
                          <User className="h-3.5 w-3.5 text-cobalt" />
                        ) : turn.role === 'tool' ? (
                          <Terminal className="h-3.5 w-3.5 text-teal" />
                        ) : (
                          <Bot className="h-3.5 w-3.5 text-teal" />
                        )}
                        {turn.role === 'tool'
                          ? `Tool Result: ${turn.tool_name || 'booking_engine'}`
                          : turn.role === 'user'
                            ? 'Caller'
                            : 'VoxFlow AI Receptionist'}
                      </span>

                      <span className="font-mono text-[11px]">
                        {[
                          turn.stt_latency_ms !== null ? `STT ${turn.stt_latency_ms}ms` : null,
                          turn.llm_latency_ms !== null ? `LLM ${turn.llm_latency_ms}ms` : null,
                          turn.tts_latency_ms !== null ? `TTS ${turn.tts_latency_ms}ms` : null,
                          turn.latency_ms !== null ? `Total ${turn.latency_ms}ms` : null,
                        ]
                          .filter(Boolean)
                          .join(' · ')}
                      </span>
                    </div>
                    <p className="whitespace-pre-wrap leading-relaxed text-ink">{turn.content}</p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
