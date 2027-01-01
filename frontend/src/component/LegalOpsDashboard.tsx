import React, { useCallback, useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Clock3,
  Download,
  FileText,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react';
import { API_BASE_URL } from '../config/api';

interface DocumentRecord {
  job_id: string;
  filename: string;
  business_unit: string;
  document_category: string;
  ocr_confidence: number | null;
  requires_manual_review: boolean;
  created_at: string | null;
}

interface DashboardMetrics {
  status: string;
  system_health: string;
  document_metrics: {
    total_processed: number;
    average_ocr_confidence: number;
    requires_manual_review: number;
  };
  risk_distribution: {
    high: number;
    medium: number;
    low: number;
  };
  governance_metrics: {
    total_reviews: number;
    acceptances: number;
    rejections: number;
    escalations: number;
  };
  vector_store: {
    status: 'connected' | 'not_configured' | 'misconfigured' | 'unavailable';
    collection: string;
    points_count: number | null;
    vectors_count: number | null;
  };
  pipeline_observability: {
    window_hours: number;
    node_executions: number;
    nodes: Array<{
      name: string;
      runs: number;
      failures: number;
      average_duration_ms: number | null;
    }>;
  };
}

interface LegalOpsDashboardProps {
  userName: string;
  onOpenWorkspace: () => void;
  onSelectDocument: (jobId: string) => void;
}

type DateRange = '7d' | '30d' | 'all';

const formatDocumentDate = (value: string | null) => {
  if (!value) return 'Date unavailable';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return 'Date unavailable';
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  }).format(date);
};

const formatError = (error: unknown) => {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
  }
  return 'Dashboard data could not be loaded. Check your connection and try again.';
};

export const LegalOpsDashboard: React.FC<LegalOpsDashboardProps> = ({
  userName,
  onOpenWorkspace,
  onSelectDocument,
}) => {
  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [dateRange, setDateRange] = useState<DateRange>('30d');
  const [reviewOnly, setReviewOnly] = useState(false);
  const [search, setSearch] = useState('');
  const [showAllDocuments, setShowAllDocuments] = useState(false);

  const loadDashboard = useCallback(async (showInitialLoading = false) => {
    if (showInitialLoading) setLoading(true);
    setRefreshing(true);
    setError('');
    try {
      const [telemetryResponse, historyResponse] = await Promise.all([
        axios.get<DashboardMetrics>(`${API_BASE_URL}/monitoring/telemetry`),
        axios.get<DocumentRecord[]>(`${API_BASE_URL}/documents/history`),
      ]);
      setMetrics(telemetryResponse.data);
      setDocuments(Array.isArray(historyResponse.data) ? historyResponse.data : []);
      setLastUpdated(new Date());
    } catch (loadError) {
      setError(formatError(loadError));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadDashboard(true);
    const intervalId = window.setInterval(() => {
      void loadDashboard();
    }, 60_000);
    return () => window.clearInterval(intervalId);
  }, [loadDashboard]);

  const filteredDocuments = useMemo(() => {
    const cutoff = dateRange === 'all'
      ? null
      : Date.now() - (dateRange === '7d' ? 7 : 30) * 24 * 60 * 60 * 1000;
    const query = search.trim().toLowerCase();

    return documents.filter((document) => {
      if (reviewOnly && !document.requires_manual_review) return false;
      if (cutoff !== null) {
        const createdAt = document.created_at ? new Date(document.created_at).getTime() : NaN;
        if (!Number.isFinite(createdAt) || createdAt < cutoff) return false;
      }
      if (query && ![
        document.filename,
        document.business_unit,
        document.document_category,
      ].some((value) => value?.toLowerCase().includes(query))) return false;
      return true;
    });
  }, [dateRange, documents, reviewOnly, search]);

  const exportDocuments = () => {
    const columns = ['Document ID', 'File name', 'Business unit', 'Category', 'OCR confidence', 'Manual review required', 'Created at (IST)'];
    const rows = filteredDocuments.map((document) => [
      document.job_id,
      document.filename,
      document.business_unit,
      document.document_category,
      document.ocr_confidence ?? '',
      document.requires_manual_review ? 'Yes' : 'No',
      document.created_at ? new Intl.DateTimeFormat('en-IN', {
        timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short',
      }).format(new Date(document.created_at)) : '',
    ]);
    const escapeCell = (value: unknown) => {
      const text = String(value ?? '');
      return '"' + text.replace(/"/g, '""') + '"';
    };
    const csv = [columns, ...rows].map((row) => row.map(escapeCell).join(',')).join('\\r\\n');
    const blob = new Blob(['\\uFEFF', csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'legal-document-register.csv';
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const riskLevels = [
    { key: 'high', label: 'High', value: metrics?.risk_distribution.high ?? 0, color: 'bg-rose-600', text: 'text-rose-700' },
    { key: 'medium', label: 'Medium', value: metrics?.risk_distribution.medium ?? 0, color: 'bg-amber-500', text: 'text-amber-700' },
    { key: 'low', label: 'Low', value: metrics?.risk_distribution.low ?? 0, color: 'bg-emerald-600', text: 'text-emerald-700' },
  ];
  const totalRisks = Math.max(riskLevels.reduce((sum, item) => sum + item.value, 0), 1);
  const healthy = metrics?.system_health.toLowerCase().startsWith('optimal');

  if (loading) {
    return (
      <div className="min-h-full bg-slate-50 p-6 sm:p-8">
        <div className="mx-auto max-w-7xl animate-pulse space-y-6">
          <div className="h-28 rounded-xl bg-white shadow-sm" />
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
            {[0, 1, 2, 3, 4].map((item) => <div key={item} className="h-32 rounded-xl bg-white shadow-sm" />)}
          </div>
          <div className="grid gap-6 lg:grid-cols-5">
            <div className="h-72 rounded-xl bg-white shadow-sm lg:col-span-3" />
            <div className="h-72 rounded-xl bg-white shadow-sm lg:col-span-2" />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-full bg-[#F3F6F9] px-4 py-6 text-slate-900 sm:px-7 sm:py-8">
      <div className="mx-auto max-w-7xl space-y-6">
        <section className="flex flex-col justify-between gap-5 rounded-xl border border-slate-200 bg-white px-5 py-5 shadow-sm sm:flex-row sm:items-center sm:px-7">
          <div>
            <p className="mb-2 flex items-center gap-2 text-[11px] font-bold uppercase tracking-[0.16em] text-slate-500">
              <span className="h-2 w-2 rounded-full bg-[#00A3E0]" />
              Legal operations / Overview
            </p>
            <h1 className="text-2xl font-semibold tracking-tight text-slate-950 sm:text-3xl">
              Welcome, {userName.split(' ')[0]}
            </h1>
            <p className="mt-1 text-sm text-slate-600">
              Review document activity, risk signals, and governance actions.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <div className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-xs font-semibold ${
              healthy
                ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                : 'border-amber-200 bg-amber-50 text-amber-900'
            }`}>
              {healthy ? <CheckCircle2 className="h-4 w-4" /> : <AlertTriangle className="h-4 w-4" />}
              {healthy ? 'Services available' : metrics ? 'Service health needs attention' : 'Service health unavailable'}
            </div>
            <button
              type="button"
              onClick={() => void loadDashboard()}
              disabled={refreshing}
              className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 disabled:cursor-wait disabled:opacity-60"
              aria-label="Refresh dashboard data"
            >
              <RefreshCw className={`h-4 w-4 ${refreshing ? 'animate-spin' : ''}`} />
              Refresh
            </button>
            <button
              type="button"
              onClick={onOpenWorkspace}
              className="inline-flex items-center gap-2 rounded-lg bg-[#002B49] px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-[#003B73]"
            >
              <FileText className="h-4 w-4" />
              Open workspace
              <ArrowUpRight className="h-4 w-4" />
            </button>
          </div>
        </section>

        {error && (
          <div className="flex flex-col justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900 sm:flex-row sm:items-center">
            <p role="alert">{error}</p>
            <button
              type="button"
              onClick={() => void loadDashboard()}
              className="shrink-0 font-semibold underline underline-offset-2"
            >
              Try again
            </button>
          </div>
        )}

        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
          <button
            type="button"
            onClick={() => setReviewOnly(false)}
            aria-pressed={!reviewOnly}
            className={`rounded-xl border bg-white p-5 text-left shadow-sm transition hover:-translate-y-0.5 hover:shadow-md ${
              !reviewOnly ? 'border-[#00A3E0] ring-1 ring-[#00A3E0]/20' : 'border-slate-200'
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">Documents processed</span>
              <span className="rounded-lg bg-sky-50 p-2 text-sky-800"><FileText className="h-4 w-4" /></span>
            </div>
            <p className="mt-4 text-3xl font-semibold tabular-nums text-slate-950">
              {metrics?.document_metrics.total_processed ?? '—'}
            </p>
            <p className="mt-1 text-xs text-slate-500">Organization-wide total · select to view your activity</p>
          </button>

          <button
            type="button"
            onClick={() => setReviewOnly((current) => !current)}
            aria-pressed={reviewOnly}
            className={`rounded-xl border bg-white p-5 text-left shadow-sm transition hover:-translate-y-0.5 hover:shadow-md ${
              reviewOnly ? 'border-amber-400 ring-1 ring-amber-300/50' : 'border-slate-200'
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">Manual review queue</span>
              <span className="rounded-lg bg-amber-50 p-2 text-amber-800"><ShieldAlert className="h-4 w-4" /></span>
            </div>
            <p className="mt-4 text-3xl font-semibold tabular-nums text-slate-950">
              {metrics?.document_metrics.requires_manual_review ?? '—'}
            </p>
            <p className="mt-1 text-xs text-slate-500">Select to filter your documents flagged for review</p>
          </button>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">Average OCR confidence</span>
              <span className="rounded-lg bg-indigo-50 p-2 text-indigo-800"><Activity className="h-4 w-4" /></span>
            </div>
            <p className="mt-4 text-3xl font-semibold tabular-nums text-slate-950">
              {metrics ? metrics.document_metrics.average_ocr_confidence.toFixed(2) : '—'}
            </p>
            <p className="mt-1 text-xs text-slate-500">Score reported by document processing</p>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">Governance reviews</span>
              <span className="rounded-lg bg-emerald-50 p-2 text-emerald-800"><ShieldCheck className="h-4 w-4" /></span>
            </div>
            <p className="mt-4 text-3xl font-semibold tabular-nums text-slate-950">
              {metrics?.governance_metrics.total_reviews ?? '—'}
            </p>
            <p className="mt-1 text-xs text-slate-500">
              {metrics?.governance_metrics.acceptances ?? 0} accepted · {metrics?.governance_metrics.rejections ?? 0} rejected
            </p>
          </div>

          <div className={`rounded-xl border bg-white p-5 shadow-sm ${
            metrics?.vector_store.status === 'connected' ? 'border-slate-200' : 'border-amber-200'
          }`}>
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">Indexed policies</span>
              <span className={`rounded-lg p-2 ${
                metrics?.vector_store.status === 'connected'
                  ? 'bg-sky-50 text-sky-800'
                  : 'bg-amber-50 text-amber-800'
              }`}><Activity className="h-4 w-4" /></span>
            </div>
            <p className="mt-4 text-3xl font-semibold tabular-nums text-slate-950">
              {metrics?.vector_store.points_count?.toLocaleString() ?? '—'}
            </p>
            <p className="mt-1 truncate text-xs text-slate-500">
              Qdrant · {
                metrics?.vector_store.status === 'connected' ? 'Connected'
                  : metrics?.vector_store.status === 'not_configured' ? 'Not configured'
                    : metrics?.vector_store.status === 'misconfigured' ? 'Check secret config'
                      : 'Unavailable'
              }
            </p>
          </div>
        </div>

        <div className="grid gap-6 lg:grid-cols-5">
          <section className="rounded-2xl border border-slate-200/90 bg-white p-5 shadow-[0_12px_32px_-24px_rgba(15,23,42,0.45)] sm:p-6 lg:col-span-3">
            <div className="flex flex-col justify-between gap-4 border-b border-slate-100 pb-4 sm:flex-row sm:items-center">
              <div>
                <h2 className="text-base font-semibold text-slate-950">Recent document activity</h2>
                <p className="mt-1 text-xs text-slate-500">Documents available to your account</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={exportDocuments}
                  disabled={filteredDocuments.length === 0}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:border-slate-400 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <Download className="h-3.5 w-3.5" /> Export CSV
                </button>
                <label className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
                  <input
                    type="search"
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                    placeholder="Search documents"
                    aria-label="Search documents"
                    className="w-full rounded-lg border border-slate-300 py-2 pl-8 pr-3 text-xs outline-none transition focus:border-sky-700 focus:ring-2 focus:ring-sky-700/15 sm:w-48"
                  />
                </label>
                <div className="flex rounded-lg border border-slate-200 bg-slate-50 p-0.5" aria-label="Filter recent documents by date">
                  {([
                    ['7d', '7 days'],
                    ['30d', '30 days'],
                    ['all', 'All time'],
                  ] as const).map(([value, label]) => (
                    <button
                      key={value}
                      type="button"
                      onClick={() => setDateRange(value)}
                      aria-pressed={dateRange === value}
                      className={`rounded-md px-2.5 py-1.5 text-[11px] font-semibold transition ${
                        dateRange === value ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500 hover:text-slate-800'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {reviewOnly && (
              <div className="mt-4 flex items-center justify-between rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                <span className="flex items-center gap-2 font-semibold"><AlertTriangle className="h-4 w-4" /> Showing documents flagged for manual review</span>
                <button type="button" onClick={() => setReviewOnly(false)} className="font-semibold underline underline-offset-2">Clear</button>
              </div>
            )}

            <div className="mt-3 divide-y divide-slate-100">
              {(showAllDocuments ? filteredDocuments : filteredDocuments.slice(0, 7)).map((document) => (
                <button
                  type="button"
                  key={document.job_id}
                  onClick={() => onSelectDocument(document.job_id)}
                  className="group flex w-full items-center gap-3 py-3 text-left transition hover:bg-slate-50"
                >
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600">
                    <FileText className="h-4 w-4" />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-semibold text-slate-800 group-hover:text-[#003B73]">{document.filename}</span>
                    <span className="mt-1 block truncate text-xs text-slate-500">
                      {document.business_unit} · {document.document_category}
                    </span>
                  </span>
                  <span className="hidden shrink-0 text-right sm:block">
                    <span className="block text-xs text-slate-600">{formatDocumentDate(document.created_at)}</span>
                    <span className={`mt-1 inline-flex items-center gap-1 text-[10px] font-semibold ${
                      document.requires_manual_review ? 'text-amber-800' : 'text-emerald-800'
                    }`}>
                      {document.requires_manual_review ? <AlertTriangle className="h-3 w-3" /> : <CheckCircle2 className="h-3 w-3" />}
                      {document.requires_manual_review ? 'Review needed' : 'Processed'}
                    </span>
                  </span>
                  <ArrowUpRight className="h-4 w-4 shrink-0 text-slate-400 transition group-hover:text-[#003B73]" />
                </button>
              ))}
              {filteredDocuments.length === 0 && (
                <div className="py-12 text-center">
                  <FileText className="mx-auto h-8 w-8 text-slate-300" />
                  <p className="mt-3 text-sm font-semibold text-slate-700">No matching documents</p>
                  <p className="mt-1 text-xs text-slate-500">Try another date range or search term.</p>
                </div>
              )}
            </div>
            {filteredDocuments.length > 7 && !showAllDocuments && (
              <button
                type="button"
                onClick={() => {
                  setDateRange('all');
                  setShowAllDocuments(true);
                }}
                className="mt-2 inline-flex items-center gap-1 text-xs font-semibold text-[#003B73] hover:underline"
              >
                View all {filteredDocuments.length} results <ArrowUpRight className="h-3.5 w-3.5" />
              </button>
            )}
            {showAllDocuments && filteredDocuments.length > 7 && (
              <p className="mt-2 text-xs text-slate-500">Showing all {filteredDocuments.length} matching documents.</p>
            )}
          </section>

          <div className="space-y-6 lg:col-span-2">
            <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-base font-semibold text-slate-950">Clause risk distribution</h2>
                  <p className="mt-1 text-xs text-slate-500">Classification across processed clauses</p>
                </div>
                <AlertTriangle className="h-5 w-5 text-slate-400" />
              </div>
              <div className="mt-6 space-y-5" aria-label="Risk classification totals and percentage shares">
                {riskLevels.map((risk) => (
                  <div key={risk.key}>
                    <div className="mb-2 flex items-center justify-between text-xs">
                      <span className={`font-semibold ${risk.text}`}>{risk.label} risk</span>
                      <span className="font-semibold tabular-nums text-slate-700">
                        {risk.value.toLocaleString('en-IN')} <span className="font-normal text-slate-500">· {Math.round((risk.value / totalRisks) * 100)}%</span>
                      </span>
                    </div>
                    <div
                      className="h-3 overflow-hidden rounded-full bg-slate-100"
                      role="progressbar"
                      aria-label={`${risk.label} risk clause share`}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={Math.round((risk.value / totalRisks) * 100)}
                    >
                      <div
                        className={`h-full rounded-full ${risk.color}`}
                        style={{ width: `${Math.round((risk.value / totalRisks) * 100)}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
              <p className="mt-5 border-t border-slate-100 pt-4 text-xs leading-relaxed text-slate-500">
                Risk totals reflect clause classifications in the available portfolio telemetry.
              </p>
            </section>

            <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-base font-semibold text-slate-950">Governance activity</h2>
                  <p className="mt-1 text-xs text-slate-500">Recorded review decisions</p>
                </div>
                <Clock3 className="h-5 w-5 text-slate-400" />
              </div>
              <div className="mt-4 grid grid-cols-3 divide-x divide-slate-100">
                {[
                  { label: 'Accepted', value: metrics?.governance_metrics.acceptances ?? 0, color: 'text-emerald-700' },
                  { label: 'Rejected', value: metrics?.governance_metrics.rejections ?? 0, color: 'text-rose-700' },
                  { label: 'Escalated', value: metrics?.governance_metrics.escalations ?? 0, color: 'text-amber-700' },
                ].map((item) => (
                  <div key={item.label} className="px-2 text-center first:pl-0 last:pr-0">
                    <p className={`text-xl font-semibold tabular-nums ${item.color}`}>{item.value}</p>
                    <p className="mt-1 text-[10px] font-medium text-slate-500">{item.label}</p>
                  </div>
                ))}
              </div>
            </section>

            <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-base font-semibold text-slate-950">LangGraph pipeline</h2>
                  <p className="mt-1 text-xs text-slate-500">
                    Node execution telemetry · last {metrics?.pipeline_observability.window_hours ?? 24} hours
                  </p>
                </div>
                <Activity className="h-5 w-5 text-slate-400" />
              </div>
              {metrics?.pipeline_observability.nodes.length ? (
                <div className="mt-4 divide-y divide-slate-100">
                  {metrics.pipeline_observability.nodes.map((node) => (
                    <div key={node.name} className="flex items-center justify-between gap-3 py-2.5">
                      <div className="min-w-0">
                        <p className="truncate text-xs font-semibold text-slate-800">
                          {node.name.replaceAll('_', ' ')}
                        </p>
                        <p className="mt-0.5 text-[10px] text-slate-500">
                          {node.runs} runs
                          {node.average_duration_ms !== null ? ` · avg ${node.average_duration_ms} ms` : ''}
                        </p>
                      </div>
                      {node.failures > 0 && (
                        <span className="shrink-0 rounded-full bg-rose-50 px-2 py-1 text-[10px] font-semibold text-rose-800">
                          {node.failures} failed
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="mt-4 rounded-lg border border-dashed border-slate-200 bg-slate-50 px-3 py-5 text-center text-xs text-slate-500">
                  Node timings will appear after the next document analysis.
                </p>
              )}
            </section>
          </div>
        </div>

        <footer className="flex flex-col justify-between gap-1 border-t border-slate-200 pt-4 text-[11px] text-slate-500 sm:flex-row sm:items-center">
          <span>Portfolio metrics are organization-wide; document activity follows your account permissions.</span>
          <span>Updated {lastUpdated ? lastUpdated.toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit' }) : '—'} · auto-refreshes every minute</span>
        </footer>
      </div>
    </div>
  );
};
