export interface ServiceOut {
  id: number;
  code: string;
  name: string;
  description: string;
  duration_minutes: number;
  buffer_minutes: number;
  price_display: string | null;
  is_active: boolean;
}

export interface BusinessOut {
  id: number;
  slug: string;
  name: string;
  business_type: string;
  timezone: string;
  greeting_disclosure: string;
  administrative_only: boolean;
  slot_interval_minutes: number;
  max_advance_booking_days: number;
  max_concurrent_capacity: number;
  services: ServiceOut[];
}

export interface BusinessHourOut {
  day_of_week: number;
  day_name: string;
  is_closed: boolean;
  open_time: string | null;
  close_time: string | null;
  break_start: string | null;
  break_end: string | null;
}

export interface BusinessHourUpdate {
  day_of_week: number;
  is_closed: boolean;
  open_time: string | null;
  close_time: string | null;
  break_start: string | null;
  break_end: string | null;
}

export interface ServiceCreatePayload {
  code: string;
  name: string;
  description: string;
  duration_minutes: number;
  buffer_minutes: number;
  price_display: string | null;
  is_active: boolean;
}

export interface HealthResponse {
  status: string;
  app_name: string;
  database_ok: boolean;
  timezone: string;
  llm_provider: string;
  llm_model: string;
  ollama_reachable: boolean;
  ollama_model_available: boolean;
  timestamp_utc: string;
}

export interface TwilioStatusResponse {
  enabled: boolean;
  provider: string;
  validate_signature: boolean;
  voice_language: string;
  tts_voice: string;
  record_calls_by_default: boolean;
  public_base_url_configured: boolean;
  outbound_test_enabled: boolean;
  authorized_test_numbers_count: number;
  note: string;
}

export interface TimeSlotOut {
  date: string;
  start_time: string;
  end_time: string;
  start_time_12h: string;
  end_time_12h: string;
}

export interface AvailabilityCheckResponse {
  business_slug: string;
  business_name: string;
  timezone: string;
  service_code: string;
  service_name: string;
  duration_minutes: number;
  date: string;
  is_business_open: boolean;
  requested_time: string | null;
  is_requested_time_available: boolean | null;
  reason: string;
  available_slots: TimeSlotOut[];
  next_available_slots: TimeSlotOut[];
}

export interface AppointmentOut {
  id: number;
  booking_reference: string;
  business_slug: string;
  business_name: string;
  service_code: string;
  service_name: string;
  duration_minutes: number;
  customer_name: string;
  customer_phone: string | null;
  status: string;
  local_date: string;
  local_start_time: string;
  local_end_time: string;
  timezone: string;
  start_at_utc: string;
  end_at_utc: string;
  explicitly_confirmed: boolean;
  notes: string | null;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface ToolExecutionRecord {
  tool_name: string;
  arguments: Record<string, unknown>;
  result: Record<string, unknown>;
}

export interface VoiceSessionStartResponse {
  session_uuid: string;
  external_call_sid: string | null;
  business_slug: string;
  business_name: string;
  timezone: string;
  status: string;
  disclosure_delivered: boolean;
  assistant_message: string;
  collected_state: Record<string, unknown>;
}

export interface VoiceTurnResponse {
  session_uuid: string;
  turn_index: number | null;
  status: string;
  assistant_message: string;
  tool_executions: ToolExecutionRecord[];
  collected_state: Record<string, unknown>;
  booking_reference: string | null;
  latency_ms: number;
  stt_latency_ms: number | null;
  llm_latency_ms: number | null;
  tts_latency_ms: number | null;
  replayed_idempotent: boolean;
}

export interface VoiceTranscriptionResponse {
  text: string;
  language: string;
  language_probability: number;
  stt_latency_ms: number;
  model: string;
}

export interface VoiceSessionEndResponse {
  session_uuid: string;
  status: string;
  summary: string;
  ended_at_utc: string;
}

export interface OutboundTestCallResponse {
  call_sid: string;
  to_number: string;
  from_number: string;
  status: string;
  session_uuid: string;
}

export interface TwilioLiveTurn {
  turn_index: number;
  role: 'user' | 'assistant' | string;
  content: string;
  latency_ms: number | null;
  llm_latency_ms: number | null;
  created_at_utc: string;
}

export interface TwilioCallLiveState {
  call_sid: string | null;
  session_uuid: string;
  channel: string;
  is_real_telephone_call: boolean;
  business_slug: string;
  status: string;
  last_call_status: string | null;
  duration_seconds: number | null;
  booking_reference: string | null;
  summary: string | null;
  turns: TwilioLiveTurn[];
}

export interface ConversationTurnOut {
  turn_index: number;
  role: string;
  content: string;
  tool_name: string | null;
  tool_args_json: string | null;
  tool_result_json: string | null;
  latency_ms: number | null;
  stt_latency_ms: number | null;
  llm_latency_ms: number | null;
  tts_latency_ms: number | null;
  created_at_utc: string;
}

export interface CallSessionOut {
  session_uuid: string;
  external_call_sid: string | null;
  channel: string;
  is_real_telephone_call: boolean;
  business_slug: string;
  status: string;
  last_call_status: string | null;
  duration_seconds: number | null;
  silence_retry_count: number;
  caller_name: string | null;
  caller_phone: string | null;
  llm_provider: string;
  llm_model: string;
  disclosure_delivered: boolean;
  summary: string | null;
  started_at_utc: string;
  ended_at_utc: string | null;
  updated_at_utc: string;
}

export interface CallSessionDetailOut extends CallSessionOut {
  collected_state: Record<string, unknown>;
  turns: ConversationTurnOut[];
}
