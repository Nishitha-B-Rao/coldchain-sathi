import React, { useState } from 'react';
import {
  BookOpenCheck,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  Copy,
  FileCheck2,
  Hash,
  MapPin,
  PauseCircle,
  ShieldCheck,
  Snowflake,
  Truck,
} from 'lucide-react';
import type {
  ColdBay,
  ExcursionEvent,
  QaEscalation,
  ResponseAction,
  Shipment,
  SopMatch,
  TimelineEvent,
} from '../types';

interface OpsDashboardPanelProps {
  activeShipment: Shipment | null;
  shipments: Shipment[];
  coldBays: ColdBay[];
  citedSop: SopMatch | null;
  excursions: ExcursionEvent[];
  actions: ResponseAction[];
  qaEscalations: QaEscalation[];
  timeline: TimelineEvent[];
  onSelectShipment: (shipmentIdOrTruck: string) => void;
  onQaDecision: (escalationId: string, decision: 'QUARANTINE_APPROVED' | 'HOLD_FOR_INSPECTION') => Promise<void>;
}

export const OpsDashboardPanel: React.FC<OpsDashboardPanelProps> = ({
  activeShipment,
  shipments,
  coldBays,
  citedSop,
  excursions,
  actions,
  qaEscalations,
  timeline,
  onSelectShipment,
  onQaDecision,
}) => {
  const [copiedHash, setCopiedHash] = useState<string | null>(null);
  const [submittingQaId, setSubmittingQaId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<'split' | 'qa_only'>('split');

  const pendingQaCount = qaEscalations.filter((q) => q.status === 'PENDING_QA_DISPOSITION').length;

  const copySha256 = (hash: string) => {
    navigator.clipboard.writeText(hash).catch(() => {});
    setCopiedHash(hash);
    window.setTimeout(() => setCopiedHash(null), 1800);
  };

  const handleDecision = async (
    escalationId: string,
    decision: 'QUARANTINE_APPROVED' | 'HOLD_FOR_INSPECTION'
  ) => {
    setSubmittingQaId(escalationId);
    try {
      await onQaDecision(escalationId, decision);
    } finally {
      setSubmittingQaId(null);
    }
  };

  const shipmentStatusBadge = (status?: string) => {
    if (status === 'EXCURSION') {
      return 'bg-red-600 text-white border-red-400 animate-pulse shadow-sm shadow-red-500/40';
    }
    if (status === 'QUARANTINED') {
      return 'bg-emerald-600 text-white border-emerald-400';
    }
    if (status === 'QA_HOLD') {
      return 'bg-amber-500 text-slate-950 border-amber-400';
    }
    return 'bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30';
  };

  // Default grounded SOP preview before first query shows empty state cleanly, or live retrieved SOP
  const latestExcursion = excursions[0] ?? null;

  return (
    <section className="flex flex-col gap-3.5">
      {/* Header + View Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-bold uppercase tracking-wider text-slate-800 dark:text-slate-200">
            Enterprise Ops &amp; QA Escalation Dashboard
          </h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Live PostgreSQL + pgvector RAG Grounding, Immutable SHA-256 Evidence &amp; Human-in-the-Loop QA
          </p>
        </div>

        <div className="inline-flex rounded-xl p-0.5 bg-slate-200/80 dark:bg-slate-800 border border-slate-300 dark:border-slate-700 text-xs">
          <button
            type="button"
            onClick={() => setActiveTab('split')}
            className={`px-3 py-1 rounded-lg font-semibold transition ${
              activeTab === 'split'
                ? 'bg-white dark:bg-slate-900 text-slate-900 dark:text-white shadow-sm'
                : 'text-slate-600 dark:text-slate-400'
            }`}
          >
            Unified Ops + QA View
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('qa_only')}
            className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-lg font-semibold transition ${
              activeTab === 'qa_only'
                ? 'bg-white dark:bg-slate-900 text-slate-900 dark:text-white shadow-sm'
                : 'text-slate-600 dark:text-slate-400'
            }`}
          >
            <span>QA Officer Inbox</span>
            {pendingQaCount > 0 && (
              <span className="px-1.5 py-0.2 rounded-full bg-red-600 text-white text-[10px] font-mono">
                {pendingQaCount}
              </span>
            )}
          </button>
        </div>
      </div>

      {activeTab === 'split' && (
        <>
          {/* 1. Active Shipment Card + Cold-Storage Bays Strip */}
          <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 shadow-sm space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-base font-extrabold text-slate-900 dark:text-white">
                    Active Shipment: {activeShipment?.shipment_id ?? 'Batch #402'}
                  </span>
                  <span className="inline-flex items-center gap-1 text-xs font-mono px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                    <Truck className="h-3.5 w-3.5 text-blue-500" />
                    {activeShipment?.truck_number ?? 'KA-19'} • {activeShipment?.bay_location ?? 'Bay 4'}
                  </span>
                </div>
                <p className="text-xs sm:text-sm text-slate-600 dark:text-slate-300 font-medium">
                  {activeShipment?.cargo_type ?? 'Vaccines (mRNA)'} &nbsp;|&nbsp; Allowed:{' '}
                  <strong className="text-slate-900 dark:text-white">
                    {activeShipment?.allowed_range ?? '2–8°C'}
                  </strong>{' '}
                  &nbsp;|&nbsp; {activeShipment?.origin ?? 'Hyderabad Pharma SEZ'} →{' '}
                  {activeShipment?.destination ?? 'Bengaluru Peenya Hub'}
                </p>
              </div>

              <span
                className={`px-3 py-1 rounded-full text-xs font-extrabold tracking-wider uppercase border ${shipmentStatusBadge(
                  activeShipment?.status
                )}`}
              >
                {activeShipment?.status?.replace(/_/g, ' ') ?? 'IN TRANSIT'}
              </span>
            </div>

            {/* Prerequisite Hub ERP Manifest: All 6 Pre-Registered Incoming Trucks */}
            {shipments.length > 0 && (
              <div className="pt-1 border-t border-slate-100 dark:border-slate-800/80">
                <div className="flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400 mb-1.5">
                  <span className="font-semibold uppercase tracking-wider">
                    Hub ERP Manifest (6 Scheduled Reefers — Click or Speak Truck Plate):
                  </span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {shipments.map((s) => {
                    const isSelected = s.shipment_id === activeShipment?.shipment_id;
                    return (
                      <button
                        key={s.shipment_id}
                        type="button"
                        onClick={() => onSelectShipment(s.shipment_id)}
                        className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-mono border transition ${
                          isSelected
                            ? 'bg-blue-600 text-white border-blue-500 font-bold shadow-sm'
                            : 'bg-slate-50 dark:bg-slate-950/60 border-slate-200 dark:border-slate-800 text-slate-700 dark:text-slate-300 hover:border-blue-400'
                        }`}
                      >
                        <span>{s.truck_number}</span>
                        <span className="opacity-70">•</span>
                        <span>{s.shipment_id}</span>
                        <span className="opacity-70">({s.allowed_range})</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Cold-Storage Quarantine Bays */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-1">
              {coldBays.map((bay) => {
                const isReserved = bay.status === 'RESERVED';
                const isAvailable = bay.status === 'AVAILABLE';
                return (
                  <div
                    key={bay.bay_id}
                    className={`rounded-xl p-2.5 border text-xs transition ${
                      isReserved
                        ? 'border-emerald-500/50 bg-emerald-500/10'
                        : isAvailable
                        ? 'border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/60'
                        : 'border-slate-200 dark:border-slate-800 opacity-60 bg-slate-100 dark:bg-slate-950/30'
                    }`}
                  >
                    <div className="flex items-center justify-between font-bold">
                      <span className="inline-flex items-center gap-1 text-slate-800 dark:text-slate-100">
                        <Snowflake className="h-3 w-3 text-cyan-500" />
                        {bay.bay_id}
                      </span>
                      <span
                        className={`text-[10px] font-mono px-1.5 py-0.5 rounded ${
                          isReserved
                            ? 'bg-emerald-500 text-slate-950 font-bold'
                            : isAvailable
                            ? 'bg-blue-500/15 text-blue-600 dark:text-blue-400'
                            : 'bg-slate-500/20 text-slate-500'
                        }`}
                      >
                        {bay.status}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400">
                      <span>{bay.temp_range}</span>
                      <span className="inline-flex items-center gap-0.5">
                        <MapPin className="h-3 w-3" />
                        {bay.distance_m}m
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* 2. Grounded SOP Citation Card */}
          <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
              <div className="flex items-center gap-2">
                <BookOpenCheck className="h-4 w-4 text-indigo-500" />
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-800 dark:text-slate-100">
                  Grounded SOP Citation (Cross-Language RAG)
                </h3>
              </div>

              {citedSop ? (
                <div className="flex items-center gap-1.5">
                  <span className="text-[11px] font-mono font-bold px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-600 dark:text-indigo-300 border border-indigo-500/30">
                    {citedSop.sop_id}
                  </span>
                  <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-600 dark:text-emerald-300">
                    {(citedSop.similarity * 100).toFixed(1)}% cosine match
                  </span>
                  <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400">
                    {citedSop.embedding_model}
                  </span>
                </div>
              ) : (
                <span className="text-[11px] font-mono text-slate-400">
                  pgvector • 8 Enterprise SOPs Indexed
                </span>
              )}
            </div>

            {citedSop ? (
              <div className="rounded-xl bg-indigo-500/5 border border-indigo-500/20 p-3 space-y-1">
                <p className="text-xs font-bold text-slate-900 dark:text-white">
                  {citedSop.sop_id}: {citedSop.title}
                </p>
                <p className="text-xs leading-relaxed text-slate-600 dark:text-slate-300">
                  &ldquo;{citedSop.content}&rdquo;
                </p>
              </div>
            ) : (
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Awaiting exception query — <code className="font-mono">search_coldchain_sops()</code>{' '}
                maps Kannada-English / Hinglish speech to English pharmaceutical SOP vectors in real time.
              </p>
            )}
          </div>

          {/* 3. Chronological Incident Timeline + Live Action Log & SHA-256 Evidence */}
          <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 shadow-sm space-y-3.5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <FileCheck2 className="h-4 w-4 text-emerald-500" />
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-800 dark:text-slate-100">
                  Incident Timeline, Action Log &amp; Immutable Evidence
                </h3>
              </div>
              <span className="text-[11px] font-mono text-slate-500 dark:text-slate-400">
                {timeline.length} timeline step{timeline.length === 1 ? '' : 's'} • {actions.length} write{actions.length === 1 ? '' : 's'}
              </span>
            </div>

            {/* Step-by-Step Chronological Incident Timeline */}
            {timeline.length > 0 && (
              <div className="rounded-xl bg-slate-50 dark:bg-slate-950/70 border border-slate-200/80 dark:border-slate-800 p-3 max-h-52 overflow-y-auto">
                <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-2">
                  Chronological Incident History (UTC)
                </div>
                <ol className="relative border-l-2 border-slate-300 dark:border-slate-700 ml-2 space-y-2.5">
                  {timeline.map((ev) => {
                    const timePart = ev.created_at_utc.includes('T')
                      ? ev.created_at_utc.split('T')[1].replace('Z', '')
                      : ev.created_at_utc;
                    const dotColor =
                      ev.stage === 'CONFIRMATION_CANCELLED' || ev.stage === 'STORAGE_UNAVAILABLE'
                        ? 'bg-rose-500'
                        : ev.stage === 'CONFIRMATION_STAGED'
                        ? 'bg-amber-500'
                        : ev.stage === 'VISION_DETECTED'
                        ? 'bg-cyan-500'
                        : ev.stage === 'SOP_RETRIEVED'
                        ? 'bg-indigo-500'
                        : 'bg-emerald-500';

                    return (
                      <li key={ev.event_id} className="ml-3.5 text-xs">
                        <span
                          className={`absolute -left-[7px] mt-1.5 h-3 w-3 rounded-full border-2 border-white dark:border-slate-950 ${dotColor}`}
                        />
                        <div className="flex flex-wrap items-baseline gap-2">
                          <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400 shrink-0">
                            {timePart}
                          </span>
                          <span className="font-semibold text-slate-800 dark:text-slate-100">
                            {ev.title}
                          </span>
                        </div>
                        {ev.detail && (
                          <p className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5 truncate">
                            {ev.detail}
                          </p>
                        )}
                      </li>
                    );
                  })}
                </ol>
              </div>
            )}

            {actions.length === 0 && timeline.length === 0 ? (
              <p className="text-xs text-slate-500 dark:text-slate-400 py-2">
                No write actions executed yet. Confirmed actions (`log_excursion_event`,{' '}
                `reserve_storage_bay`, `notify_qa_manager`) appear here with UTC timestamps and SHA-256
                photo hashes.
              </p>
            ) : (
              <div className="space-y-2 max-h-52 overflow-y-auto pr-1">
                {actions.map((act) => (
                  <div
                    key={act.action_id}
                    className="flex items-start justify-between gap-3 p-2.5 rounded-xl bg-slate-50 dark:bg-slate-950/60 border border-slate-200/80 dark:border-slate-800 text-xs"
                  >
                    <div className="flex items-start gap-2">
                      <CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0 mt-0.5" />
                      <div>
                        <p className="font-semibold text-slate-800 dark:text-slate-100">
                          {act.summary}
                        </p>
                        <div className="flex flex-wrap items-center gap-2 mt-0.5 text-[11px] font-mono text-slate-500 dark:text-slate-400">
                          <span className="inline-flex items-center gap-1">
                            <Clock className="h-3 w-3" />
                            {act.executed_at_utc}
                          </span>
                          <span>•</span>
                          <span>
                            {act.confirmed_by_voice ? 'Voice Confirmed' : 'QA Officer Signed'}
                          </span>
                        </div>
                      </div>
                    </div>
                    <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-600 dark:text-emerald-300 shrink-0">
                      {act.action_type}
                    </span>
                  </div>
                ))}
              </div>
            )}

            {/* Latest Captured Immutable Evidence Strip */}
            {latestExcursion && (
              <div className="flex flex-col sm:flex-row items-start sm:items-center gap-3 p-3 rounded-xl bg-slate-100 dark:bg-slate-950 border border-slate-200 dark:border-slate-800">
                <img
                  src={latestExcursion.image_url}
                  alt={`Excursion ${latestExcursion.excursion_id} snapshot`}
                  className="w-28 h-16 object-cover rounded-lg border border-slate-300 dark:border-slate-700 shrink-0"
                />
                <div className="flex-1 min-w-0 space-y-1 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-bold text-slate-900 dark:text-white">
                      Snapshot {latestExcursion.excursion_id} ({latestExcursion.detected_temp_c}°C •{' '}
                      {latestExcursion.duration_mins} mins)
                    </span>
                    <span className="text-[11px] font-mono text-slate-500">
                      {latestExcursion.captured_at_utc}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5 text-[11px] font-mono text-slate-600 dark:text-slate-300">
                    <Hash className="h-3.5 w-3.5 text-cyan-500 shrink-0" />
                    <span className="truncate">SHA-256: {latestExcursion.sha256_hash}</span>
                    <button
                      type="button"
                      onClick={() => copySha256(latestExcursion.sha256_hash)}
                      className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-slate-200 dark:bg-slate-800 hover:bg-slate-300 dark:hover:bg-slate-700 text-[10px] shrink-0"
                    >
                      <Copy className="h-3 w-3" />
                      <span>{copiedHash === latestExcursion.sha256_hash ? 'Copied' : 'Copy'}</span>
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </>
      )}

      {/* 4. QA Officer Escalation Inbox (End-to-End Human-in-the-Loop Disposition) */}
      <div className="rounded-2xl border-2 border-indigo-500/30 bg-white dark:bg-slate-900 p-4 shadow-sm space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ClipboardCheck className="h-4 w-4 text-indigo-500" />
            <div>
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900 dark:text-white">
                QA Officer Escalation Inbox (Human-in-the-Loop Disposition)
              </h3>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                AI never declares vaccines safe or unsafe — final disposition belongs strictly to QA
              </p>
            </div>
          </div>

          <span className="text-[11px] font-mono px-2.5 py-0.5 rounded-full bg-indigo-500/15 text-indigo-600 dark:text-indigo-300 font-semibold">
            {qaEscalations.length} Ticket{qaEscalations.length === 1 ? '' : 's'}
          </span>
        </div>

        {qaEscalations.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-300 dark:border-slate-800 p-4 text-center text-xs text-slate-500 dark:text-slate-400">
            No escalated QA tickets yet. Once `notify_qa_manager()` executes after voice confirmation,
            the live QA ticket appears here with photo evidence, SOP citation, and disposition controls.
          </div>
        ) : (
          <div className="space-y-3">
            {qaEscalations.map((esc) => {
              const isPending = esc.status === 'PENDING_QA_DISPOSITION';
              return (
                <div
                  key={esc.escalation_id}
                  className="rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/70 p-3.5 space-y-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-extrabold font-mono text-slate-900 dark:text-white">
                        {esc.escalation_id} • {esc.shipment_id}
                      </span>
                      <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-red-500/15 text-red-600 dark:text-red-400 font-bold">
                        {esc.severity}
                      </span>
                      <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-600 dark:text-indigo-300 font-semibold">
                        Cited: {esc.sop_id}
                      </span>
                    </div>

                    <span
                      className={`text-[11px] font-mono font-bold px-2.5 py-0.5 rounded-full ${
                        isPending
                          ? 'bg-amber-500/20 text-amber-700 dark:text-amber-300 border border-amber-500/40 animate-pulse'
                          : esc.status === 'QUARANTINE_APPROVED'
                          ? 'bg-emerald-600 text-white border border-emerald-400 shadow-sm'
                          : 'bg-amber-600 text-white border border-amber-400 shadow-sm'
                      }`}
                    >
                      {esc.status === 'QUARANTINE_APPROVED'
                        ? '✓ QUARANTINE APPROVED'
                        : esc.status === 'HOLD_FOR_INSPECTION'
                        ? '⏸ ON QA HOLD'
                        : esc.status}
                    </span>
                  </div>

                  <div className="flex flex-col md:flex-row gap-3">
                    {esc.image_url && (
                      <img
                        src={esc.image_url}
                        alt={`QA Evidence ${esc.excursion_id}`}
                        className="w-full md:w-36 h-24 object-cover rounded-lg border border-slate-300 dark:border-slate-700 shrink-0"
                      />
                    )}
                    <div className="flex-1 min-w-0 space-y-1.5 text-xs">
                      <p className="font-medium text-slate-800 dark:text-slate-200">{esc.summary}</p>
                      <p className="text-[11px] text-slate-500 dark:text-slate-400 line-clamp-2 font-mono">
                        Transcript: {esc.transcript_excerpt}
                      </p>
                      <p className="text-[11px] font-mono text-slate-500 truncate">
                        Evidence SHA-256: {esc.sha256_hash} • {esc.created_at_utc}
                      </p>
                    </div>
                  </div>

                  {/* Human-in-the-loop QA Officer Action Buttons */}
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-200 dark:border-slate-800">
                    <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">
                      {isPending
                        ? 'Authorized QA Officer Action:'
                        : `Final QA Disposition Recorded: ${esc.status.replace(/_/g, ' ')}`}
                    </span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={submittingQaId === esc.escalation_id || esc.status === 'QUARANTINE_APPROVED'}
                        onClick={() => handleDecision(esc.escalation_id, 'QUARANTINE_APPROVED')}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold bg-emerald-600 hover:bg-emerald-500 text-white transition disabled:opacity-60"
                      >
                        <ShieldCheck className="h-3.5 w-3.5" />
                        <span>
                          {esc.status === 'QUARANTINE_APPROVED' ? 'Quarantine Approved ✓' : 'Approve Quarantine'}
                        </span>
                      </button>

                      <button
                        type="button"
                        disabled={submittingQaId === esc.escalation_id || esc.status === 'HOLD_FOR_INSPECTION'}
                        onClick={() => handleDecision(esc.escalation_id, 'HOLD_FOR_INSPECTION')}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold bg-amber-500 hover:bg-amber-400 text-slate-950 transition disabled:opacity-60"
                      >
                        <PauseCircle className="h-3.5 w-3.5" />
                        <span>{esc.status === 'HOLD_FOR_INSPECTION' ? 'Placed on Hold ✓' : 'Hold'}</span>
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
};
