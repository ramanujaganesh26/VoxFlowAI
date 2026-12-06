import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AudioWaveform,
  BookOpen,
  CalendarDays,
  ExternalLink,
  KeyRound,
  PhoneCall,
  RefreshCw,
  Settings2,
} from 'lucide-react';
import { voxflowApi } from './api';
import { AppointmentsView } from './components/AppointmentsView';
import { BusinessConfigView } from './components/BusinessConfigView';
import { CallsAnalyticsView } from './components/CallsAnalyticsView';
import { LiveDeskView } from './components/LiveDeskView';
import type { BusinessOut, HealthResponse, TwilioStatusResponse } from './types';

type TabKey = 'desk' | 'appointments' | 'calls' | 'business';

const NAV_ITEMS: Array<{ key: TabKey; label: string; icon: typeof AudioWaveform }> = [
  { key: 'desk', label: 'Live Desk & Voice', icon: AudioWaveform },
  { key: 'appointments', label: 'Appointments', icon: CalendarDays },
  { key: 'calls', label: 'Call Logs & Analytics', icon: PhoneCall },
  { key: 'business', label: 'Services & Hours', icon: Settings2 },
];

export default function App() {
  const [activeTab, setActiveTab] = useState<TabKey>('desk');
  const [businesses, setBusinesses] = useState<BusinessOut[]>([]);
  const [activeSlug, setActiveSlug] = useState<string>('aarogya-clinic');
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [twilioStatus, setTwilioStatus] = useState<TwilioStatusResponse | null>(null);
  const [adminApiKey, setAdminApiKey] = useState<string>('');
  const [showKeyModal, setShowKeyModal] = useState(false);
  const [keyDraft, setKeyDraft] = useState('');
  const [refreshSignal, setRefreshSignal] = useState(0);

  const loadBootstrap = useCallback(async () => {
    const [healthRes, twilioRes, bizRes] = await Promise.allSettled([
      voxflowApi.getHealth(),
      voxflowApi.getTwilioStatus(),
      voxflowApi.listBusinesses(),
    ]);
    if (healthRes.status === 'fulfilled') setHealth(healthRes.value);
    if (twilioRes.status === 'fulfilled') setTwilioStatus(twilioRes.value);
    if (bizRes.status === 'fulfilled') {
      setBusinesses(bizRes.value);
      if (bizRes.value.length > 0 && !bizRes.value.some((b) => b.slug === activeSlug)) {
        setActiveSlug(bizRes.value[0].slug);
      }
    }
  }, [activeSlug]);

  useEffect(() => {
    void loadBootstrap();
  }, [loadBootstrap]);

  const saveAdminKey = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = keyDraft.trim();
    setAdminApiKey(cleaned);
    setShowKeyModal(false);
    setRefreshSignal((s) => s + 1);
  };

  return (
    <div className="flex min-h-screen flex-col bg-canvas text-ink lg:flex-row">
      {/* Marine Ink Navigation Rail */}
      <aside className="flex flex-col justify-between bg-rail text-slate-100 lg:w-64 lg:shrink-0">
        <div>
          <div className="flex items-center justify-between border-b border-white/10 px-5 py-4">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-teal text-white">
                <AudioWaveform className="h-5 w-5" />
              </div>
              <div>
                <div className="font-display text-base font-bold tracking-tight text-white">
                  VoxFlow AI
                </div>
                <div className="text-[11px] text-slate-300">Voice Reception Console</div>
              </div>
            </div>
          </div>

          {/* Primary Navigation */}
          <nav className="flex gap-1 overflow-x-auto px-3 py-3 lg:flex-col lg:space-y-1">
            {NAV_ITEMS.map(({ key, label, icon: Icon }) => {
              const active = activeTab === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setActiveTab(key)}
                  className={`flex shrink-0 cursor-pointer items-center gap-2.5 rounded-lg px-3 py-2.5 text-sm font-medium ${
                    active
                      ? 'bg-teal text-white'
                      : 'text-slate-300 hover:bg-rail-soft hover:text-white'
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  <span>{label}</span>
                </button>
              );
            })}
          </nav>
        </div>

        {/* Live Runtime Readiness Panel */}
        <div className="hidden space-y-3 border-t border-white/10 p-4 text-xs lg:block">
          <div className="flex items-center justify-between text-slate-300">
            <span className="font-semibold">System Readiness</span>
            <button
              type="button"
              onClick={() => void loadBootstrap()}
              title="Refresh system health"
              className="cursor-pointer rounded p-1 text-slate-300 hover:bg-rail-soft hover:text-white"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          </div>

          <div className="space-y-2 rounded-lg bg-rail-soft p-3 text-[11px]">
            <div className="flex items-center justify-between">
              <span className="text-slate-300">LLM ({health?.llm_model || 'ollama'})</span>
              <span
                className={`font-mono font-semibold ${
                  health?.ollama_reachable && health?.ollama_model_available
                    ? 'text-emerald-300'
                    : 'text-amber-300'
                }`}
              >
                {health?.ollama_reachable ? 'online' : 'offline'}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-slate-300">SQLite Ledger</span>
              <span
                className={`font-mono font-semibold ${
                  health === null
                    ? 'text-amber-300'
                    : health.database_ok
                      ? 'text-emerald-300'
                      : 'text-red-300'
                }`}
              >
                {health === null ? 'checking' : health.database_ok ? 'connected' : 'error'}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-slate-300">Twilio Webhook Auth</span>
              <span
                className={`font-mono font-semibold ${
                  twilioStatus?.validate_signature ? 'text-emerald-300' : 'text-amber-300'
                }`}
              >
                {twilioStatus?.validate_signature ? 'enforced' : 'disabled'}
              </span>
            </div>
          </div>

          <div className="flex flex-col gap-1.5 pt-1">
            <button
              type="button"
              onClick={() => {
                setKeyDraft(adminApiKey);
                setShowKeyModal(true);
              }}
              className="flex cursor-pointer items-center justify-between rounded-lg border border-white/15 px-3 py-2 text-xs text-slate-200 hover:bg-rail-soft"
            >
              <span className="inline-flex items-center gap-1.5">
                <KeyRound className="h-3.5 w-3.5" />
                Admin API Key
              </span>
              <span className="font-mono text-[10px] text-slate-300">
                {adminApiKey ? 'configured' : 'optional'}
              </span>
            </button>
            <div className="flex gap-2">
              <a
                href="/voice-test"
                className="inline-flex flex-1 items-center justify-center gap-1 whitespace-nowrap rounded-lg bg-rail-soft px-2 py-1.5 text-[11px] text-slate-200 hover:text-white"
              >
                Standalone UI
                <ExternalLink className="h-3 w-3 shrink-0" />
              </a>
              <a
                href="/docs"
                className="inline-flex flex-1 items-center justify-center gap-1 whitespace-nowrap rounded-lg bg-rail-soft px-2 py-1.5 text-[11px] text-slate-200 hover:text-white"
              >
                <BookOpen className="h-3 w-3 shrink-0" />
                Swagger
              </a>
            </div>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <main className="flex-1">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-surface px-6 py-4">
          <div>
            <h1 className="font-display text-xl font-bold text-ink">
              {NAV_ITEMS.find((i) => i.key === activeTab)?.label}
            </h1>
            <p className="text-xs text-muted">
              Timezone: {health?.timezone || 'Asia/Kolkata'} · Local Brain:{' '}
              {health?.llm_model || 'qwen2.5:7b'}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <select
              aria-label="Active business profile"
              value={activeSlug}
              onChange={(e) => setActiveSlug(e.target.value)}
              className="rounded-lg border border-line bg-canvas px-3 py-1.5 text-xs font-semibold text-ink"
            >
              {businesses.map((b) => (
                <option key={b.slug} value={b.slug}>
                  {b.name}
                </option>
              ))}
            </select>

            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium ${
                health?.status === 'ok'
                  ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                  : 'border-amber-200 bg-amber-50 text-amber-800'
              }`}
            >
              <Activity className="h-3.5 w-3.5" />
              {health?.status === 'ok' ? 'Backend Ready' : 'Checking Backend'}
            </span>
          </div>
        </header>

        <div className="mx-auto max-w-7xl p-5 lg:p-7">
          {activeTab === 'desk' && (
            <LiveDeskView
              businesses={businesses}
              activeSlug={activeSlug}
              onSelectSlug={setActiveSlug}
              health={health}
              twilioStatus={twilioStatus}
              adminApiKey={adminApiKey}
              onRequireAdminKey={() => setShowKeyModal(true)}
              onBookingCreated={() => setRefreshSignal((s) => s + 1)}
            />
          )}

          {activeTab === 'appointments' && (
            <AppointmentsView
              businesses={businesses}
              activeSlug={activeSlug}
              adminApiKey={adminApiKey}
              onRequireAdminKey={() => setShowKeyModal(true)}
              refreshSignal={refreshSignal}
            />
          )}

          {activeTab === 'calls' && (
            <CallsAnalyticsView
              adminApiKey={adminApiKey}
              onRequireAdminKey={() => setShowKeyModal(true)}
              refreshSignal={refreshSignal}
            />
          )}

          {activeTab === 'business' && (
            <BusinessConfigView
              businesses={businesses}
              activeSlug={activeSlug}
              onSelectSlug={setActiveSlug}
              adminApiKey={adminApiKey}
              onRequireAdminKey={() => setShowKeyModal(true)}
              onBusinessUpdated={loadBootstrap}
            />
          )}
        </div>
      </main>

      {/* Admin API Key Modal (when REQUIRE_ADMIN_AUTH=true) */}
      {showKeyModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form
            onSubmit={saveAdminKey}
            className="w-full max-w-md rounded-xl border border-line bg-surface p-5 shadow-lg"
          >
            <h2 className="font-display text-lg font-semibold text-ink">
              Configure Admin X-API-Key
            </h2>
            <p className="mt-1 text-xs text-muted">
              Required when <code>REQUIRE_ADMIN_AUTH=true</code> in <code>.env</code>. Kept strictly in memory for this page session only (never persisted to disk or web storage).
            </p>
            <input
              type="password"
              value={keyDraft}
              onChange={(e) => setKeyDraft(e.target.value)}
              placeholder="Paste ADMIN_API_KEY"
              className="mt-3 w-full rounded-lg border border-line bg-canvas px-3 py-2 font-mono text-sm"
            />
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowKeyModal(false)}
                className="cursor-pointer rounded-lg border border-line px-3.5 py-2 text-xs font-semibold text-muted hover:text-ink"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="cursor-pointer rounded-lg bg-teal px-4 py-2 text-xs font-semibold text-white hover:bg-teal-hover"
              >
                Save Key
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
