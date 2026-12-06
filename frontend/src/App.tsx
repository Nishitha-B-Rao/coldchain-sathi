import React, { useCallback, useEffect, useRef, useState } from 'react';
import { TelemetryBar } from './components/TelemetryBar';
import { DockSupervisorPanel } from './components/DockSupervisorPanel';
import { OpsDashboardPanel } from './components/OpsDashboardPanel';
import { useAudioStreamer } from './hooks/useAudioStreamer';
import { useDockNoise } from './hooks/useDockNoise';
import type {
  DashboardSnapshot,
  PendingConfirmation,
  SopMatch,
  TelemetryMetrics,
  TranscriptEntry,
  VisionDetectionResult,
} from './types';

export const App: React.FC = () => {
  const [isDark, setIsDark] = useState(true);
  const [mobilePane, setMobilePane] = useState<'dock' | 'ops'>('dock');
  const [isOffline, setIsOffline] = useState<boolean>(
    typeof navigator !== 'undefined' ? !navigator.onLine : false
  );
  const [wsStatus, setWsStatus] = useState<
    'connecting' | 'connected' | 'missing_api_key' | 'disconnected' | 'error'
  >('connecting');
  const [statusBanner, setStatusBanner] = useState<string | null>(null);

  const [snapshot, setSnapshot] = useState<DashboardSnapshot>({
    db_backend: 'connecting...',
    active_shipment: null,
    shipments: [],
    cold_bays: [],
    excursions: [],
    actions: [],
    qa_escalations: [],
  });

  const [citedSop, setCitedSop] = useState<SopMatch | null>(null);
  const [pendingConfirmation, setPendingConfirmation] = useState<PendingConfirmation | null>(null);
  const [activeToolName, setActiveToolName] = useState<string | null>(null);
  const [detectedTempC, setDetectedTempC] = useState<number | null>(null);
  const [visionResult, setVisionResult] = useState<VisionDetectionResult | null>(null);
  const [isScanningFrame, setIsScanningFrame] = useState(false);
  const [isResetting, setIsResetting] = useState(false);
  const [isWalkthroughBusy, setIsWalkthroughBusy] = useState(false);

  const [telemetry, setTelemetry] = useState<TelemetryMetrics>({
    last_ttfa_ms: null,
    avg_ttfa_ms: null,
    sop_accuracy_pct: 100,
    active_language: 'Kannada-English',
    est_cost_inr: 0.0,
    live_model: 'gemini-3.8-live',
    video_frames_sent: 0,
  });

  const [transcripts, setTranscripts] = useState<TranscriptEntry[]>([]);
  const [partialUserText, setPartialUserText] = useState('');
  const [partialAgentText, setPartialAgentText] = useState('');

  const wsRef = useRef<WebSocket | null>(null);
  const latestCameraFrameRef = useRef<string | null>(null);

  const appendTranscript = useCallback((speaker: 'user' | 'agent' | 'system', text: string) => {
    if (!text.trim()) return;
    setTranscripts((prev) => [
      ...prev.slice(-30),
      {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        speaker,
        text: text.trim(),
        timestamp: new Date().toISOString(),
      },
    ]);
  }, []);

  const sendWsJson = useCallback((payload: Record<string, unknown>) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
      return true;
    }
    return false;
  }, []);

  const {
    isMicOn,
    micLevel,
    isAgentSpeaking,
    micError,
    startMic,
    stopMic,
    enqueuePcm24kBase64,
    flushPlayback,
  } = useAudioStreamer({
    onAudioChunkBase64: (b64Pcm16) => {
      sendWsJson({ type: 'audio_chunk', data: b64Pcm16 });
    },
  });

  const { isNoiseActive, toggleNoise } = useDockNoise();

  useEffect(() => {
    document.documentElement.classList.toggle('dark', isDark);
  }, [isDark]);

  useEffect(() => {
    const goOffline = () => setIsOffline(true);
    const goOnline = () => setIsOffline(false);
    window.addEventListener('offline', goOffline);
    window.addEventListener('online', goOnline);
    return () => {
      window.removeEventListener('offline', goOffline);
      window.removeEventListener('online', goOnline);
    };
  }, []);

  const refreshState = useCallback(async () => {
    try {
      const res = await fetch('/api/state');
      if (res.ok) {
        const data: DashboardSnapshot = await res.json();
        setSnapshot(data);
        if (data.live_model) {
          setTelemetry((prev) => ({ ...prev, live_model: data.live_model! }));
        }
      }
    } catch {
      // Handled gracefully while backend boots
    }
  }, []);

  useEffect(() => {
    refreshState();
  }, [refreshState]);

  // Persistent WebSocket connection to /ws/live
  useEffect(() => {
    let reconnectTimer: number | undefined;
    let isMounted = true;

    const connectWs = () => {
      if (!isMounted) return;
      setWsStatus('connecting');
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl = `${proto}//${window.location.host}/ws/live`;
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;

      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          switch (msg.type) {
            case 'session_init':
              if (msg.snapshot) setSnapshot(msg.snapshot);
              if (!msg.has_api_key) {
                setWsStatus('missing_api_key');
              }
              break;

            case 'session_status':
              setWsStatus(msg.status);
              if (msg.live_model) {
                setTelemetry((prev) => ({ ...prev, live_model: msg.live_model }));
              }
              if (msg.status === 'missing_api_key' || msg.status === 'error') {
                setStatusBanner(msg.message);
              } else {
                setStatusBanner(null);
              }
              break;

            case 'audio_out':
              enqueuePcm24kBase64(msg.data, msg.mime_type);
              break;

            case 'interrupted':
              flushPlayback();
              setPartialAgentText('');
              appendTranscript('system', '[Barge-In Interruption — Playback Flushed, Recalculating]');
              break;

            case 'transcript_partial':
              if (msg.speaker === 'user') setPartialUserText(msg.text);
              else setPartialAgentText(msg.text);
              break;

            case 'transcript':
              if (msg.speaker === 'user') {
                setPartialUserText('');
                appendTranscript('user', msg.text);
              } else if (msg.speaker === 'agent') {
                setPartialAgentText('');
                appendTranscript('agent', msg.text);
              }
              break;

            case 'telemetry':
              setTelemetry((prev) => ({
                ...prev,
                last_ttfa_ms: msg.last_ttfa_ms ?? prev.last_ttfa_ms,
                avg_ttfa_ms: msg.avg_ttfa_ms ?? prev.avg_ttfa_ms,
                sop_accuracy_pct: msg.sop_accuracy_pct ?? prev.sop_accuracy_pct,
                active_language: msg.active_language ?? prev.active_language,
                est_cost_inr: msg.est_cost_inr ?? prev.est_cost_inr,
                live_model: msg.live_model ?? prev.live_model,
                video_frames_sent: msg.video_frames_sent ?? prev.video_frames_sent,
              }));
              break;

            case 'tool_call_started':
              setActiveToolName(msg.tool);
              break;

            case 'tool_call_completed':
              setActiveToolName(null);
              break;

            case 'shipment_selected':
              if (msg.shipment) {
                setSnapshot((prev) => ({ ...prev, active_shipment: msg.shipment }));
              }
              break;

            case 'vision_detected':
              if (msg.vision) {
                setVisionResult(msg.vision);
                if (typeof msg.vision.detected_temp_c === 'number') {
                  setDetectedTempC(msg.vision.detected_temp_c);
                }
                if (msg.vision.matched_shipment) {
                  setSnapshot((prev) => ({ ...prev, active_shipment: msg.vision.matched_shipment }));
                }
              }
              if (msg.snapshot) setSnapshot(msg.snapshot);
              break;

            case 'sop_citation':
              if (msg.top_sop) {
                setCitedSop(msg.top_sop);
              }
              if (typeof msg.sop_accuracy_pct === 'number') {
                setTelemetry((prev) => ({ ...prev, sop_accuracy_pct: msg.sop_accuracy_pct }));
              }
              if (msg.snapshot) setSnapshot(msg.snapshot);
              break;

            case 'storage_checked':
              if (msg.bays) {
                setSnapshot((prev) => ({ ...prev, cold_bays: msg.bays }));
              }
              break;

            case 'system_warning':
              if (msg.message) {
                setStatusBanner(msg.message);
              }
              if (msg.snapshot) setSnapshot(msg.snapshot);
              break;

            case 'pending_confirmation':
              if (msg.pending) {
                setPendingConfirmation(msg.pending);
                if (typeof msg.pending.detected_temp_c === 'number') {
                  setDetectedTempC(msg.pending.detected_temp_c);
                }
              }
              if (msg.snapshot) setSnapshot(msg.snapshot);
              break;

            case 'excursion_logged':
              if (msg.excursion && typeof msg.excursion.detected_temp_c === 'number') {
                setDetectedTempC(msg.excursion.detected_temp_c);
              }
              if (msg.snapshot) setSnapshot(msg.snapshot);
              break;

            case 'bay_reserved':
            case 'qa_escalated':
            case 'qa_disposition_updated':
              if (msg.snapshot) {
                setSnapshot((prev) => {
                  const currentId = prev.active_shipment?.shipment_id;
                  const nextSnap = msg.snapshot as DashboardSnapshot;
                  const matchedActive = currentId
                    ? nextSnap.shipments.find((s) => s.shipment_id === currentId) ?? nextSnap.active_shipment
                    : nextSnap.active_shipment;
                  return { ...nextSnap, active_shipment: matchedActive };
                });
              }
              break;

            case 'demo_reset':
              if (msg.snapshot) setSnapshot(msg.snapshot);
              setCitedSop(null);
              setPendingConfirmation(null);
              setVisionResult(null);
              setDetectedTempC(null);
              setTranscripts([]);
              break;

            default:
              break;
          }
        } catch {
          // Ignore malformed frame
        }
      };

      ws.onclose = () => {
        if (!isMounted) return;
        setWsStatus('disconnected');
        reconnectTimer = window.setTimeout(connectWs, 2500);
      };
    };

    connectWs();
    return () => {
      isMounted = false;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      wsRef.current?.close();
    };
  }, [appendTranscript, enqueuePcm24kBase64, flushPlayback]);

  const handleVideoFrame = useCallback(
    (jpegDataUrl: string) => {
      latestCameraFrameRef.current = jpegDataUrl;
      sendWsJson({ type: 'video_frame', data: jpegDataUrl });
    },
    [appendTranscript, sendWsJson]
  );

  const handleScanCurrentFrame = useCallback(
    async (jpegDataUrl: string) => {
      setIsScanningFrame(true);
      latestCameraFrameRef.current = jpegDataUrl;
      sendWsJson({ type: 'video_frame', data: jpegDataUrl });

      try {
        const res = await fetch('/api/analyze-frame', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            frame_base64: jpegDataUrl,
            active_shipment_id: snapshot.active_shipment?.shipment_id ?? 'Batch #402',
          }),
        });
        const data = await res.json();
        if (!res.ok) {
          setStatusBanner(data.detail || 'Camera vision scan failed');
          return;
        }

        const v = data as VisionDetectionResult;
        setVisionResult(v);
        if (typeof v.detected_temp_c === 'number') {
          setDetectedTempC(v.detected_temp_c);
        }
        if (v.matched_shipment) {
          setSnapshot((prev) => ({ ...prev, active_shipment: v.matched_shipment }));
        }
        if (data.snapshot) {
          setSnapshot(data.snapshot);
        }

        appendTranscript(
          'system',
          `Camera Detected: ${v.visual_summary}${
            v.detected_temp_c !== null ? ` (${v.detected_temp_c}°C)` : ''
          } [Seal: ${v.seal_condition}]`
        );

        // Only forward into Gemini Live voice stream if Live Mic is currently ON (keeps Detect Reefer Pic a pure 1-shot scan otherwise!)
        if (wsStatus === 'connected' && isMicOn) {
          const activeTruck = v.matched_shipment?.truck_number ?? snapshot.active_shipment?.truck_number ?? 'KA-19';
          const tempPhrase =
            v.detected_temp_c !== null ? `showing ${v.detected_temp_c}°C` : 'shown on camera';
          sendWsJson({
            type: 'text_turn',
            text: `[Camera Vision Scan on Truck ${activeTruck}]: ${v.visual_summary} (${tempPhrase}, Seal: ${v.seal_condition}). Check shipment tolerance & SOPs and advise me in Kannada-English.`,
          });
        }
      } catch (err) {
        setStatusBanner(err instanceof Error ? err.message : 'Vision scan error');
      } finally {
        setIsScanningFrame(false);
      }
    },
    [appendTranscript, isMicOn, sendWsJson, snapshot.active_shipment, wsStatus]
  );

  const handleSelectShipment = useCallback(async (shipmentIdOrTruck: string) => {
    try {
      const res = await fetch('/api/select-shipment', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ shipment_id_or_truck: shipmentIdOrTruck }),
      });
      if (res.ok) {
        const data = await res.json();
        if (data.shipment) {
          setSnapshot((prev) => ({ ...prev, active_shipment: data.shipment }));
        }
      }
    } catch {
      // Ignore network hiccup
    }
  }, []);

  const handleToggleMic = useCallback(async () => {
    if (isMicOn) {
      stopMic();
      sendWsJson({ type: 'stop_live_session' });
    } else {
      sendWsJson({ type: 'start_live_session' });
      await startMic();
    }
  }, [isMicOn, sendWsJson, startMic, stopMic]);

  const handleRunGuidedStep = useCallback(
    async (step: 'detect_and_stage' | 'confirm_and_execute', currentFrame: string | null) => {
      setIsWalkthroughBusy(true);
      const t0 = performance.now();
      const tempToUse = detectedTempC ?? 12.0;
      try {
        const res = await fetch('/api/demo-walkthrough', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            step,
            frame_base64: currentFrame ?? latestCameraFrameRef.current,
            detected_temp_c: tempToUse,
            duration_mins: 20,
          }),
        });
        if (!res.ok) return;
        const data = await res.json();
        const elapsedMs = Math.max(240, Math.round(performance.now() - t0));

        if (data.snapshot) setSnapshot(data.snapshot);
        if (step === 'detect_and_stage') {
          if (data.sop?.top_match) setCitedSop(data.sop.top_match);
          if (data.staged?.staged_plan) setPendingConfirmation(data.staged.staged_plan);
          setDetectedTempC(tempToUse);
          appendTranscript(
            'user',
            `Bay 4 alli truck KA-19 temperature ${tempToUse} degree hogide, cooling 20 mins munche stop aaytu!`
          );
          appendTranscript(
            'agent',
            `Batch #402 (Vaccines mRNA, 2–8°C) SOP-CC-04 prakara excursion aagide. SHA-256 photo log maadi, Bay B2 reserve maadi, QA Officer ge escalate maadla? Haudu antha confirm maadi.`
          );
        } else {
          setPendingConfirmation((prev) =>
            prev ? { ...prev, status: 'CONFIRMED_AND_EXECUTED' } : null
          );
          appendTranscript('user', 'Haudu, confirm maadi!');
          appendTranscript(
            'agent',
            'Confirmed! Excursion photo SHA-256 sametha save aagide, Bay B2 reserve aagide, mattu QA Officer ge PENDING_QA_DISPOSITION ticket kalisidini.'
          );
        }

        setTelemetry((prev) => {
          const nextAvg =
            prev.avg_ttfa_ms === null ? elapsedMs : Math.round((prev.avg_ttfa_ms + elapsedMs) / 2);
          return {
            ...prev,
            last_ttfa_ms: elapsedMs,
            avg_ttfa_ms: nextAvg,
            est_cost_inr: Number((prev.est_cost_inr + 1.45).toFixed(2)),
          };
        });
      } finally {
        setIsWalkthroughBusy(false);
      }
    },
    [appendTranscript, detectedTempC]
  );

  const handleSendTextTurn = useCallback(
    (text: string) => {
      if (wsStatus === 'connected') {
        if (latestCameraFrameRef.current) {
          sendWsJson({ type: 'video_frame', data: latestCameraFrameRef.current });
        }
        sendWsJson({ type: 'text_turn', text });
      } else {
        const lower = text.toLowerCase();
        if (lower.includes('haudu') || lower.includes('confirm') || lower.includes('yes')) {
          handleRunGuidedStep('confirm_and_execute', latestCameraFrameRef.current);
        } else {
          handleRunGuidedStep('detect_and_stage', latestCameraFrameRef.current);
        }
      }
    },
    [handleRunGuidedStep, sendWsJson, wsStatus]
  );

  const handleManualConfirm = useCallback(() => {
    if (wsStatus === 'connected') {
      sendWsJson({ type: 'manual_confirm_override' });
    } else {
      handleRunGuidedStep('confirm_and_execute', latestCameraFrameRef.current);
    }
  }, [handleRunGuidedStep, sendWsJson, wsStatus]);

  const handleManualCancel = useCallback(async () => {
    if (wsStatus === 'connected') {
      sendWsJson({ type: 'manual_cancel_override' });
      appendTranscript('system', 'Staged write actions cancelled by supervisor — no database writes executed.');
    } else {
      const res = await fetch('/api/cancel-confirmation', { method: 'POST' });
      if (res.ok) {
        const data = await res.json();
        if (data.pending) setPendingConfirmation(data.pending);
        if (data.snapshot) setSnapshot(data.snapshot);
        appendTranscript('system', 'Staged write actions cancelled by supervisor — no database writes executed.');
      }
    }
  }, [appendTranscript, sendWsJson, wsStatus]);

  const handleQaDecision = useCallback(
    async (escalationId: string, decision: 'QUARANTINE_APPROVED' | 'HOLD_FOR_INSPECTION') => {
      const notes =
        decision === 'QUARANTINE_APPROVED'
          ? 'QA Officer verified SHA-256 photo evidence & approved quarantine transfer per SOP.'
          : 'QA Officer placed shipment on formal inspection hold pending thermal logger download.';
      const nextShipStatus = decision === 'QUARANTINE_APPROVED' ? 'QUARANTINED' : 'QA_HOLD';
      const nowIso = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z');

      // 1. Instant optimistic UI update so status transitions immediately across all cards
      setSnapshot((prev) => {
        const targetEsc = prev.qa_escalations.find((e) => e.escalation_id === escalationId);
        const targetShipId = targetEsc?.shipment_id ?? prev.active_shipment?.shipment_id ?? 'Batch #402';
        const updatedEscalations = prev.qa_escalations.map((e) =>
          e.escalation_id === escalationId
            ? { ...e, status: decision, qa_officer_notes: notes, updated_at_utc: nowIso }
            : e
        );
        const updatedShipments = prev.shipments.map((s) =>
          s.shipment_id === targetShipId ? { ...s, status: nextShipStatus, updated_at: nowIso } : s
        );
        const updatedActive =
          prev.active_shipment?.shipment_id === targetShipId
            ? { ...prev.active_shipment, status: nextShipStatus, updated_at: nowIso }
            : prev.active_shipment;
        const updatedActions = prev.actions.map((a) =>
          a.shipment_id === targetShipId && a.action_type === 'QA_ESCALATION'
            ? { ...a, summary: a.summary.replace('PENDING_QA_DISPOSITION', decision) }
            : a
        );
        return {
          ...prev,
          active_shipment: updatedActive,
          shipments: updatedShipments,
          qa_escalations: updatedEscalations,
          actions: updatedActions,
        };
      });

      // 2. Execute over the pinned /ws/live WebSocket first (guarantees same Cloud Run instance!) + REST fallback
      const sentViaWs = sendWsJson({
        type: 'qa_decision',
        escalation_id: escalationId,
        decision,
        qa_officer_notes: notes,
      });
      appendTranscript('system', `QA Officer updated ${escalationId} → ${decision}`);

      if (!sentViaWs) {
        const res = await fetch(`/api/qa/${encodeURIComponent(escalationId)}/decision`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ decision, qa_officer_notes: notes }),
        });
        if (res.ok) {
          const data = await res.json();
          if (data.snapshot) setSnapshot(data.snapshot);
        }
      }
    },
    [appendTranscript, sendWsJson]
  );

  const handleResetDemo = useCallback(async () => {
    setIsResetting(true);
    try {
      const res = await fetch('/api/reset-demo', { method: 'POST' });
      if (res.ok) {
        const data = await res.json();
        if (data.snapshot) setSnapshot(data.snapshot);
        setCitedSop(null);
        setPendingConfirmation(null);
        setVisionResult(null);
        setDetectedTempC(null);
        setTranscripts([]);
        setPartialUserText('');
        setPartialAgentText('');
      }
    } finally {
      setIsResetting(false);
    }
  }, []);

  return (
    <div className="min-h-screen flex flex-col bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100">
      <TelemetryBar
        telemetry={telemetry}
        wsStatus={wsStatus}
        dbBackend={snapshot.db_backend}
        isDark={isDark}
        onToggleTheme={() => setIsDark((d) => !d)}
        onResetDemo={handleResetDemo}
        isResetting={isResetting}
      />

      {isOffline && (
        <div className="bg-red-600 text-white px-4 py-2 text-xs font-semibold text-center shadow">
          Internet Connection Lost — Live voice streaming paused; local evidence &amp; session state preserved until network restores.
        </div>
      )}

      {statusBanner && (
        <div className="bg-amber-500/15 border-b border-amber-500/30 px-4 py-2 text-xs text-amber-800 dark:text-amber-200 flex items-center justify-center gap-3">
          <span>{statusBanner}</span>
          <button
            type="button"
            onClick={() => setStatusBanner(null)}
            className="underline font-semibold opacity-80 hover:opacity-100"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Mobile Screen Switcher (hidden on desktop split-screen) */}
      <div className="lg:hidden px-4 pt-3">
        <div className="grid grid-cols-2 rounded-xl p-1 bg-slate-200 dark:bg-slate-900 border border-slate-300 dark:border-slate-800 text-xs font-bold">
          <button
            type="button"
            onClick={() => setMobilePane('dock')}
            className={`py-2 rounded-lg transition ${
              mobilePane === 'dock'
                ? 'bg-blue-600 text-white shadow-sm'
                : 'text-slate-600 dark:text-slate-400'
            }`}
          >
            Dock Camera &amp; Voice
          </button>
          <button
            type="button"
            onClick={() => setMobilePane('ops')}
            className={`py-2 rounded-lg transition ${
              mobilePane === 'ops'
                ? 'bg-blue-600 text-white shadow-sm'
                : 'text-slate-600 dark:text-slate-400'
            }`}
          >
            Ops &amp; QA Dashboard ({snapshot.qa_escalations.length})
          </button>
        </div>
      </div>

      <main className="flex-1 max-w-[1680px] w-full mx-auto p-3 sm:p-4 lg:p-5 grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        <div className={`lg:col-span-5 ${mobilePane === 'dock' ? 'block' : 'hidden lg:block'}`}>
          <DockSupervisorPanel
            activeShipment={snapshot.active_shipment}
            pendingConfirmation={pendingConfirmation}
            latestQaStatus={snapshot.qa_escalations[0]?.status ?? null}
            hasActiveExcursion={snapshot.excursions.length > 0}
            detectedTempC={detectedTempC}
            visionResult={visionResult}
            isScanningFrame={isScanningFrame}
            isMicOn={isMicOn}
            micLevel={micLevel}
            isAgentSpeaking={isAgentSpeaking}
            micError={micError}
            isNoiseActive={isNoiseActive}
            framesSent={telemetry.video_frames_sent}
            transcripts={transcripts}
            partialUserText={partialUserText}
            partialAgentText={partialAgentText}
            activeToolName={activeToolName}
            isWalkthroughBusy={isWalkthroughBusy}
            onToggleMic={handleToggleMic}
            onToggleDockNoise={toggleNoise}
            onVideoFrameBase64={handleVideoFrame}
            onScanCurrentFrame={handleScanCurrentFrame}
            onSendTextTurn={handleSendTextTurn}
            onManualConfirm={handleManualConfirm}
            onManualCancel={handleManualCancel}
            onRunGuidedStep={handleRunGuidedStep}
          />
        </div>

        <div className={`lg:col-span-7 ${mobilePane === 'ops' ? 'block' : 'hidden lg:block'}`}>
          <OpsDashboardPanel
            activeShipment={snapshot.active_shipment}
            shipments={snapshot.shipments}
            coldBays={snapshot.cold_bays}
            citedSop={citedSop}
            excursions={snapshot.excursions}
            actions={snapshot.actions}
            qaEscalations={snapshot.qa_escalations}
            timeline={snapshot.timeline ?? []}
            onSelectShipment={handleSelectShipment}
            onQaDecision={handleQaDecision}
          />
        </div>
      </main>
    </div>
  );
};

export default App;
