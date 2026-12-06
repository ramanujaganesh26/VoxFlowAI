import { useCallback, useEffect, useState } from 'react';
import {
  Calendar,
  CalendarCheck2,
  Clock,
  RefreshCw,
  Search,
  XCircle,
} from 'lucide-react';
import { ApiError, voxflowApi } from '../api';
import type {
  AppointmentOut,
  AvailabilityCheckResponse,
  BusinessOut,
} from '../types';

interface AppointmentsViewProps {
  businesses: BusinessOut[];
  activeSlug: string;
  adminApiKey: string;
  onRequireAdminKey: () => void;
  refreshSignal: number;
}

function getDefaultDateString(): string {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  if (d.getDay() === 0) d.setDate(d.getDate() + 1);
  return d.toISOString().slice(0, 10);
}

export function AppointmentsView({
  businesses,
  activeSlug,
  adminApiKey,
  onRequireAdminKey,
  refreshSignal,
}: AppointmentsViewProps) {
  const activeBusiness =
    businesses.find((b) => b.slug === activeSlug) || businesses[0] || null;
  const activeServices = activeBusiness?.services.filter((s) => s.is_active) || [];

  const [appointments, setAppointments] = useState<AppointmentOut[]>([]);
  const [loadingList, setLoadingList] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [includeCancelled, setIncludeCancelled] = useState(false);

  // Availability & Manual Booking Inspector
  const [selectedService, setSelectedService] = useState<string>('');
  const [targetDate, setTargetDate] = useState<string>(getDefaultDateString);
  const [availability, setAvailability] = useState<AvailabilityCheckResponse | null>(null);
  const [checkingSlots, setCheckingSlots] = useState(false);
  const [slotError, setSlotError] = useState<string | null>(null);

  // Create form
  const [customerName, setCustomerName] = useState('');
  const [customerPhone, setCustomerPhone] = useState('');
  const [chosenStartTime, setChosenStartTime] = useState('');
  const [notes, setNotes] = useState('');
  const [callerConfirmed, setCallerConfirmed] = useState(false);
  const [bookingBusy, setBookingBusy] = useState(false);
  const [bookingFeedback, setBookingFeedback] = useState<string | null>(null);

  // Inline reschedule state
  const [rescheduleRef, setRescheduleRef] = useState<string | null>(null);
  const [rescheduleDate, setRescheduleDate] = useState<string>(getDefaultDateString);
  const [rescheduleTime, setRescheduleTime] = useState<string>('10:30');

  useEffect(() => {
    if (activeServices.length > 0 && !activeServices.some((s) => s.code === selectedService)) {
      setSelectedService(activeServices[0].code);
    }
  }, [activeServices, selectedService]);

  const loadAppointments = useCallback(async () => {
    setLoadingList(true);
    setListError(null);
    try {
      const items = await voxflowApi.listAppointments(
        {
          business_slug: activeSlug,
          include_cancelled: includeCancelled,
        },
        adminApiKey,
      );
      setAppointments(items);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onRequireAdminKey();
      }
      setListError(err instanceof Error ? err.message : 'Failed to load appointments.');
    } finally {
      setLoadingList(false);
    }
  }, [activeSlug, adminApiKey, includeCancelled, onRequireAdminKey]);

  useEffect(() => {
    void loadAppointments();
  }, [loadAppointments, refreshSignal]);

  const handleCheckAvailability = async () => {
    if (!selectedService || !targetDate) return;
    setCheckingSlots(true);
    setSlotError(null);
    try {
      const res = await voxflowApi.checkAvailability({
        business_slug: activeSlug,
        service: selectedService,
        date: targetDate,
      });
      setAvailability(res);
      if (res.available_slots.length > 0 && !chosenStartTime) {
        setChosenStartTime(res.available_slots[0].start_time.slice(0, 5));
      }
    } catch (err) {
      setSlotError(err instanceof Error ? err.message : 'Availability check failed.');
    } finally {
      setCheckingSlots(false);
    }
  };

  const handleCreateAppointment = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!customerName.trim() || !chosenStartTime || !selectedService) return;
    setBookingBusy(true);
    setBookingFeedback(null);
    try {
      const created = await voxflowApi.createAppointment(
        {
          business_slug: activeSlug,
          customer_name: customerName.trim(),
          customer_phone: customerPhone.trim() || null,
          service: selectedService,
          date: targetDate,
          start_time: chosenStartTime,
          confirmed_by_caller: callerConfirmed,
          notes: notes.trim() || null,
        },
        adminApiKey,
      );
      setBookingFeedback(`Created confirmed booking ${created.booking_reference}.`);
      setCustomerName('');
      setCustomerPhone('');
      setNotes('');
      setCallerConfirmed(false);
      await loadAppointments();
      await handleCheckAvailability();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onRequireAdminKey();
      }
      setBookingFeedback(
        err instanceof Error ? `Rejected: ${err.message}` : 'Booking creation failed.',
      );
    } finally {
      setBookingBusy(false);
    }
  };

  const handleCancelAppointment = async (ref: string) => {
    try {
      await voxflowApi.cancelAppointment(
        ref,
        { confirmed_by_caller: true, reason: 'Cancelled via VoxFlow dashboard' },
        adminApiKey,
      );
      await loadAppointments();
    } catch (err) {
      setListError(err instanceof Error ? err.message : 'Cancel failed.');
    }
  };

  const handleRescheduleSubmit = async (ref: string) => {
    try {
      await voxflowApi.rescheduleAppointment(
        ref,
        {
          new_date: rescheduleDate,
          new_start_time: rescheduleTime,
          confirmed_by_caller: true,
          reason: 'Rescheduled via VoxFlow dashboard',
        },
        adminApiKey,
      );
      setRescheduleRef(null);
      await loadAppointments();
    } catch (err) {
      setListError(err instanceof Error ? err.message : 'Reschedule failed.');
    }
  };

  const filtered = appointments.filter((a) => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return true;
    return (
      a.customer_name.toLowerCase().includes(q) ||
      a.booking_reference.toLowerCase().includes(q) ||
      a.service_name.toLowerCase().includes(q) ||
      (a.customer_phone || '').toLowerCase().includes(q)
    );
  });

  return (
    <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
      {/* LEFT: Confirmed & Cancelled Appointments Table */}
      <section className="rounded-xl border border-line bg-surface p-5 xl:col-span-7">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-4">
          <div>
            <h2 className="font-display text-lg font-semibold text-ink">
              SQLite Appointment Ledger
            </h2>
            <p className="text-sm text-muted">
              Real transactional bookings for {activeBusiness?.name || activeSlug}.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadAppointments()}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-line bg-canvas px-3 py-1.5 text-xs font-semibold text-ink hover:bg-slate-200/60"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingList ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Filter by reference (VF-...), customer, or service..."
              className="w-full rounded-lg border border-line bg-surface py-2 pl-9 pr-3 text-sm text-ink"
            />
          </div>
          <label className="flex cursor-pointer items-center gap-2 text-xs font-medium text-muted">
            <input
              type="checkbox"
              checked={includeCancelled}
              onChange={(e) => setIncludeCancelled(e.target.checked)}
              className="h-4 w-4 accent-teal"
            />
            Show cancelled
          </label>
        </div>

        {listError && (
          <div className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900">
            {listError}
          </div>
        )}

        <div className="mt-4 space-y-2.5">
          {filtered.length === 0 ? (
            <div className="rounded-lg border border-dashed border-line bg-canvas py-10 text-center text-sm text-muted">
              No appointments match the current filter.
            </div>
          ) : (
            filtered.map((appt) => (
              <div
                key={appt.booking_reference}
                className="rounded-lg border border-line bg-canvas p-3.5"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-semibold text-cobalt">
                        {appt.booking_reference}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                          appt.status === 'confirmed'
                            ? 'bg-emerald-100 text-emerald-800'
                            : 'bg-slate-200 text-slate-700'
                        }`}
                      >
                        {appt.status}
                      </span>
                    </div>
                    <div className="mt-1 text-sm font-semibold text-ink">
                      {appt.customer_name} — {appt.service_name}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-3 text-xs text-muted">
                      <span className="inline-flex items-center gap-1">
                        <Calendar className="h-3.5 w-3.5" />
                        {appt.local_date}
                      </span>
                      <span className="inline-flex items-center gap-1 font-mono">
                        <Clock className="h-3.5 w-3.5" />
                        {appt.local_start_time.slice(0, 5)} – {appt.local_end_time.slice(0, 5)}
                      </span>
                      {appt.customer_phone && <span className="font-mono">{appt.customer_phone}</span>}
                    </div>
                  </div>

                  {appt.status === 'confirmed' && (
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setRescheduleRef(
                            rescheduleRef === appt.booking_reference ? null : appt.booking_reference,
                          );
                          setRescheduleDate(appt.local_date);
                          setRescheduleTime(appt.local_start_time.slice(0, 5));
                        }}
                        className="cursor-pointer rounded-md border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-slate-100"
                      >
                        Reschedule
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleCancelAppointment(appt.booking_reference)}
                        className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-red-200 bg-red-50 px-2.5 py-1 text-xs font-medium text-crimson hover:bg-red-100"
                      >
                        <XCircle className="h-3.5 w-3.5" />
                        Cancel
                      </button>
                    </div>
                  )}
                </div>

                {rescheduleRef === appt.booking_reference && (
                  <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-line pt-3">
                    <div>
                      <label className="mb-1 block text-[11px] font-medium text-muted">New date</label>
                      <input
                        type="date"
                        value={rescheduleDate}
                        onChange={(e) => setRescheduleDate(e.target.value)}
                        className="rounded border border-line bg-surface px-2.5 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[11px] font-medium text-muted">New time</label>
                      <input
                        type="time"
                        value={rescheduleTime}
                        onChange={(e) => setRescheduleTime(e.target.value)}
                        className="rounded border border-line bg-surface px-2.5 py-1.5 text-xs"
                      />
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleRescheduleSubmit(appt.booking_reference)}
                      className="cursor-pointer rounded bg-teal px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-hover"
                    >
                      Save New Slot
                    </button>
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      </section>

      {/* RIGHT: Live Availability Check & Book Appointment */}
      <section className="rounded-xl border border-line bg-surface p-5 xl:col-span-5">
        <div className="border-b border-line pb-4">
          <h2 className="font-display text-lg font-semibold text-ink">
            Slot Inspector &amp; Manual Booking
          </h2>
          <p className="text-sm text-muted">
            Checks real database conflicts, breaks, and buffer windows before persisting.
          </p>
        </div>

        <div className="mt-4 space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="slot-service" className="mb-1 block text-xs font-medium text-muted">
                Service
              </label>
              <select
                id="slot-service"
                value={selectedService}
                onChange={(e) => setSelectedService(e.target.value)}
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
              >
                {activeServices.map((s) => (
                  <option key={s.code} value={s.code}>
                    {s.name} ({s.duration_minutes}m)
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="slot-date" className="mb-1 block text-xs font-medium text-muted">
                Target date
              </label>
              <input
                id="slot-date"
                type="date"
                value={targetDate}
                onChange={(e) => setTargetDate(e.target.value)}
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink"
              />
            </div>
          </div>

          <button
            type="button"
            disabled={checkingSlots || !selectedService}
            onClick={() => void handleCheckAvailability()}
            className="inline-flex w-full cursor-pointer items-center justify-center gap-2 rounded-lg border border-teal/30 bg-teal/10 px-4 py-2 text-sm font-semibold text-teal hover:bg-teal/15 disabled:opacity-50"
          >
            <CalendarCheck2 className="h-4 w-4" />
            {checkingSlots ? 'Checking SQLite Schedule...' : 'Check Real-Time Availability'}
          </button>

          {slotError && <p className="text-xs text-crimson">{slotError}</p>}

          {availability && (
            <div className="rounded-lg border border-line bg-canvas p-3">
              <div className="text-xs font-semibold text-ink">{availability.reason}</div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {availability.available_slots.length === 0 ? (
                  <span className="text-xs text-muted">No open slots on this date.</span>
                ) : (
                  availability.available_slots.slice(0, 12).map((slot) => {
                    const hm = slot.start_time.slice(0, 5);
                    const active = chosenStartTime === hm;
                    return (
                      <button
                        key={hm}
                        type="button"
                        onClick={() => setChosenStartTime(hm)}
                        className={`cursor-pointer rounded-md border px-2.5 py-1 font-mono text-xs font-medium ${
                          active
                            ? 'border-teal bg-teal text-white'
                            : 'border-line bg-surface text-ink hover:border-teal/50'
                        }`}
                      >
                        {slot.start_time_12h}
                      </button>
                    );
                  })
                )}
              </div>
            </div>
          )}

          <form onSubmit={(e) => void handleCreateAppointment(e)} className="space-y-3 border-t border-line pt-4">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="book-name" className="mb-1 block text-xs font-medium text-muted">
                  Customer name
                </label>
                <input
                  id="book-name"
                  required
                  minLength={2}
                  type="text"
                  value={customerName}
                  onChange={(e) => setCustomerName(e.target.value)}
                  placeholder="Full name"
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="book-phone" className="mb-1 block text-xs font-medium text-muted">
                  Phone (optional)
                </label>
                <input
                  id="book-phone"
                  type="tel"
                  value={customerPhone}
                  onChange={(e) => setCustomerPhone(e.target.value)}
                  placeholder="+91..."
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="book-time" className="mb-1 block text-xs font-medium text-muted">
                  Start time (24h HH:MM)
                </label>
                <input
                  id="book-time"
                  required
                  type="time"
                  value={chosenStartTime}
                  onChange={(e) => setChosenStartTime(e.target.value)}
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 font-mono text-sm"
                />
              </div>
              <div>
                <label htmlFor="book-notes" className="mb-1 block text-xs font-medium text-muted">
                  Notes (optional)
                </label>
                <input
                  id="book-notes"
                  type="text"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Administrative note"
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm"
                />
              </div>
            </div>

            <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-line bg-canvas px-3 py-2 text-xs text-ink">
              <input
                type="checkbox"
                checked={callerConfirmed}
                onChange={(e) => setCallerConfirmed(e.target.checked)}
                className="h-4 w-4 accent-teal"
              />
              <span>Explicit caller confirmation received (required by BookingEngine)</span>
            </label>

            <button
              type="submit"
              disabled={bookingBusy}
              className="w-full cursor-pointer rounded-lg bg-teal px-4 py-2.5 text-sm font-semibold text-white hover:bg-teal-hover disabled:opacity-50"
            >
              {bookingBusy ? 'Booking...' : 'Confirm & Create Appointment'}
            </button>

            {bookingFeedback && (
              <p className="text-xs font-medium text-ink">{bookingFeedback}</p>
            )}
          </form>
        </div>
      </section>
    </div>
  );
}
