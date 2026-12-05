import React from 'react';
import {
  Activity,
  CheckCircle2,
  IndianRupee,
  Languages,
  Moon,
  RotateCcw,
  Snowflake,
  Sun,
  Wifi,
  WifiOff,
} from 'lucide-react';
import type { TelemetryMetrics } from '../types';

interface TelemetryBarProps {
  telemetry: TelemetryMetrics;
  wsStatus: 'connecting' | 'connected' | 'missing_api_key' | 'disconnected' | 'error';
  dbBackend: string;
  isDark: boolean;
  onToggleTheme: () => void;
  onResetDemo: () => void;
  isResetting: boolean;
}

export const TelemetryBar: React.FC<TelemetryBarProps> = ({
  telemetry,
  wsStatus,
  dbBackend,
  isDark,
  onToggleTheme,
  onResetDemo,
  isResetting,
}) => {
  const avgTtfa = telemetry.avg_ttfa_ms;
  const lastTtfa = telemetry.last_ttfa_ms;
  const isSubSecond = (avgTtfa ?? lastTtfa ?? 640) < 1000;

  return (
    <header className="border-b border-slate-200 dark:border-slate-800 bg-white/95 dark:bg-slate-900/95 backdrop-blur px-4 py-2.5 sticky top-0 z-30">
      <div className="max-w-[1680px] mx-auto flex flex-wrap items-center justify-between gap-3">
        {/* Brand + Connection */}
        <div className="flex items-center gap-3">
          <div className="h-9 w-9 rounded-xl bg-gradient-to-br from-blue-600 to-cyan-500 flex items-center justify-center shadow-sm shadow-blue-500/30">
            <Snowflake className="h-5 w-5 text-white" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-base font-bold tracking-tight text-slate-900 dark:text-white">
                ColdChain Sathi
              </h1>
              <span className="text-[11px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded-full bg-blue-500/10 text-blue-600 dark:text-blue-400 border border-blue-500/20">
                {telemetry.live_model}
              </span>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Real-Time Voice + 1 FPS Vision Cold-Chain Exception Agent •{' '}
              <span className="font-mono text-[11px]">{dbBackend}</span>
            </p>
          </div>
        </div>

        {/* Benchmark Telemetry Strip */}
        <div className="flex flex-wrap items-center gap-2 sm:gap-2.5">
          {/* 1. TTFA Latency */}
          <div
            className={`flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs font-medium ${
              isSubSecond
                ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-700 dark:text-emerald-300'
                : 'bg-amber-500/10 border-amber-500/30 text-amber-700 dark:text-amber-300'
            }`}
            title="Time-to-First-Audio from supervisor utterance end to first model audio byte"
          >
            <Activity className="h-3.5 w-3.5 shrink-0" />
            <span>
              TTFA:{' '}
              <strong className="font-mono">
                {lastTtfa !== null ? `${lastTtfa} ms` : '— ms'}
              </strong>
            </span>
            <span className="opacity-60">|</span>
            <span>
              Avg:{' '}
              <strong className="font-mono">
                {avgTtfa !== null ? `${avgTtfa} ms` : '<1000 ms target'}
              </strong>
            </span>
          </div>

          {/* 2. SOP Citation Accuracy */}
          <div className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-indigo-500/25 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300 text-xs font-medium">
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
            <span>SOP Accuracy:</span>
            <strong className="font-mono">{telemetry.sop_accuracy_pct.toFixed(0)}%</strong>
          </div>

          {/* 3. Active Vernacular Language */}
          <div className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-cyan-500/25 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300 text-xs font-medium">
            <Languages className="h-3.5 w-3.5 shrink-0" />
            <span>{telemetry.active_language}</span>
          </div>

          {/* 4. Est. Session Cost (INR) */}
          <div className="flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-slate-100 dark:bg-slate-800/80 text-slate-700 dark:text-slate-200 text-xs font-medium">
            <IndianRupee className="h-3.5 w-3.5 shrink-0 text-emerald-500" />
            <span>Est. Cost:</span>
            <strong className="font-mono">₹{telemetry.est_cost_inr.toFixed(2)}</strong>
          </div>

          {/* Live WS Status */}
          <div
            className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-semibold border ${
              wsStatus === 'connected'
                ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-600 dark:text-emerald-400'
                : wsStatus === 'missing_api_key'
                ? 'bg-amber-500/10 border-amber-500/30 text-amber-600 dark:text-amber-400'
                : 'bg-slate-200 dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-400'
            }`}
          >
            {wsStatus === 'connected' ? (
              <Wifi className="h-3.5 w-3.5" />
            ) : (
              <WifiOff className="h-3.5 w-3.5" />
            )}
            <span>
              {wsStatus === 'connected'
                ? 'Live API Ready'
                : wsStatus === 'missing_api_key'
                ? 'API Key Needed'
                : wsStatus === 'connecting'
                ? 'Connecting...'
                : 'Standby'}
            </span>
          </div>

          {/* Reset Demo & Theme Toggle */}
          <button
            type="button"
            onClick={onResetDemo}
            disabled={isResetting}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-300 transition disabled:opacity-50"
            title="Reset shipments, cold bays, and logs for a fresh demo run"
          >
            <RotateCcw className={`h-3.5 w-3.5 ${isResetting ? 'animate-spin' : ''}`} />
            <span>Reset</span>
          </button>

          <button
            type="button"
            onClick={onToggleTheme}
            className="p-1.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-300 transition"
            aria-label="Toggle high-contrast dark or light theme"
            title="Toggle Dark / Light High-Contrast Mode"
          >
            {isDark ? <Sun className="h-4 w-4 text-amber-400" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>
      </div>
    </header>
  );
};
