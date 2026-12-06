# ColdChain Sathi — Real-Time Voice + Vision AI Agent for Cold-Chain Exception Management

**Team Neural Nexus** • *Build with Google Gemini (PS 04: Open Innovation — Real-World Voice AI)*

**ColdChain Sathi** enables loading-dock supervisors, cold-storage hub staff, and reefer truck operators in noisy Indian logistics hubs to resolve pharmaceutical and perishable cold-chain temperature excursions (`2–8°C`) hands-free in under 60 seconds.

Staff point their live camera at a truck's temperature display or damaged seal and speak naturally in **Kannada-English** or **Hinglish**. ColdChain Sathi streams **16 kHz PCM audio + 1 FPS camera vision** over a single WebSocket to **Gemini 3.8 Live**, retrieves grounded English SOPs via **`gemini-embedding-2` + PostgreSQL `pgvector`**, handles mid-sentence **barge-in interruptions**, and executes **100% confirmation-gated** backend writes while escalating final cargo disposition to an authorized human **QA Officer**.

---

## System Architecture

```mermaid
flowchart LR
    subgraph Client["Client Layer (Browser)"]
        UI["React + Vite + Tailwind Split-Screen UI"]
        Mic["16 kHz AudioWorklet + WebRTC Noise Suppression"]
        Cam["Live Webcam (30 FPS View + 1 FPS JPEG Stream)"]
        QAUI["QA Officer Escalation Inbox (Human-in-the-Loop)"]
    end

    subgraph CloudRun["Google Cloud Run (Single Container :8080)"]
        FastAPI["Python FastAPI + WebSocket Orchestrator (/ws/live)"]
        VisionAPI["Frame Inspector (/api/analyze-frame)"]
        Gate["Confirmation-Gated Tool Router & Telemetry Engine"]
    end

    subgraph Gemini["Google Gemini Platform (google-genai)"]
        LiveAPI["Gemini 3.8 Live (Native Audio + 1 FPS Vision + VAD + Tools)"]
        FlashVis["Gemini 3.8 Flash Vision (Instant Reefer OCR & Seal Scan)"]
        Embed["gemini-embedding-2 (768d Cross-Language Vectors)"]
    end

    subgraph Persistence["Persistence & Tamper-Evident Audit Layer"]
        PG["PostgreSQL 16 + pgvector (Shipments, Bays, 8 SOPs, Timeline, QA)"]
        GCS["Google Cloud Storage / Evidence Store (SHA-256 + UTC JPEG)"]
    end

    Mic -- "16 kHz PCM Base64" --> FastAPI
    Cam -- "1 FPS JPEG Frames" --> FastAPI
    Cam -- "On-Demand Reefer Scan" --> VisionAPI
    FastAPI -- "24 kHz Native Audio + Barge-In Flush + TTFA Telemetry" --> UI

    FastAPI <-->|"Bidirectional Live API WebSocket"| LiveAPI
    VisionAPI --> FlashVis
    FastAPI --> Gate
    Gate -->|"Cross-Language Query"| Embed
    Embed <-->|"Cosine Similarity"| PG
    Gate -->|"Read / Confirmed Write SQL"| PG
    Gate -->|"SHA-256 Digest + UTC Snapshot"| GCS
    Gate -- "Real-Time QA Ticket (PENDING_QA_DISPOSITION)" --> QAUI
    QAUI -- "POST /api/qa/{id}/decision (Approve Quarantine / Hold)" --> FastAPI
```

---

## Real-Time Exception Process Flow

```mermaid
sequenceDiagram
    actor Sup as Dock Supervisor
    participant UI as React Split-Screen UI
    participant API as FastAPI Orchestrator
    participant Live as Gemini 3.8 Live
    participant DB as PostgreSQL + pgvector + GCS
    actor QA as QA Officer

    Sup->>UI: Holds up 12°C reefer display + speaks Kannada-English
    UI->>API: Streams 16 kHz PCM audio + 1 FPS JPEG frames (/ws/live)
    API->>Live: send_realtime_input(audio, video)
    Live->>API: Non-blocking tool calls (get_shipment_details, search_coldchain_sops, check_backup_storage)
    API->>DB: Vector search via gemini-embedding-2 -> SOP-CC-04 + Bay B2 (AVAILABLE)
    API-->>UI: Updates Active Shipment, SOP-CC-04 Citation & TTFA (<1000 ms)
    Live-->>UI: Speaks guidance in Kannada-English (24 kHz PCM)

    Sup->>UI: Mid-sentence Barge-In ("Wait—cooling 20 mins munche stop aaytu!")
    Live-->>UI: Emits interrupted -> Flushes playback queue & recalculates immediately

    Live->>API: stage_write_confirmation(Batch #402, 12°C, 20m, Bay B2, SOP-CC-04)
    API-->>UI: Illuminates Read-Back Confirmation Card (Write Gate Locked)
    Live-->>Sup: Reads back plan in Kannada-English & asks confirmation

    Sup->>UI: Speaks confirmation ("Haudu, confirm maadi!")
    API->>API: Unlocks Confirmation Gate for staged session
    Live->>API: Executes 3 Write Tools (log_excursion_event, reserve_storage_bay, notify_qa_manager)
    API->>DB: Saves 1 FPS JPEG + SHA-256 + UTC, reserves Bay B2, creates QA-401
    API-->>UI: Streams live checkmarks + QA-401 (PENDING_QA_DISPOSITION)

    QA->>UI: Reviews SHA-256 photo + SOP-CC-04 & clicks "Approve Quarantine"
    UI->>API: POST /api/qa/QA-401/decision
    API->>DB: Marks QA-401 QUARANTINE_APPROVED & Batch #402 QUARANTINED
```

---

## Technology Stack

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Core Voice & Vision AI** | **`gemini-3.8-live`** + **`gemini-3.8-flash`** (`google-genai`) | Native bidirectional speech-to-speech, 1 FPS camera vision, semantic VAD barge-in, function calling, and instant reefer OCR |
| **Embeddings & Cross-Language RAG** | **`gemini-embedding-2`** (`768d`) + **PostgreSQL 16 (`pgvector`)** | Maps Kannada-English / Hinglish speech to English pharmaceutical cold-chain SOPs (with automatic local SQLite + 768d cosine fallback) |
| **Backend & Orchestration** | **Python 3.11+ + FastAPI + Uvicorn (WebSockets)** | Stateful `/ws/live` session bridge, TTFA & `₹` cost telemetry, and code-enforced read-back confirmation gating |
| **Frontend & Audio Pipeline** | **React 19 + Vite + TypeScript + Tailwind CSS** | 40%/60% split-screen UI, `AudioWorklet` 16 kHz capture, WebRTC noise suppression, ambient dock noise simulator, and QA Inbox |
| **Audit Evidence Storage** | **Google Cloud Storage (GCS)** + Local Evidence Store | Tamper-evident `SHA-256` hashed 1 FPS camera snapshots with UTC timestamps |
| **Deployment** | **Docker + Google Cloud Run** | Multi-stage single-port (`:8080`) container deployed with `--timeout=300` and `--session-affinity` |

---

## Controlled Agentic Tools (Read vs. Write Separation)

| Tool Name | Category | Execution & Safety Rule |
| :--- | :--- | :--- |
| `get_shipment_details(shipment_id_or_truck)` | **Non-Blocking Read** | Runs immediately; looks up truck/batch tolerance (`2–8°C`, `-25 to -18°C`, etc.) |
| `search_coldchain_sops(query)` | **Non-Blocking Read** | Runs `gemini-embedding-2` similarity search across 8 English SOPs; emits `sop_id` & match % |
| `check_backup_storage(required_temp_range)` | **Non-Blocking Read** | Lists nearest `AVAILABLE` cold-storage bays (`Bay B2` at `150m`, `Bay F1`, etc.) |
| `stage_write_confirmation(...)` | **Safety Gate Staging** | Displays the **Read-Back Confirmation Card** on screen while awaiting spoken confirmation |
| `log_excursion_event(...)` | **Confirmed Write** | Hard-blocked until confirmed; saves 1 FPS JPEG + `SHA-256` hash + UTC timestamp (`EXC-901`) |
| `reserve_storage_bay(bay_id, shipment_id)` | **Confirmed Write** | Hard-blocked until confirmed; updates `cold_bays` status to `RESERVED` |
| `notify_qa_manager(...)` | **Confirmed Write** | Hard-blocked until confirmed; creates `PENDING_QA_DISPOSITION` ticket for human QA Officer |

---

## Prerequisites & Operational Data Boundary

### 1. System & Cloud Prerequisites
- **Google Cloud & Gemini API Access:** A GCP project with the **Generative Language API** enabled and a server-side `GEMINI_API_KEY` granting access to `gemini-3.8-live`, `gemini-3.8-flash`, and `gemini-embedding-2`.
- **Client Device:** Any HTTPS-served mobile or desktop browser with microphone (`16 kHz` WebRTC audio) and camera (`1 FPS` JPEG capture) permissions.
- **Persistence & Evidence Storage:** Supports **PostgreSQL 16 + `pgvector`** (`DATABASE_URL`) and **Google Cloud Storage** (`GCS_BUCKET_NAME`), with automatic zero-configuration fallback to an embedded `768d` cosine vector store and local `SHA-256` evidence directory for single-container deployments.

### 2. Pre-Existing Enterprise Hub Data (`backend/seed.py`)
Just like a live pharmaceutical distribution hub integrated with an **ERP / WMS / QMS**, the system initializes with reference master data while keeping all incident log tables (`excursion_events`, `response_actions`, `qa_escalations`, `incident_timeline`) completely empty at startup:

| Pre-Loaded Dataset | Records | Details Stored | Enterprise Source |
| :--- | :--- | :--- | :--- |
| **Scheduled Reefers (`shipments`)** | **6 Trucks** | • **`Batch #402`** \| `KA-19` \| `Bay 4` \| *Vaccines (mRNA)* \| `2–8°C`<br>• **`Batch #405`** \| `MH-12` \| `Bay 1` \| *Insulin Glargine Pens* \| `2–8°C`<br>• **`Batch #409`** \| `TN-09` \| `Bay 2` \| *Rabies Immunoglobulin* \| `2–8°C`<br>• **`Batch #412`** \| `KA-01` \| `Bay 6` \| *Monoclonal Antibodies* \| `2–8°C`<br>• **`Batch #418`** \| `KA-53` \| `Bay 7` \| *Probiotic Dairy Cultures* \| `1–6°C`<br>• **`Batch #421`** \| `TS-07` \| `Bay 9` \| *Fresh Frozen Plasma (FFP)* \| `-25 to -18°C` | Dispatch ERP Manifest |
| **Cold-Storage Bays (`cold_bays`)** | **4 Bays** | • `Bay B1` (`2–8°C`, `90m`, `OCCUPIED`)<br>• **`Bay B2` (`2–8°C`, `150m`, `AVAILABLE`)**<br>• `Bay B3` (`2–8°C`, `280m`, `AVAILABLE`)<br>• `Bay F1` (`-25 to -18°C`, `210m`, `AVAILABLE`) | Warehouse Management System (WMS) |
| **Standard Operating Procedures (`sops`)** | **8 SOPs** | `SOP-CC-01` (`<15m` transient rise), `SOP-CC-02` (`<2°C` freeze), `SOP-CC-03` (broken seal), **`SOP-CC-04` (`>8°C` for `>15m`)**, `SOP-CC-05` (compressor failure), `SOP-CC-06` (deep-frozen `>-18°C`), `SOP-CC-07` (dairy `>6°C`), `SOP-CC-08` (QA governance) — indexed via `gemini-embedding-2` | Quality Management System (QMS) |

### 3. Live Runtime Inputs Captured at the Loading Dock
All operational assessments and database writes are computed dynamically at runtime from five live inputs:
1. **Vehicle Plate / Batch Identifier:** Read visually from the camera frame or spoken by the supervisor (unregistered plates such as `KA-99` or `DL-01` are strictly rejected and flagged for gate verification).
2. **Observed Temperature (`°C`) & Seal Condition:** Extracted from the live camera feed (`Detect Reefer Pic` / `1 FPS` stream) and preserved as a `SHA-256` hashed JPEG with a UTC timestamp.
3. **Failure Duration & Context:** Spoken naturally in Kannada-English or Hinglish (including mid-sentence barge-in corrections, e.g., `<15 mins` → `SOP-CC-01` vs. `>15 mins` → `SOP-CC-04`).
4. **Supervisor Read-Back Confirmation:** Explicit verbal or on-screen confirmation required before the backend unlocks `log_excursion_event`, `reserve_storage_bay`, and `notify_qa_manager` (with idempotent duplicate protection and cancel support).
5. **Authorized QA Officer Disposition:** Final human-in-the-loop sign-off (`Approve Quarantine` or `Hold`) in the QA Escalation Inbox.

---

## Quick Start (Local Development)

### 1. Configure Environment Variables
```bash
cp .env.example .env
```
Add your `GEMINI_API_KEY` in `.env` (`.env` is git-ignored so secrets are never committed).

### 2. Option A — Single-Port Launch (Pre-Built Frontend + FastAPI on `:8080`)
```bash
pip install -r backend/requirements.txt
python -m backend.seed
python -m uvicorn backend.main:app --host 0.0.0.0 --port 8080
```
Open **[http://localhost:8080](http://localhost:8080)**.

### 3. Option B — Full Docker Compose (`PostgreSQL 16 + pgvector` + App Container)
```bash
docker compose up --build
```
Open **[http://localhost:8080](http://localhost:8080)**.

---

## End-to-End Operational Workflow

1. **Inspect Hub ERP Manifest:** Open `http://localhost:8080`. Review the 6 scheduled reefer trucks on the Right Panel (**`Batch #402` on `KA-19` at `Bay 4`, `2–8°C`**) and live dock camera feed on the Left Panel.
2. **Capture Reefer Display & Speak:** Point the camera at the truck's temperature display or cargo seal, click **`Detect Reefer Pic`** or **`Start Live Mic`**, and report the condition in Kannada-English:
   > *"Bay 4 alli truck KA-19 temperature 12 degree hogide, seal damage aagide!"*
3. **Mid-Sentence Barge-In:** While ColdChain Sathi speaks (with **`TTFA < 1000 ms`** in the top bar), interrupt mid-sentence:
   > *"Wait—cooling 20 mins munche stop aaytu!"*
4. **Cross-Language RAG + Read-Back Gate:** Watch **`SOP-CC-04`** appear in the **Grounded SOP Citation Card** and the **Read-Back Confirmation Card** illuminate in amber awaiting your confirmation.
5. **Confirm by Voice:** Say *"Haudu, confirm maadi!"* and watch all 3 write actions execute live (`EXC-901` photo + `SHA-256` hash, `Bay B2` → `RESERVED`, `QA-401` → `PENDING_QA_DISPOSITION`).
6. **Human-in-the-Loop QA Disposition:** In the **QA Officer Escalation Inbox**, click **`Approve Quarantine`** to transition `Batch #402` to **`QUARANTINED`**.

---

## Deploy to Google Cloud Run

**Linux / macOS / Cloud Shell:**
```bash
chmod +x deploy.sh
./deploy.sh
```

**Windows PowerShell / Command Prompt:**
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy.ps1
```
*(Deploys single-port container `:8080` with `--timeout=300`, `--max-instances=1`, and `--session-affinity` enabled for stateful WebSockets.)*
