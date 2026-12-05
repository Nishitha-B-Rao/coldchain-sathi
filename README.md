# ColdChain Sathi — Real-Time Voice + Vision AI Agent for Cold-Chain Exception Management

**Team Neural Nexus** • *Build with Google Gemini (PS 04: Real-World Voice AI)*

ColdChain Sathi lets loading-dock supervisors and cold-storage hub staff resolve `2–8°C` pharmaceutical temperature excursions hands-free in **Kannada-English** or **Hinglish** using **Gemini 3.8 Live** (native bidirectional audio + 1 FPS camera vision + semantic VAD barge-in) and **`gemini-embedding-2` + PostgreSQL `pgvector`** cross-language SOP RAG—with **100% confirmation-gated writes**, **SHA-256 immutable photo evidence**, and a **human-in-the-loop QA Officer Escalation Inbox**.

---

## Quick Start (Local Development)

### 1. Configure Environment Variables
```bash
cp .env.example .env
```
Add your `GEMINI_API_KEY` in `.env`.

### 2. Option A — Run with Docker Compose (`PostgreSQL 16 + pgvector` + Single-Container App)
```bash
docker compose up --build
```
Open **[http://localhost:8080](http://localhost:8080)**.

### 3. Option B — Fast Local Dev without Docker (Python + Vite)
*(Automatically uses PostgreSQL if `DATABASE_URL` is reachable, or embedded SQLite + 768d cosine similarity if Docker is off.)*

**Terminal 1 (Backend on `:8080`):**
```bash
pip install -r backend/requirements.txt
python -m backend.seed
uvicorn backend.main:app --reload --port 8080
```

**Terminal 2 (Frontend Dev Server on `:5173`, or build static into `frontend/dist`):**
```bash
cd frontend
npm install
npm run dev
```
Open **[http://localhost:5173](http://localhost:5173)** (or run `npm run build` in `frontend/` and open **[http://localhost:8080](http://localhost:8080)**).

---

## 90-Second Demo Script (Judge Walkthrough)

1. Open the split-screen dashboard. Notice **Batch #402 (`KA-19`, `Bay 4`, `Vaccines (mRNA)`, `2–8°C`, `IN TRANSIT`)** on the Right Panel and the **1 FPS Live Vision** feed on the Left Panel (keep **`12°C Gauge HUD`** enabled or hold up a `12°C` display to your webcam).
2. Toggle **`Test Dock Noise`** on to demonstrate WebRTC noise suppression in a realistic hub environment, then click **`Start Live Mic`**.
3. Speak in Kannada-English:  
   > *"Bay 4 alli truck KA-19 temperature 12 degree hogide, seal damage aagide!"*
4. As **ColdChain Sathi** starts responding (watch **`TTFA < 1000 ms`** turn green in the top bar), **interrupt mid-sentence (barge-in)**:  
   > *"Wait—cooling 20 mins munche stop aaytu!"*
5. Observe **`SOP-CC-04`** populate in the **Grounded SOP Citation Card** and the **Read-Back Confirmation Card** illuminate in amber while Sathi reads back the plan and waits for your spoken confirmation.
6. Confirm verbally:  
   > *"Haudu, confirm maadi!"*
7. Watch all 3 write actions execute live:
   - `EXC-901` logged with **1 FPS photo snapshot + UTC timestamp + SHA-256 hash**
   - **`Bay B2`** (`2–8°C`, `150m`) switched from `AVAILABLE` → **`RESERVED`**
   - **`QA-401`** dispatched to the **QA Officer Escalation Inbox** with status **`PENDING_QA_DISPOSITION`**
8. Click **`Approve Quarantine`** in the **QA Officer Escalation Inbox** to demonstrate strict human-in-the-loop pharmaceutical disposition.

---

## Deploy to Google Cloud Run

**Linux / macOS / Cloud Shell:**
```bash
chmod +x deploy.sh
./deploy.sh
```

**Windows PowerShell:**
```powershell
.\deploy.ps1
```
*(Deploys single-port container `:8080` with `--timeout=300` and `--session-affinity` enabled for stateful WebSockets.)*
