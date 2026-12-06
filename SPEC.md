# ColdChain Sathi — System Specification (`SPEC.md`)

**Real-Time Voice + Vision AI Agent for Cold-Chain Exception Management**  
*Team Neural Nexus — Build with Google Gemini (PS 04: Real-World Voice AI)*

---

## 1. Overview & Operational Goal

**ColdChain Sathi** enables loading-dock supervisors, cold-storage hub staff, and reefer truck operators in noisy Indian logistics hubs to resolve pharmaceutical and perishable cold-chain temperature excursions (`2–8°C`) hands-free in under 60 seconds.

Instead of typing English incident tickets or searching dense SOP PDFs while vaccines warm up on a loading bay, frontline staff point their camera at a truck's temperature gauge / cargo seal and speak naturally in **Kannada-English** (or **Hinglish**). ColdChain Sathi streams **16 kHz PCM audio + 1 FPS camera frames** over a bidirectional WebSocket to **Gemini 3.8 Live**, retrieves grounded English SOPs via **`gemini-embedding-2` + PostgreSQL `pgvector`**, responds with sub-second speech-to-speech latency (supporting mid-sentence **barge-in**), and executes **100% confirmation-gated** emergency actions while escalating final cargo disposition to an authorized **QA Officer**.

---

## 2. Monorepo Architecture & Data Flow

```mermaid
flowchart TB
    Sup["Dock Supervisor (Kannada-English Voice + Live Reefer Camera)"] --> FE["React + Vite Frontend (16 kHz AudioWorklet + 30 FPS Webcam / 1 FPS JPEG)"]
    FE <-->|"WSS /ws/live (Audio + 1 FPS Video + Telemetry)"| Orch["FastAPI Live Orchestrator (Cloud Run :8080)"]
    FE -->|"POST /api/analyze-frame"| Vis["Gemini 3.8 Flash Vision Inspector"]
    Orch <-->|"google-genai Live API"| GemLive["Gemini 3.8 Live (Speech-to-Speech + Vision + VAD Barge-In)"]
    Orch --> Tools["Controlled Tool Router (3 Non-Blocking Reads + Confirmation-Gated Writes)"]
    Tools -->|"gemini-embedding-2 (768d)"| DB["PostgreSQL 16 + pgvector / Embedded Vector Fallback"]
    Tools -->|"SHA-256 + UTC JPEG"| Store["Google Cloud Storage / backend/evidence/"]
    Tools -->|"PENDING_QA_DISPOSITION"| QA["QA Officer Escalation Inbox (Approve Quarantine / Hold)"]
```

```text
coldchain-sathi/
├── SPEC.md                        # System specification & safety invariants
├── README.md                      # Quickstart, architecture & deployment guide
├── .env.example                   # Required & optional environment variables
├── docker-compose.yml             # PostgreSQL 16 + pgvector local infrastructure
├── Dockerfile                     # Multi-stage build (Vite React static + FastAPI on :8080)
├── deploy.sh                      # Google Cloud Run deployment (Bash / Cloud Shell)
├── deploy.ps1                     # Google Cloud Run deployment (Windows PowerShell)
├── deploy.bat                     # Windows wrapper executing deploy.ps1 cleanly
├── backend/
│   ├── requirements.txt           # Python 3.11+ dependencies (fastapi, uvicorn, google-genai, psycopg, etc.)
│   ├── config.py                  # Validated settings & model configuration
│   ├── db.py                      # Dual-driver persistence: PostgreSQL+pgvector (primary) + SQLite+vector fallback
│   ├── rag.py                     # gemini-embedding-2 cross-language embedding & cosine similarity engine
│   ├── storage.py                 # GCS immutable photo evidence uploader + local backend/evidence/ fallback + SHA-256
│   ├── seed.py                    # Idempotent schema creation + realistic shipments, cold bays & 8 embedded SOPs
│   ├── tools.py                   # 3 Non-Blocking Read Tools + Staging + 3 Idempotent Confirmation-Gated Write Tools
│   ├── live_orchestrator.py       # Gemini 3.8 Live bidirectional session, VAD barge-in, TTFA & cost telemetry
│   ├── main.py                    # FastAPI REST endpoints (/api/*), WebSocket (/ws/live), static SPA & evidence serving
│   └── tests/
│       └── test_coldchain_e2e.py  # Automated end-to-end tool, confirmation gate, idempotency & WebSocket tests
└── frontend/
    ├── package.json               # React 19 + Vite + TypeScript + Tailwind CSS + Lucide icons
    ├── public/
    │   ├── audio-processor.js     # AudioWorkletProcessor converting mic Float32 -> 16kHz Int16 PCM
    │   └── truck-prop.html        # Responsive external reefer telemetry display view
    └── src/
        ├── types.ts               # End-to-end TypeScript interfaces for telemetry, shipments, SOPs, timeline & QA
        ├── hooks/
        │   ├── useAudioStreamer.ts # WebRTC noise-suppressed 16kHz mic capture, 24kHz PCM playback queue & barge-in flush
        │   └── useDockNoise.ts    # Synthesized ambient truck/reefer hub audio for acoustic noise-suppression verification
        ├── components/
        │   ├── TelemetryBar.tsx   # Live TTFA (ms), Avg TTFA, SOP Citation Accuracy, Language badge & Est. Cost (₹)
        │   ├── DockSupervisorPanel.tsx # 30 FPS live webcam + Vision scan, Live Mic waveform & Read-Back Confirmation Card
        │   └── OpsDashboardPanel.tsx   # 6-Truck Manifest, Grounded SOP Card, Incident Timeline, SHA-256 Log & QA Inbox
        └── App.tsx                # Split-screen (desktop) & 2-tab (mobile) real-time WebSocket orchestrator
```

---

## 3. Data Model & Seed Data (`backend/seed.py`)

### 3.1 Tables
1. **`shipments`**
   - `shipment_id` (`TEXT PRIMARY KEY`, e.g., `Batch #402`)
   - `truck_number` (`TEXT`, e.g., `KA-19`)
   - `bay_location` (`TEXT`, e.g., `Bay 4`)
   - `cargo_type` (`TEXT`, e.g., `Vaccines (mRNA)`)
   - `allowed_min_c` (`REAL`, `2.0`), `allowed_max_c` (`REAL`, `8.0`), `allowed_range` (`TEXT`, `2–8°C`)
   - `status` (`TEXT`, `IN_TRANSIT` | `EXCURSION` | `QUARANTINED`)
   - `carrier` (`TEXT`), `origin` (`TEXT`), `destination` (`TEXT`), `updated_at` (`TIMESTAMPTZ`)
2. **`cold_bays`**
   - `bay_id` (`TEXT PRIMARY KEY`, e.g., `Bay B2`)
   - `temp_range` (`TEXT`, `2–8°C`)
   - `status` (`TEXT`, `AVAILABLE` | `RESERVED` | `OCCUPIED`)
   - `distance_m` (`INTEGER`, `150`)
   - `reserved_for_shipment` (`TEXT NULL`), `updated_at` (`TIMESTAMPTZ`)
3. **`sops`**
   - `sop_id` (`TEXT PRIMARY KEY`, e.g., `SOP-CC-04`)
   - `title` (`TEXT`), `category` (`TEXT`), `temp_scope` (`TEXT`), `content` (`TEXT`)
   - `embedding` (`vector(768)` in PostgreSQL `pgvector`; JSON float32 array in local fallback)
4. **`excursion_events`**
   - `excursion_id` (`TEXT PRIMARY KEY`, e.g., `EXC-901`)
   - `shipment_id` (`TEXT REFERENCES shipments(shipment_id)`)
   - `detected_temp_c` (`REAL`), `duration_mins` (`INTEGER`), `notes` (`TEXT`)
   - `image_url` (`TEXT`), `sha256_hash` (`TEXT`), `captured_at_utc` (`TEXT`)
5. **`response_actions`**
   - `action_id` (`TEXT PRIMARY KEY`)
   - `shipment_id` (`TEXT`), `action_type` (`TEXT`), `summary` (`TEXT`)
   - `confirmed_by_voice` (`BOOLEAN`), `metadata_json` (`TEXT`), `executed_at_utc` (`TEXT`)
6. **`qa_escalations`**
   - `escalation_id` (`TEXT PRIMARY KEY`, e.g., `QA-401`)
   - `shipment_id` (`TEXT`), `excursion_id` (`TEXT`), `sop_id` (`TEXT`)
   - `severity` (`TEXT`, `CRITICAL` | `HIGH` | `MEDIUM`), `summary` (`TEXT`)
   - `image_url` (`TEXT`), `sha256_hash` (`TEXT`), `transcript_excerpt` (`TEXT`)
   - `status` (`TEXT`, `PENDING_QA_DISPOSITION` | `QUARANTINE_APPROVED` | `HOLD_FOR_INSPECTION`)
   - `qa_officer_notes` (`TEXT`), `created_at_utc` (`TEXT`), `updated_at_utc` (`TEXT`)
7. **`incident_timeline`**
   - `seq` (`BIGSERIAL` / `INTEGER PRIMARY KEY AUTOINCREMENT`)
   - `event_id` (`TEXT`), `shipment_id` (`TEXT`), `stage` (`TEXT`)
   - `title` (`TEXT`), `detail` (`TEXT`), `created_at_utc` (`TEXT`)

### 3.2 Seed Records
- **6 Shipments:** Active arrival `Batch #402` (`KA-19`, `Bay 4`, `Vaccines (mRNA)`, `2–8°C`, `IN_TRANSIT`) + 5 pharma/biologics/dairy shipments (`Batch #405` Insulin Pens, `Batch #409` Rabies Biologics, `Batch #412` Monoclonal Antibodies, `Batch #418` Probiotic Dairy Cultures, `Batch #421` Frozen Plasma).
- **4 Cold-Storage Bays:** `Bay B2` (`2–8°C`, `AVAILABLE`, `150m`), `Bay B1` (`2–8°C`, `OCCUPIED`, `90m`), `Bay B3` (`2–8°C`, `AVAILABLE`, `280m`), `Bay F1` (`-25 to -18°C`, `AVAILABLE`, `210m`).
- **8 English Cold-Chain SOPs:** Including **`SOP-CC-04`** (*Pharmaceutical Excursion >8°C for >15 minutes*), **`SOP-CC-01`** (*Minor Transient Excursion <15 mins*), **`SOP-CC-02`** (*Sub-Zero Freezing Excursion <2°C*), **`SOP-CC-03`** (*Tampered or Broken Security Seal Protocol*), **`SOP-CC-05`** (*Reefer Compressor Failure Transfer*), **`SOP-CC-06`** (*Frozen Biologics -20°C Handling*), **`SOP-CC-07`** (*Dairy & Perishable Excursion*), and **`SOP-CC-08`** (*QA Disposition & Regulatory Audit Trail*).

---

## 4. AI Models, RAG & Safety Invariants

1. **Voice & Vision (`gemini-3.8-live` + `gemini-3.8-flash`):**
   - Configurable via `GEMINI_LIVE_MODEL` (defaults to `gemini-3.8-live`, with automatic fallback chain to `gemini-2.5-flash-native-audio-preview-12-2025` / `gemini-live-2.5-flash-preview` if the account's regional endpoint requires a fallback alias).
   - Bidirectional streaming: 16 kHz, 16-bit mono PCM input (`audio/pcm;rate=16000`), 1 FPS JPEG frames (`image/jpeg`), 24 kHz mono PCM output, native `input_audio_transcription` and `output_audio_transcription`.
   - On-demand camera inspection (`POST /api/analyze-frame`): uses `gemini-3.8-flash` structured JSON output to extract live gauge temperature (`°C`), vehicle/batch label, and security seal condition.
2. **Embeddings (`gemini-embedding-2`):**
   - 768-dimensional normalized embeddings (`output_dimensionality=768`) stored in `pgvector` (`vector(768)`).
   - Cross-language retrieval: Kannada-English / Hinglish spoken context is queried against English SOP vectors and cited with exact `sop_id` and cosine similarity score.
3. **Read vs. Confirmation-Gated & Idempotent Write Separation:**
   - **Non-Blocking Read Tools:** `get_shipment_details` (strict state+plate matching, rejecting unregistered trucks), `search_coldchain_sops`, `check_backup_storage` run immediately without blocking speech.
   - **Confirmation-Gated Write Protocol:**
     - `stage_write_confirmation(...)` stages the pending write plan in session state and illuminates the **Read-Back Confirmation Card** (with `Confirm` and `Cancel` controls) on the Dock Supervisor UI while the agent asks for spoken confirmation in Kannada-English (*"Bay B2 reserve maadi QA ge escalate maadla? Haudu antha confirm maadi."*).
     - Write tools (`log_excursion_event`, `reserve_storage_bay`, `notify_qa_manager`) are hard-blocked in backend Python session state until confirmed, enforce session-scoped idempotency keys against duplicate execution, and record every milestone in `incident_timeline`.
4. **Strict Regulatory Safety Boundary:**
   - System prompt + tool responses strictly forbid declaring pharmaceuticals "safe" or "unsafe". Final cargo disposition exclusively resides in the **QA Officer Escalation Inbox** (`PENDING_QA_DISPOSITION` → human QA Officer clicks **Approve Quarantine** or **Hold**).

---

## 5. Telemetry & Cloud Run Deployment

- **TTFA Latency Tracking:** Backend records timestamp when user speech turn ends (`turn_end` / VAD speech completion) and computes exact milliseconds to the first model audio chunk (`first_audio_byte_ts - user_speech_end_ts`), broadcasting live and rolling-average TTFA to the Top Benchmark Telemetry Bar.
- **Immutable Photo Evidence:** Latest 1 FPS JPEG frame is buffered in session memory; upon `log_excursion_event`, backend computes `hashlib.sha256(frame_bytes).hexdigest()` + ISO-8601 UTC timestamp, uploads to GCS (`gs://<bucket>/evidence/...`) or saves to `backend/evidence/` when `GCS_BUCKET_NAME` is unset, and serves it cleanly on `/evidence/<filename>`.
- **Single-Port Cloud Run Container:** Multi-stage `Dockerfile` builds `frontend/dist` with Node 20 and serves both the SPA and `/ws/live` + `/api/*` via FastAPI + Uvicorn on port `8080`, deployed with `--timeout=300 --session-affinity`.
