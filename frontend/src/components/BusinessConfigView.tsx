import { useCallback, useEffect, useState } from 'react';
import { Clock, PlusCircle, Save, ShieldCheck } from 'lucide-react';
import { ApiError, voxflowApi } from '../api';
import type { BusinessHourOut, BusinessOut } from '../types';

interface BusinessConfigViewProps {
  businesses: BusinessOut[];
  activeSlug: string;
  onSelectSlug: (slug: string) => void;
  adminApiKey: string;
  onRequireAdminKey: () => void;
  onBusinessUpdated: () => Promise<void>;
}

export function BusinessConfigView({
  businesses,
  activeSlug,
  onSelectSlug,
  adminApiKey,
  onRequireAdminKey,
  onBusinessUpdated,
}: BusinessConfigViewProps) {
  const business = businesses.find((b) => b.slug === activeSlug) || businesses[0] || null;
  const [hours, setHours] = useState<BusinessHourOut[]>([]);
  const [savingHours, setSavingHours] = useState(false);
  const [hoursFeedback, setHoursFeedback] = useState<string | null>(null);

  // Service Form
  const [svcCode, setSvcCode] = useState('');
  const [svcName, setSvcName] = useState('');
  const [svcDesc, setSvcDesc] = useState('');
  const [svcDuration, setSvcDuration] = useState(30);
  const [svcBuffer, setSvcBuffer] = useState(5);
  const [svcPrice, setSvcPrice] = useState('');
  const [savingSvc, setSavingSvc] = useState(false);
  const [svcFeedback, setSvcFeedback] = useState<string | null>(null);

  const loadHours = useCallback(async () => {
    try {
      const items = await voxflowApi.getBusinessHours(activeSlug);
      setHours(items);
    } catch {
      setHours([]);
    }
  }, [activeSlug]);

  useEffect(() => {
    void loadHours();
  }, [loadHours]);

  const handleSaveHours = async () => {
    setSavingHours(true);
    setHoursFeedback(null);
    try {
      const updates = hours.map((h) => ({
        day_of_week: h.day_of_week,
        is_closed: h.is_closed,
        open_time: h.is_closed ? null : h.open_time,
        close_time: h.is_closed ? null : h.close_time,
        break_start: h.is_closed ? null : h.break_start || null,
        break_end: h.is_closed ? null : h.break_end || null,
      }));
      const saved = await voxflowApi.updateBusinessHours(activeSlug, updates, adminApiKey);
      setHours(saved);
      setHoursFeedback('Weekly operating hours saved to SQLite.');
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) onRequireAdminKey();
      setHoursFeedback(err instanceof Error ? err.message : 'Failed to save operating hours.');
    } finally {
      setSavingHours(false);
    }
  };

  const handleUpsertService = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!svcCode.trim() || !svcName.trim()) return;
    setSavingSvc(true);
    setSvcFeedback(null);
    try {
      await voxflowApi.upsertService(
        activeSlug,
        {
          code: svcCode.trim().toLowerCase(),
          name: svcName.trim(),
          description: svcDesc.trim(),
          duration_minutes: Number(svcDuration),
          buffer_minutes: Number(svcBuffer),
          price_display: svcPrice.trim() || null,
          is_active: true,
        },
        adminApiKey,
      );
      setSvcFeedback(`Saved service "${svcName.trim()}" to ${activeSlug}.`);
      setSvcCode('');
      setSvcName('');
      setSvcDesc('');
      setSvcPrice('');
      await onBusinessUpdated();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) onRequireAdminKey();
      setSvcFeedback(err instanceof Error ? err.message : 'Failed to save service.');
    } finally {
      setSavingSvc(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Top Profile Banner */}
      {business && (
        <section className="rounded-xl border border-line bg-surface p-5">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="max-w-3xl">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="font-display text-xl font-semibold text-ink">{business.name}</h2>
                <span className="rounded-full border border-line bg-canvas px-2.5 py-0.5 text-xs font-medium text-muted">
                  {business.business_type}
                </span>
                <span className="rounded-full border border-line bg-canvas px-2.5 py-0.5 font-mono text-xs text-muted">
                  {business.timezone}
                </span>
                {business.administrative_only && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-800 border border-emerald-200">
                    <ShieldCheck className="h-3.5 w-3.5" />
                    Administrative Scheduling Guardrail Active
                  </span>
                )}
              </div>
              <p className="mt-2 rounded-lg border border-line bg-canvas p-3 text-sm text-ink">
                <span className="font-semibold">AI Disclosure Greeting: </span>
                &ldquo;{business.greeting_disclosure}&rdquo;
              </p>
            </div>

            <div>
              <label htmlFor="cfg-biz" className="mb-1 block text-xs font-medium text-muted">
                Select Business Profile
              </label>
              <select
                id="cfg-biz"
                value={activeSlug}
                onChange={(e) => onSelectSlug(e.target.value)}
                className="rounded-lg border border-line bg-surface px-3 py-2 text-sm font-medium text-ink"
              >
                {businesses.map((b) => (
                  <option key={b.slug} value={b.slug}>
                    {b.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </section>
      )}

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        {/* Service Catalog */}
        <section className="rounded-xl border border-line bg-surface p-5 xl:col-span-6">
          <h3 className="font-display text-lg font-semibold text-ink">Service Catalog</h3>
          <p className="text-sm text-muted">
            Services exposed directly to ReceptionistAgent tools and deterministic slot computation.
          </p>

          <div className="mt-4 space-y-2.5">
            {(business?.services || []).map((svc) => (
              <div
                key={svc.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-canvas p-3"
              >
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-ink">{svc.name}</span>
                    <span className="font-mono text-xs text-muted">{svc.code}</span>
                  </div>
                  {svc.description && <p className="mt-0.5 text-xs text-muted">{svc.description}</p>}
                </div>
                <div className="text-right font-mono text-xs text-ink">
                  <div>
                    {svc.duration_minutes}m + {svc.buffer_minutes}m buffer
                  </div>
                  {svc.price_display && <div className="text-teal font-semibold">{svc.price_display}</div>}
                </div>
              </div>
            ))}
          </div>

          <form onSubmit={(e) => void handleUpsertService(e)} className="mt-5 space-y-3 border-t border-line pt-4">
            <div className="text-sm font-semibold text-ink">Add or Update Service</div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <input
                required
                minLength={2}
                type="text"
                placeholder="Code slug (e.g. dental-checkup)"
                value={svcCode}
                onChange={(e) => setSvcCode(e.target.value)}
                className="rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm"
              />
              <input
                required
                minLength={2}
                type="text"
                placeholder="Display name"
                value={svcName}
                onChange={(e) => setSvcName(e.target.value)}
                className="rounded-lg border border-line bg-surface px-3 py-2 text-sm"
              />
            </div>
            <input
              type="text"
              placeholder="Short description for caller & agent guidance"
              value={svcDesc}
              onChange={(e) => setSvcDesc(e.target.value)}
              className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm"
            />
            <div className="grid grid-cols-3 gap-3">
              <div>
                <label className="mb-1 block text-[11px] font-medium text-muted">Duration (min)</label>
                <input
                  type="number"
                  min={5}
                  max={480}
                  value={svcDuration}
                  onChange={(e) => setSvcDuration(Number(e.target.value))}
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-muted">Buffer (min)</label>
                <input
                  type="number"
                  min={0}
                  max={120}
                  value={svcBuffer}
                  onChange={(e) => setSvcBuffer(Number(e.target.value))}
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-muted">Fee display</label>
                <input
                  type="text"
                  placeholder="INR 600"
                  value={svcPrice}
                  onChange={(e) => setSvcPrice(e.target.value)}
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm"
                />
              </div>
            </div>
            <button
              type="submit"
              disabled={savingSvc}
              className="inline-flex cursor-pointer items-center gap-2 rounded-lg bg-rail px-4 py-2 text-sm font-semibold text-white hover:bg-rail-soft disabled:opacity-50"
            >
              <PlusCircle className="h-4 w-4" />
              {savingSvc ? 'Saving...' : 'Save Service'}
            </button>
            {svcFeedback && <p className="text-xs font-medium text-ink">{svcFeedback}</p>}
          </form>
        </section>

        {/* Weekly Operating Hours */}
        <section className="rounded-xl border border-line bg-surface p-5 xl:col-span-6">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
            <div>
              <h3 className="flex items-center gap-2 font-display text-lg font-semibold text-ink">
                <Clock className="h-4 w-4 text-teal" />
                Weekly Operating Hours
              </h3>
              <p className="text-sm text-muted">
                Controls valid slots and lunch break windows checked by BookingEngine.
              </p>
            </div>
            <button
              type="button"
              disabled={savingHours}
              onClick={() => void handleSaveHours()}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-teal px-3.5 py-2 text-xs font-semibold text-white hover:bg-teal-hover disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              {savingHours ? 'Saving...' : 'Save Hours'}
            </button>
          </div>

          <div className="mt-4 space-y-2">
            {hours.map((day, idx) => (
              <div
                key={day.day_of_week}
                className="grid grid-cols-1 gap-2 rounded-lg border border-line bg-canvas p-2.5 sm:grid-cols-12 sm:items-center"
              >
                <div className="text-sm font-semibold text-ink sm:col-span-3">{day.day_name}</div>
                <label className="flex cursor-pointer items-center gap-1.5 text-xs text-muted sm:col-span-2">
                  <input
                    type="checkbox"
                    checked={day.is_closed}
                    onChange={(e) => {
                      const next = [...hours];
                      next[idx] = { ...day, is_closed: e.target.checked };
                      setHours(next);
                    }}
                    className="h-4 w-4 accent-teal"
                  />
                  Closed
                </label>

                {!day.is_closed ? (
                  <div className="flex flex-wrap items-center gap-2 sm:col-span-7">
                    <input
                      type="time"
                      value={(day.open_time || '09:00').slice(0, 5)}
                      onChange={(e) => {
                        const next = [...hours];
                        next[idx] = { ...day, open_time: e.target.value };
                        setHours(next);
                      }}
                      className="rounded border border-line bg-surface px-2 py-1 font-mono text-xs"
                    />
                    <span className="text-xs text-muted">to</span>
                    <input
                      type="time"
                      value={(day.close_time || '19:00').slice(0, 5)}
                      onChange={(e) => {
                        const next = [...hours];
                        next[idx] = { ...day, close_time: e.target.value };
                        setHours(next);
                      }}
                      className="rounded border border-line bg-surface px-2 py-1 font-mono text-xs"
                    />
                  </div>
                ) : (
                  <div className="text-xs text-muted sm:col-span-7">Closed all day</div>
                )}
              </div>
            ))}
          </div>
          {hoursFeedback && <p className="mt-3 text-xs font-medium text-ink">{hoursFeedback}</p>}
        </section>
      </div>
    </div>
  );
}
