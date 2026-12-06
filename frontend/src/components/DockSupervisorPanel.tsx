import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Eye,
  Gauge,
  ImagePlus,
  Loader2,
  Mic,
  MicOff,
  Play,
  Radio,
  ScanLine,
  Send,
  ShieldAlert,
  Volume2,
  VolumeX,
  XCircle,
} from 'lucide-react';
import type {
  PendingConfirmation,
  Shipment,
  TranscriptEntry,
  VisionDetectionResult,
} from '../types';

interface DockSupervisorPanelProps {
  activeShipment: Shipment | null;
  pendingConfirmation: PendingConfirmation | null;
  latestQaStatus: string | null;
  hasActiveExcursion: boolean;
  detectedTempC: number | null;
  visionResult: VisionDetectionResult | null;
  isScanningFrame: boolean;
  isMicOn: boolean;
  micLevel: number;
  isAgentSpeaking: boolean;
  micError: string | null;
  isNoiseActive: boolean;
  framesSent: number;
  transcripts: TranscriptEntry[];
  partialUserText: string;
  partialAgentText: string;
  activeToolName: string | null;
  isWalkthroughBusy: boolean;
  onToggleMic: () => void;
  onToggleDockNoise: () => void;
  onVideoFrameBase64: (jpegDataUrl: string) => void;
  onScanCurrentFrame: (jpegDataUrl: string) => void;
  onSendTextTurn: (text: string) => void;
  onManualConfirm: () => void;
  onManualCancel: () => void;
  onRunGuidedStep: (step: 'detect_and_stage' | 'confirm_and_execute', currentFrame: string | null) => void;
}

export const DockSupervisorPanel: React.FC<DockSupervisorPanelProps> = ({
  activeShipment,
  pendingConfirmation,
  latestQaStatus,
  hasActiveExcursion,
  detectedTempC,
  visionResult,
  isScanningFrame,
  isMicOn,
  micLevel,
  isAgentSpeaking,
  micError,
  isNoiseActive,
  framesSent,
  transcripts,
  partialUserText,
  partialAgentText,
  activeToolName,
  isWalkthroughBusy,
  onToggleMic,
  onToggleDockNoise,
  onVideoFrameBase64,
  onScanCurrentFrame,
  onSendTextTurn,
  onManualConfirm,
  onManualCancel,
  onRunGuidedStep,
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const offscreenCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const latestDataUrlRef = useRef<string | null>(null);
  const activeStreamRef = useRef<MediaStream | null>(null);

  const [isCameraOn, setIsCameraOn] = useState(false);
  const [facingMode, setFacingMode] = useState<'environment' | 'user'>('environment');
  const [videoDevices, setVideoDevices] = useState<MediaDeviceInfo[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>('');
  const [uploadedPhotoUrl, setUploadedPhotoUrl] = useState<string | null>(null);
  const [simulateGaugeHud, setSimulateGaugeHud] = useState(false); // OFF by default so real webcam shows cleanly!
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [textInput, setTextInput] = useState('');
  const [pulse1Fps, setPulse1Fps] = useState(false);

  const stopWebcam = useCallback(() => {
    if (activeStreamRef.current) {
      activeStreamRef.current.getTracks().forEach((t) => t.stop());
      activeStreamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    setIsCameraOn(false);
  }, []);

  const startWebcam = useCallback(
    async (deviceIdOverride?: string, facingOverride?: 'environment' | 'user') => {
      setCameraError(null);
      setUploadedPhotoUrl(null);
      stopWebcam();

      try {
        const isMobileDevice = /Android|iPhone|iPad|iPod|Mobi/i.test(navigator.userAgent);
        const targetFacing = facingOverride ?? facingMode;
        const targetDeviceId = deviceIdOverride ?? selectedDeviceId;

        const videoConstraints: MediaTrackConstraints = targetDeviceId && !facingOverride
          ? { deviceId: { exact: targetDeviceId }, width: { ideal: 960 }, height: { ideal: 540 } }
          : isMobileDevice || facingOverride
          ? { facingMode: { ideal: targetFacing }, width: { ideal: 960 }, height: { ideal: 540 } }
          : { width: { ideal: 960 }, height: { ideal: 540 } };

        const stream = await navigator.mediaDevices.getUserMedia({
          video: videoConstraints,
          audio: false,
        });

        activeStreamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          await videoRef.current.play().catch(() => {});
        }
        setIsCameraOn(true);

        // Populate camera selector once permission is granted
        const devices = await navigator.mediaDevices.enumerateDevices();
        const cams = devices.filter((d) => d.kind === 'videoinput');
        setVideoDevices(cams);
        const currentTrack = stream.getVideoTracks()[0];
        const activeId = currentTrack?.getSettings()?.deviceId;
        if (activeId && !selectedDeviceId) {
          setSelectedDeviceId(activeId);
        }
      } catch (err) {
        const msg =
          err instanceof Error
            ? err.message
            : 'Webcam unavailable — click "Upload Photo" or free webcam from other apps';
        setCameraError(msg);
        setIsCameraOn(false);
      }
    },
    [selectedDeviceId, stopWebcam]
  );

  useEffect(() => {
    startWebcam();
    return () => stopWebcam();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** Captures the exact current visual frame (live webcam OR uploaded reefer image) as a crisp JPEG data URL. */
  const captureCurrentFrameJpeg = useCallback((): string | null => {
    if (uploadedPhotoUrl && !simulateGaugeHud) {
      latestDataUrlRef.current = uploadedPhotoUrl;
      return uploadedPhotoUrl;
    }

    const canvas = offscreenCanvasRef.current;
    if (!canvas) return latestDataUrlRef.current;
    const ctx = canvas.getContext('2d');
    if (!ctx) return latestDataUrlRef.current;

    canvas.width = 960;
    canvas.height = 540;

    const video = videoRef.current;
    if (isCameraOn && video && video.readyState >= 2 && video.videoWidth > 0) {
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    } else {
      const grad = ctx.createLinearGradient(0, 0, 0, canvas.height);
      grad.addColorStop(0, '#0f172a');
      grad.addColorStop(1, '#1e293b');
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
    }

    if (simulateGaugeHud) {
      const tempToDraw = detectedTempC ?? 12.0;
      ctx.fillStyle = 'rgba(9, 13, 24, 0.90)';
      ctx.fillRect(610, 26, 320, 155);
      ctx.strokeStyle = '#ef4444';
      ctx.lineWidth = 3;
      ctx.strokeRect(610, 26, 320, 155);

      ctx.fillStyle = '#94a3b8';
      ctx.font = 'bold 16px monospace';
      ctx.fillText(
        `REEFER • ${activeShipment?.truck_number ?? 'KA-19'} • ${activeShipment?.bay_location ?? 'BAY 4'}`,
        628,
        55
      );

      ctx.fillStyle = '#f87171';
      ctx.font = 'bold 48px monospace';
      ctx.fillText(`${tempToDraw.toFixed(1)}°C`, 628, 112);

      ctx.fillStyle = '#fbbf24';
      ctx.font = 'bold 15px monospace';
      ctx.fillText(`${activeShipment?.shipment_id ?? 'BATCH #402'} | SEAL: DAMAGED`, 628, 145);

      ctx.fillStyle = '#cbd5e1';
      ctx.font = '13px monospace';
      ctx.fillText(new Date().toISOString(), 628, 168);
    }

    const jpegUrl = canvas.toDataURL('image/jpeg', 0.85);
    latestDataUrlRef.current = jpegUrl;
    return jpegUrl;
  }, [activeShipment, detectedTempC, isCameraOn, simulateGaugeHud, uploadedPhotoUrl]);

  // Continuous 1 FPS stream to Gemini 3.8 Live ONLY while Live Mic is ON (₹0 idle camera preview!)
  useEffect(() => {
    if (!isMicOn) return;
    const interval = window.setInterval(() => {
      if (!isCameraOn && !uploadedPhotoUrl && !simulateGaugeHud) return;
      const jpegUrl = captureCurrentFrameJpeg();
      if (jpegUrl) {
        onVideoFrameBase64(jpegUrl);
        setPulse1Fps((prev) => !prev);
      }
    }, 1000);

    return () => window.clearInterval(interval);
  }, [captureCurrentFrameJpeg, isCameraOn, isMicOn, onVideoFrameBase64, simulateGaugeHud, uploadedPhotoUrl]);

  const handlePhotoUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        stopWebcam();
        setUploadedPhotoUrl(reader.result);
        latestDataUrlRef.current = reader.result;
        onVideoFrameBase64(reader.result);
        onScanCurrentFrame(reader.result);
      }
    };
    reader.readAsDataURL(file);
  };

  const handleScanNowClick = () => {
    const frame = captureCurrentFrameJpeg();
    if (frame) {
      onScanCurrentFrame(frame);
    }
  };

  const isQaResolved =
    activeShipment?.status === 'QUARANTINED' ||
    activeShipment?.status === 'QA_HOLD' ||
    (latestQaStatus !== null && latestQaStatus !== 'PENDING_QA_DISPOSITION');

  const showRedExcursionAlert =
    !isQaResolved &&
    (hasActiveExcursion ||
      (pendingConfirmation !== null && pendingConfirmation.status !== 'CANCELLED') ||
      visionResult?.is_excursion === true ||
      activeShipment?.status === 'EXCURSION');

  const displayTemp = visionResult?.detected_temp_c ?? detectedTempC;

  const handleFormSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!textInput.trim()) return;
    onSendTextTurn(textInput.trim());
    setTextInput('');
  };

  const activeEnergy = isMicOn ? Math.max(0.08, micLevel) : isAgentSpeaking ? 0.45 : 0.05;

  return (
    <section className="flex flex-col gap-3.5">
      {/* Panel Header + Camera Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-bold uppercase tracking-wider text-slate-800 dark:text-slate-200">
            Dock Supervisor View (Live Camera + Voice)
          </h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Show reefer / thermometer photo on your phone to webcam &amp; speak naturally
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {videoDevices.length > 1 && (
            <select
              value={selectedDeviceId}
              onChange={(e) => {
                setSelectedDeviceId(e.target.value);
                startWebcam(e.target.value);
              }}
              className="rounded-md px-2 py-1 text-xs bg-white dark:bg-slate-800 border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-200 max-w-[140px] truncate"
              title="Select webcam device"
            >
              {videoDevices.map((dev, idx) => (
                <option key={dev.deviceId} value={dev.deviceId}>
                  {dev.label || `Camera ${idx + 1}`}
                </option>
              ))}
            </select>
          )}

          <button
            type="button"
            onClick={isCameraOn ? stopWebcam : () => startWebcam()}
            className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-semibold border transition ${
              isCameraOn
                ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-700 dark:text-emerald-300'
                : 'bg-white dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-200'
            }`}
          >
            <Camera className="h-3.5 w-3.5" />
            <span>{isCameraOn ? 'Webcam Live' : 'Start Cam'}</span>
          </button>

          {isCameraOn && (
            <button
              type="button"
              onClick={() => {
                const next = facingMode === 'environment' ? 'user' : 'environment';
                setFacingMode(next);
                setSelectedDeviceId('');
                startWebcam('', next);
              }}
              className="sm:hidden inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200"
              title="Switch front / back phone camera"
            >
              <span>Flip Cam</span>
            </button>
          )}

          <input
            ref={fileInputRef}
            type="file"
            accept="image/*"
            onChange={handlePhotoUpload}
            className="hidden"
          />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-700 transition"
            title="Upload a reefer unit / gauge image directly if webcam is busy"
          >
            <ImagePlus className="h-3.5 w-3.5" />
            <span>Upload Pic</span>
          </button>

          <button
            type="button"
            onClick={() => setSimulateGaugeHud((v) => !v)}
            className={`inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-medium border transition ${
              simulateGaugeHud
                ? 'bg-red-500/15 border-red-500/40 text-red-600 dark:text-red-300'
                : 'bg-slate-100 dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-500 dark:text-slate-400'
            }`}
            title="Optional test overlay (keep OFF when showing real reefer photos from your phone)"
          >
            <Gauge className="h-3 w-3" />
            <span>Test HUD</span>
          </button>
        </div>
      </div>

      {/* 1. Smooth Real 30 FPS Webcam Feed + Gemini Vision Reticle */}
      <div className="relative rounded-2xl overflow-hidden border-2 border-slate-300 dark:border-slate-800 bg-slate-950 shadow-lg aspect-video">
        {/* Smooth 30 FPS real webcam video (never covered by an opaque canvas!) */}
        <video
          ref={videoRef}
          autoPlay
          muted
          playsInline
          className={`w-full h-full object-cover ${isCameraOn && !uploadedPhotoUrl ? 'block' : 'hidden'}`}
        />

        {/* If user uploaded a reefer photo directly */}
        {uploadedPhotoUrl && (
          <img
            src={uploadedPhotoUrl}
            alt="Uploaded reefer unit frame"
            className="w-full h-full object-contain bg-slate-950"
          />
        )}

        {/* Fallback placeholder ONLY if camera permission is off AND no photo uploaded */}
        {!isCameraOn && !uploadedPhotoUrl && (
          <div className="w-full h-full flex flex-col items-center justify-center text-center p-6 text-slate-400 gap-2">
            <Camera className="h-9 w-9 text-slate-500" />
            <p className="text-xs font-semibold text-slate-200">
              Click &ldquo;Start Cam&rdquo; to show reefer unit photos from your phone, or click &ldquo;Upload Pic&rdquo;
            </p>
            {cameraError && <p className="text-[11px] text-amber-400">{cameraError}</p>}
          </div>
        )}

        {/* Strictly hidden offscreen canvas for 1 FPS JPEG capture */}
        <canvas ref={offscreenCanvasRef} className="hidden" />

        {/* Subtle Vision Viewfinder Corner Brackets when Camera is Live */}
        {(isCameraOn || uploadedPhotoUrl) && (
          <div className="pointer-events-none absolute inset-6 border border-dashed border-cyan-400/35 rounded-xl flex items-center justify-center">
            {!visionResult && !simulateGaugeHud && (
              <span className="px-2.5 py-1 rounded-md bg-slate-950/60 text-[11px] text-slate-200 backdrop-blur-sm">
                Hold phone reefer / gauge photo inside frame
              </span>
            )}
          </div>
        )}

        {/* Optional Test HUD Preview Badge (only if manually toggled ON) */}
        {simulateGaugeHud && (
          <div className="absolute top-12 right-3 rounded-xl bg-slate-950/90 border-2 border-red-500 px-3 py-2 text-right font-mono shadow-lg">
            <div className="text-[10px] text-slate-400">
              TEST HUD • {activeShipment?.truck_number ?? 'KA-19'}
            </div>
            <div className="text-2xl font-black text-red-400">
              {(displayTemp ?? 12.0).toFixed(1)}°C
            </div>
            <div className="text-[10px] text-amber-400">SEAL: DAMAGED</div>
          </div>
        )}

        {/* Top-left 1 FPS Live Indicator */}
        <div className="absolute top-3 left-3 flex items-center gap-2 px-2.5 py-1 rounded-full bg-slate-950/80 backdrop-blur border border-slate-700 text-xs font-medium text-slate-100">
          <span
            className={`h-2 w-2 rounded-full ${
              isCameraOn || uploadedPhotoUrl
                ? pulse1Fps
                  ? 'bg-emerald-400 scale-125'
                  : 'bg-emerald-500'
                : 'bg-slate-500'
            } transition-all`}
          />
          <span>
            {isCameraOn
              ? isMicOn
                ? 'LIVE WEBCAM • 1 FPS TO GEMINI'
                : 'WEBCAM PREVIEW (MIC OFF • 0 TOKENS)'
              : uploadedPhotoUrl
              ? 'PHOTO LOADED'
              : 'CAM OFF'}
          </span>
          <span className="text-slate-400 font-mono text-[11px]">({framesSent}f)</span>
        </div>

        {/* Top-right Scan Reefer Photo Button + Active Tool Pill */}
        <div className="absolute top-3 right-3 flex items-center gap-2">
          {activeToolName && (
            <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-blue-600/95 text-white text-xs font-mono shadow">
              <Radio className="h-3 w-3 animate-ping" />
              <span>{activeToolName}()</span>
            </div>
          )}

          <button
            type="button"
            disabled={isScanningFrame || (!isCameraOn && !uploadedPhotoUrl && !simulateGaugeHud)}
            onClick={handleScanNowClick}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-cyan-500 hover:bg-cyan-400 text-slate-950 font-bold text-xs shadow-lg transition disabled:opacity-40"
            title="Detect reefer unit temperature, truck ID, and seal status from the current webcam frame using Gemini Vision"
          >
            {isScanningFrame ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <ScanLine className="h-3.5 w-3.5" />
            )}
            <span>{isScanningFrame ? 'Detecting...' : 'Detect Reefer Pic'}</span>
          </button>
        </div>

        {/* Live Vision Detection Result Banner */}
        {visionResult && !showRedExcursionAlert && (
          <div className="absolute bottom-3 inset-x-3 flex items-center justify-between gap-2 px-3.5 py-2 rounded-xl bg-slate-950/90 backdrop-blur text-slate-100 border border-cyan-500/40 text-xs">
            <div className="flex items-center gap-2 min-w-0">
              <Eye className="h-4 w-4 text-cyan-400 shrink-0" />
              <span className="truncate">{visionResult.visual_summary}</span>
            </div>
            {visionResult.detected_temp_c !== null && (
              <span className="font-mono font-bold text-emerald-400 shrink-0">
                {visionResult.detected_temp_c}°C
              </span>
            )}
          </div>
        )}

        {/* Resolved QA Quarantine Banner on Camera */}
        {isQaResolved && (
          <div className="absolute bottom-3 inset-x-3 flex items-center justify-between gap-2 px-3.5 py-2 rounded-xl bg-emerald-600/95 backdrop-blur text-white shadow-lg border border-emerald-400/50 text-xs font-bold">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>
                QA Disposition Complete: {latestQaStatus ?? activeShipment?.status} ({activeShipment?.shipment_id ?? 'Batch #402'})
              </span>
            </div>
          </div>
        )}

        {/* Dynamic Red Excursion Alert Overlay */}
        {showRedExcursionAlert && (
          <div className="absolute bottom-3 inset-x-3 flex flex-col gap-1 px-3.5 py-2 rounded-xl bg-red-600/95 backdrop-blur text-white shadow-lg border border-red-400/50">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs sm:text-sm font-bold">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>
                  Detected:{' '}
                  {displayTemp !== null ? `${displayTemp}°C` : 'Seal / Reefer Alert'} |{' '}
                  {activeShipment?.bay_location ?? 'Bay 4'} |{' '}
                  {activeShipment?.truck_number ?? 'KA-19'}
                  {visionResult?.seal_condition === 'DAMAGED' ? ' • SEAL DAMAGED' : ''}
                </span>
              </div>
              <span className="text-[11px] font-mono uppercase px-2 py-0.5 rounded bg-red-950/60 shrink-0">
                Allowed: {activeShipment?.allowed_range ?? '2–8°C'}
              </span>
            </div>
            {visionResult?.visual_summary && (
              <p className="text-[11px] text-red-100 truncate">
                📷 Gemini Vision: {visionResult.visual_summary}
              </p>
            )}
          </div>
        )}
      </div>

      {/* 2. Live Mic + WebRTC Noise Suppression + Waveform + Dock Noise Benchmark */}
      <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 shadow-sm space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={onToggleMic}
              className={`inline-flex items-center gap-2 px-4 py-2.5 rounded-xl font-semibold text-sm shadow transition ${
                isMicOn
                  ? 'bg-red-600 hover:bg-red-500 text-white shadow-red-600/25'
                  : 'bg-blue-600 hover:bg-blue-500 text-white shadow-blue-600/25'
              }`}
            >
              {isMicOn ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
              <span>{isMicOn ? 'Stop Live Mic' : 'Start Live Mic'}</span>
            </button>

            <button
              type="button"
              onClick={onToggleDockNoise}
              className={`inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold border transition ${
                isNoiseActive
                  ? 'bg-amber-500/15 border-amber-500/40 text-amber-700 dark:text-amber-300'
                  : 'bg-slate-100 dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-300'
              }`}
              title="Play ambient reefer truck & loading dock audio to benchmark WebRTC noise suppression"
            >
              {isNoiseActive ? <Volume2 className="h-3.5 w-3.5" /> : <VolumeX className="h-3.5 w-3.5" />}
              <span>Test Dock Noise</span>
            </button>
          </div>

          <div className="flex items-center gap-1.5 text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
            <span className="px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/20">
              WebRTC Noise Suppression ON
            </span>
          </div>
        </div>

        {/* Animated 24-bar Audio Waveform */}
        <div className="flex items-center gap-3 px-3 py-2 rounded-xl bg-slate-100 dark:bg-slate-950/70 border border-slate-200/80 dark:border-slate-800">
          <span className="text-[11px] font-mono uppercase tracking-wider text-slate-500 dark:text-slate-400 w-24 shrink-0">
            {isAgentSpeaking
              ? 'Sathi Speaking'
              : isMicOn
              ? 'Listening...'
              : 'Mic Standby'}
          </span>
          <div className="flex-1 flex items-center justify-center gap-1 h-7">
            {Array.from({ length: 24 }).map((_, idx) => {
              const wave = Math.sin(idx * 0.65 + framesSent) * 0.35 + 0.65;
              const heightPct = Math.min(100, Math.max(14, Math.round(activeEnergy * wave * 100)));
              return (
                <div
                  key={idx}
                  style={{ height: `${heightPct}%` }}
                  className={`w-1.5 rounded-full transition-all duration-100 ${
                    isAgentSpeaking
                      ? 'bg-cyan-500'
                      : isMicOn
                      ? 'bg-blue-500'
                      : 'bg-slate-300 dark:bg-slate-700'
                  }`}
                />
              );
            })}
          </div>
        </div>

        {micError && <p className="text-xs text-red-500">{micError}</p>}

        {/* Quick Vernacular Utterance Chips + Text/Barge-In Input */}
        <div className="space-y-2 pt-1">
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() =>
                onSendTextTurn(
                  'Look at my camera frame—check this reefer unit temperature and seal for the active truck!'
                )
              }
              className="text-[11px] px-2.5 py-1 rounded-lg bg-cyan-500/10 hover:bg-cyan-500/20 text-cyan-700 dark:text-cyan-300 border border-cyan-500/30 transition"
            >
              📷 &ldquo;Check camera frame for this truck&rdquo;
            </button>
            <button
              type="button"
              onClick={() =>
                onSendTextTurn(
                  'Bay 4 alli truck KA-19 temperature 12 degree hogide, seal damage aagide!'
                )
              }
              className="text-[11px] px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-blue-500/15 text-slate-700 dark:text-slate-300 border border-slate-200 dark:border-slate-700 transition"
            >
              🗣️ &ldquo;KA-19 temp 12°C hogide, seal damage aagide&rdquo;
            </button>
            <button
              type="button"
              onClick={() => onSendTextTurn('Wait—cooling 20 mins munche stop aaytu!')}
              className="text-[11px] px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-slate-800 hover:bg-amber-500/15 text-slate-700 dark:text-slate-300 border border-slate-200 dark:border-slate-700 transition"
            >
              ⚡ Barge-In: &ldquo;Cooling 20 mins munche stop aaytu&rdquo;
            </button>
          </div>

          <form onSubmit={handleFormSubmit} className="flex gap-2">
            <input
              type="text"
              value={textInput}
              onChange={(e) => setTextInput(e.target.value)}
              placeholder="Speak via Live Mic or type Kannada-English / Hinglish..."
              className="flex-1 rounded-xl px-3 py-1.5 text-xs bg-slate-50 dark:bg-slate-950 border border-slate-300 dark:border-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
            <button
              type="submit"
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-semibold bg-slate-800 dark:bg-slate-700 text-white hover:bg-slate-700 dark:hover:bg-slate-600 transition"
            >
              <Send className="h-3.5 w-3.5" />
              <span>Send</span>
            </button>
          </form>
        </div>
      </div>

      {/* 3. Read-Back Confirmation Card (100% Confirmation-Gated Writes) */}
      <div
        className={`rounded-2xl border p-4 transition-all ${
          pendingConfirmation?.status === 'AWAITING_SPOKEN_CONFIRMATION'
            ? 'border-amber-500 bg-amber-500/10 shadow-md shadow-amber-500/10'
            : pendingConfirmation?.status === 'CONFIRMED_AND_EXECUTED'
            ? 'border-emerald-500/40 bg-emerald-500/10'
            : pendingConfirmation?.status === 'CANCELLED'
            ? 'border-rose-500/40 bg-rose-500/10'
            : 'border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900'
        }`}
      >
        <div className="flex items-center justify-between gap-2 mb-2">
          <div className="flex items-center gap-2">
            {pendingConfirmation?.status === 'CONFIRMED_AND_EXECUTED' ? (
              <CheckCircle2 className="h-4 w-4 text-emerald-500" />
            ) : pendingConfirmation?.status === 'CANCELLED' ? (
              <XCircle className="h-4 w-4 text-rose-500" />
            ) : (
              <ShieldAlert
                className={`h-4 w-4 ${
                  pendingConfirmation ? 'text-amber-500 animate-bounce' : 'text-slate-400'
                }`}
              />
            )}
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-800 dark:text-slate-100">
              Read-Back Confirmation Gate
            </h3>
          </div>

          <span
            className={`text-[11px] font-mono font-semibold px-2 py-0.5 rounded-full ${
              pendingConfirmation?.status === 'AWAITING_SPOKEN_CONFIRMATION'
                ? 'bg-amber-500 text-slate-950 animate-pulse'
                : pendingConfirmation?.status === 'CONFIRMED_AND_EXECUTED'
                ? 'bg-emerald-500/20 text-emerald-600 dark:text-emerald-300'
                : pendingConfirmation?.status === 'CANCELLED'
                ? 'bg-rose-500/20 text-rose-600 dark:text-rose-300'
                : 'bg-slate-200 dark:bg-slate-800 text-slate-500'
            }`}
          >
            {pendingConfirmation?.status === 'AWAITING_SPOKEN_CONFIRMATION'
              ? 'LISTENING FOR CONFIRMATION...'
              : pendingConfirmation?.status === 'CONFIRMED_AND_EXECUTED'
              ? 'CONFIRMED & EXECUTED'
              : pendingConfirmation?.status === 'CANCELLED'
              ? 'CANCELLED — NO WRITES'
              : '100% GATED WRITES'}
          </span>
        </div>

        {pendingConfirmation ? (
          <div className="space-y-2.5">
            <p className="text-xs font-medium text-slate-800 dark:text-slate-200">
              {pendingConfirmation.readback_summary}
            </p>
            <ul className="text-xs space-y-1 text-slate-600 dark:text-slate-300 font-mono">
              <li>
                1. Incident to Log: {pendingConfirmation.detected_temp_c}°C ({pendingConfirmation.duration_mins}m) + SHA-256 Camera Snapshot
              </li>
              <li>
                2. Bay to Reserve: {pendingConfirmation.target_bay_id} for {pendingConfirmation.shipment_id}
              </li>
              <li>
                3. QA Notification: Cite {pendingConfirmation.sop_id} (
                {latestQaStatus ?? 'PENDING_QA_DISPOSITION'})
              </li>
            </ul>

            {pendingConfirmation.status === 'AWAITING_SPOKEN_CONFIRMATION' && (
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="button"
                  onClick={onManualConfirm}
                  disabled={isWalkthroughBusy}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold bg-amber-500 hover:bg-amber-400 text-slate-950 transition disabled:opacity-50"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  <span>Say &ldquo;Haudu / Confirm&rdquo; or Click to Confirm</span>
                </button>

                <button
                  type="button"
                  onClick={onManualCancel}
                  disabled={isWalkthroughBusy}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border border-rose-500/40 bg-rose-500/10 hover:bg-rose-500/20 text-rose-600 dark:text-rose-300 transition disabled:opacity-50"
                >
                  <XCircle className="h-3.5 w-3.5" />
                  <span>Cancel</span>
                </button>
              </div>
            )}
          </div>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-slate-500 dark:text-slate-400">
              No write tool executes without spoken read-back confirmation.
            </p>
            <button
              type="button"
              disabled={isWalkthroughBusy}
              onClick={() => onRunGuidedStep('detect_and_stage', captureCurrentFrameJpeg())}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-slate-900 dark:bg-slate-800 hover:bg-blue-600 text-white border border-slate-700 transition disabled:opacity-50"
            >
              <Play className="h-3 w-3" />
              <span>Quick-Test Tool Pipeline</span>
            </button>
          </div>
        )}
      </div>

      {/* 4. Live Vernacular Transcript Stream */}
      <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-3.5">
        <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-2">
          Live Kannada-English / Hinglish Transcript
        </h3>
        <div className="max-h-36 overflow-y-auto space-y-1.5 text-xs pr-1">
          {transcripts.length === 0 && !partialUserText && !partialAgentText && (
            <p className="text-slate-400 dark:text-slate-500 italic">
              Hold a reefer display photo on your phone in front of the webcam, click &ldquo;Detect Reefer Pic&rdquo; or &ldquo;Start Live Mic&rdquo;, and speak...
            </p>
          )}
          {transcripts.map((entry) => (
            <div key={entry.id} className="leading-relaxed">
              <span
                className={`font-bold mr-1.5 ${
                  entry.speaker === 'user'
                    ? 'text-blue-600 dark:text-blue-400'
                    : entry.speaker === 'agent'
                    ? 'text-emerald-600 dark:text-emerald-400'
                    : 'text-amber-500'
                }`}
              >
                {entry.speaker === 'user'
                  ? 'Supervisor:'
                  : entry.speaker === 'agent'
                  ? 'ColdChain Sathi:'
                  : 'Vision / System:'}
              </span>
              <span className="text-slate-700 dark:text-slate-200">{entry.text}</span>
            </div>
          ))}
          {partialUserText && (
            <div className="opacity-75">
              <span className="font-bold text-blue-500 mr-1.5">Supervisor (live):</span>
              <span>{partialUserText}</span>
            </div>
          )}
          {partialAgentText && (
            <div className="opacity-85">
              <span className="font-bold text-emerald-500 mr-1.5">ColdChain Sathi (speaking):</span>
              <span>{partialAgentText}</span>
            </div>
          )}
        </div>
      </div>
    </section>
  );
};
