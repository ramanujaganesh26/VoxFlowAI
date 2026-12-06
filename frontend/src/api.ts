import type {
  AppointmentOut,
  AvailabilityCheckResponse,
  BusinessHourOut,
  BusinessHourUpdate,
  BusinessOut,
  CallSessionDetailOut,
  CallSessionOut,
  HealthResponse,
  OutboundTestCallResponse,
  ServiceCreatePayload,
  ServiceOut,
  TwilioCallLiveState,
  TwilioStatusResponse,
  VoiceSessionEndResponse,
  VoiceSessionStartResponse,
  VoiceTranscriptionResponse,
  VoiceTurnResponse,
} from './types';

export class ApiError extends Error {
  status: number;
  errorCode?: string;

  constructor(status: number, message: string, errorCode?: string) {
    super(message);
    this.status = status;
    this.errorCode = errorCode;
  }
}

async function requestJson<T>(
  path: string,
  options: RequestInit = {},
  adminApiKey?: string,
): Promise<T> {
  const headers = new Headers(options.headers);
  if (
    options.body &&
    !(options.body instanceof FormData) &&
    !headers.has('Content-Type')
  ) {
    headers.set('Content-Type', 'application/json');
  }
  const trimmedKey = adminApiKey?.trim();
  if (trimmedKey) {
    headers.set('X-API-Key', trimmedKey);
  }

  const response = await fetch(path, { ...options, headers });
  const contentType = response.headers.get('content-type') || '';
  const data = contentType.includes('application/json')
    ? await response.json().catch(() => null)
    : await response.text().catch(() => null);

  if (!response.ok) {
    const detail =
      (data && typeof data === 'object' && 'detail' in data && String(data.detail)) ||
      (typeof data === 'string' && data) ||
      `Request failed (${response.status})`;
    const errorCode =
      data && typeof data === 'object' && 'error_code' in data
        ? String(data.error_code)
        : undefined;
    throw new ApiError(response.status, detail, errorCode);
  }
  return data as T;
}

export const voxflowApi = {
  getHealth: () => requestJson<HealthResponse>('/api/v1/health'),

  getTwilioStatus: () => requestJson<TwilioStatusResponse>('/api/v1/twilio/status'),

  listBusinesses: () => requestJson<BusinessOut[]>('/api/v1/businesses'),

  getBusinessHours: (slug: string) =>
    requestJson<BusinessHourOut[]>(`/api/v1/businesses/${encodeURIComponent(slug)}/hours`),

  updateBusinessHours: (
    slug: string,
    updates: BusinessHourUpdate[],
    adminApiKey?: string,
  ) =>
    requestJson<BusinessHourOut[]>(
      `/api/v1/businesses/${encodeURIComponent(slug)}/hours`,
      { method: 'PUT', body: JSON.stringify(updates) },
      adminApiKey,
    ),

  upsertService: (
    slug: string,
    payload: ServiceCreatePayload,
    adminApiKey?: string,
  ) =>
    requestJson<ServiceOut>(
      `/api/v1/businesses/${encodeURIComponent(slug)}/services`,
      { method: 'POST', body: JSON.stringify(payload) },
      adminApiKey,
    ),

  checkAvailability: (payload: {
    business_slug?: string;
    service: string;
    date: string;
    preferred_time?: string | null;
  }) =>
    requestJson<AvailabilityCheckResponse>('/api/v1/appointments/availability', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listAppointments: (
    params: {
      business_slug?: string;
      booking_reference?: string;
      customer_name?: string;
      date?: string;
      include_cancelled?: boolean;
    },
    adminApiKey?: string,
  ) => {
    const search = new URLSearchParams();
    if (params.business_slug) search.set('business_slug', params.business_slug);
    if (params.booking_reference) search.set('booking_reference', params.booking_reference);
    if (params.customer_name) search.set('customer_name', params.customer_name);
    if (params.date) search.set('date', params.date);
    if (params.include_cancelled !== undefined) {
      search.set('include_cancelled', String(params.include_cancelled));
    }
    const qs = search.toString();
    return requestJson<AppointmentOut[]>(
      `/api/v1/appointments${qs ? `?${qs}` : ''}`,
      {},
      adminApiKey,
    );
  },

  createAppointment: (
    payload: {
      business_slug: string;
      customer_name: string;
      customer_phone?: string | null;
      service: string;
      date: string;
      start_time: string;
      confirmed_by_caller: boolean;
      notes?: string | null;
    },
    adminApiKey?: string,
  ) =>
    requestJson<AppointmentOut>(
      '/api/v1/appointments',
      { method: 'POST', body: JSON.stringify(payload) },
      adminApiKey,
    ),

  rescheduleAppointment: (
    bookingReference: string,
    payload: {
      new_date: string;
      new_start_time: string;
      confirmed_by_caller: boolean;
      reason?: string;
    },
    adminApiKey?: string,
  ) =>
    requestJson<AppointmentOut>(
      `/api/v1/appointments/${encodeURIComponent(bookingReference)}/reschedule`,
      { method: 'POST', body: JSON.stringify(payload) },
      adminApiKey,
    ),

  cancelAppointment: (
    bookingReference: string,
    payload: { confirmed_by_caller: boolean; reason?: string },
    adminApiKey?: string,
  ) =>
    requestJson<AppointmentOut>(
      `/api/v1/appointments/${encodeURIComponent(bookingReference)}/cancel`,
      { method: 'POST', body: JSON.stringify(payload) },
      adminApiKey,
    ),

  startVoiceSession: (
    payload: {
      business_slug: string;
      channel: 'browser' | 'api';
      caller_name?: string | null;
    },
    adminApiKey?: string,
  ) =>
    requestJson<VoiceSessionStartResponse>(
      '/api/v1/voice/sessions',
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
      adminApiKey,
    ),

  sendVoiceTurn: (
    sessionUuid: string,
    payload: {
      message: string;
      turn_sequence: number;
      stt_latency_ms?: number | null;
    },
    adminApiKey?: string,
  ) =>
    requestJson<VoiceTurnResponse>(
      `/api/v1/voice/sessions/${encodeURIComponent(sessionUuid)}/turns`,
      { method: 'POST', body: JSON.stringify(payload) },
      adminApiKey,
    ),

  recordTtsLatency: (
    sessionUuid: string,
    turnIndex: number,
    ttsLatencyMs: number,
    adminApiKey?: string,
  ) =>
    requestJson<{ ok: boolean }>(
      `/api/v1/voice/sessions/${encodeURIComponent(sessionUuid)}/turns/${turnIndex}/tts-latency`,
      { method: 'POST', body: JSON.stringify({ tts_latency_ms: ttsLatencyMs }) },
      adminApiKey,
    ),

  transcribeAudio: (blob: Blob, filename = 'mic_turn.webm', adminApiKey?: string) => {
    const form = new FormData();
    form.append('file', blob, filename);
    return requestJson<VoiceTranscriptionResponse>(
      '/api/v1/voice/transcribe',
      {
        method: 'POST',
        body: form,
      },
      adminApiKey,
    );
  },

  endVoiceSession: (
    sessionUuid: string,
    reason = 'caller_ended',
    adminApiKey?: string,
  ) =>
    requestJson<VoiceSessionEndResponse>(
      `/api/v1/voice/sessions/${encodeURIComponent(sessionUuid)}/end`,
      { method: 'POST', body: JSON.stringify({ reason }) },
      adminApiKey,
    ),

  placeOutboundTestCall: (
    payload: { to_number: string; business_slug: string },
    adminApiKey?: string,
  ) =>
    requestJson<OutboundTestCallResponse>(
      '/api/v1/twilio/voice/outbound-test',
      { method: 'POST', body: JSON.stringify(payload) },
      adminApiKey,
    ),

  getTwilioLiveState: (callSid: string, adminApiKey?: string) =>
    requestJson<TwilioCallLiveState>(
      `/api/v1/twilio/voice/calls/${encodeURIComponent(callSid)}`,
      {},
      adminApiKey,
    ),

  hangupTwilioCall: (callSid: string, adminApiKey?: string) =>
    requestJson<Record<string, unknown>>(
      `/api/v1/twilio/voice/calls/${encodeURIComponent(callSid)}/hangup`,
      { method: 'POST' },
      adminApiKey,
    ),

  listCalls: (limit = 50, adminApiKey?: string) =>
    requestJson<CallSessionOut[]>(
      `/api/v1/calls?limit=${limit}`,
      {},
      adminApiKey,
    ),

  getCallDetail: (identifier: string, adminApiKey?: string) =>
    requestJson<CallSessionDetailOut>(
      `/api/v1/calls/${encodeURIComponent(identifier)}`,
      {},
      adminApiKey,
    ),
};
