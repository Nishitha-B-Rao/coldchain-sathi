export interface Shipment {
  shipment_id: string;
  truck_number: string;
  bay_location: string;
  cargo_type: string;
  allowed_min_c: number;
  allowed_max_c: number;
  allowed_range: string;
  status: 'IN_TRANSIT' | 'EXCURSION' | 'QUARANTINED' | 'QA_HOLD' | string;
  carrier: string;
  origin: string;
  destination: string;
  updated_at: string;
}

export interface ColdBay {
  bay_id: string;
  temp_range: string;
  min_temp_c: number;
  max_temp_c: number;
  status: 'AVAILABLE' | 'RESERVED' | 'OCCUPIED' | string;
  distance_m: number;
  reserved_for_shipment: string | null;
  updated_at: string;
}

export interface SopMatch {
  sop_id: string;
  title: string;
  category: string;
  temp_scope: string;
  content: string;
  embedding_model: string;
  similarity: number;
}

export interface ExcursionEvent {
  excursion_id: string;
  shipment_id: string;
  detected_temp_c: number;
  duration_mins: number;
  notes: string;
  image_url: string;
  gcs_uri: string | null;
  sha256_hash: string;
  captured_at_utc: string;
}

export interface ResponseAction {
  action_id: string;
  shipment_id: string;
  action_type: string;
  summary: string;
  confirmed_by_voice: boolean;
  metadata: Record<string, unknown>;
  executed_at_utc: string;
}

export interface QaEscalation {
  escalation_id: string;
  shipment_id: string;
  excursion_id: string;
  sop_id: string;
  severity: string;
  summary: string;
  image_url: string;
  sha256_hash: string;
  transcript_excerpt: string;
  status: 'PENDING_QA_DISPOSITION' | 'QUARANTINE_APPROVED' | 'HOLD_FOR_INSPECTION' | string;
  qa_officer_notes: string;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface PendingConfirmation {
  shipment_id: string;
  truck_number: string;
  bay_location: string;
  detected_temp_c: number;
  duration_mins: number;
  target_bay_id: string;
  sop_id: string;
  readback_summary: string;
  status: 'AWAITING_SPOKEN_CONFIRMATION' | 'CONFIRMED_AND_EXECUTED' | 'CANCELLED';
}

export interface TimelineEvent {
  seq?: number;
  event_id: string;
  shipment_id: string;
  stage: string;
  title: string;
  detail: string;
  created_at_utc: string;
}

export interface TelemetryMetrics {
  last_ttfa_ms: number | null;
  avg_ttfa_ms: number | null;
  sop_accuracy_pct: number;
  active_language: string;
  est_cost_inr: number;
  live_model: string;
  video_frames_sent: number;
}

export interface DashboardSnapshot {
  db_backend: string;
  active_shipment: Shipment | null;
  shipments: Shipment[];
  cold_bays: ColdBay[];
  excursions: ExcursionEvent[];
  actions: ResponseAction[];
  qa_escalations: QaEscalation[];
  timeline?: TimelineEvent[];
  has_gemini_api_key?: boolean;
  live_model?: string;
  embedding_model?: string;
}

export interface TranscriptEntry {
  id: string;
  speaker: 'user' | 'agent' | 'system';
  text: string;
  timestamp: string;
}

export interface VisionDetectionResult {
  is_reefer_or_gauge_visible: boolean;
  detected_temp_c: number | null;
  detected_truck_or_batch: string | null;
  seal_condition: 'DAMAGED' | 'INTACT' | 'NOT_VISIBLE' | string;
  visual_summary: string;
  is_excursion: boolean;
  matched_shipment: Shipment | null;
  vision_model?: string;
}

