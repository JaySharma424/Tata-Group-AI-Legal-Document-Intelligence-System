import React, { useCallback, useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import {
  History,
  FileText,
  CheckCircle,
  XCircle,
  RefreshCw,
  AlertCircle,
  Search,
  Clock3,
} from 'lucide-react';
import { API_BASE_URL } from '../config/api';

interface HistoryItem {
  id: string;
  document_id: string;
  file_name: string;
  action: string;
  timestamp: string;
  reviewer_email?: string;
}

interface SidebarProps {
  onSelectDocument?: (jobId: string) => void;
}

const formatTimestamp = (rawTs: string) => {
  if (!rawTs) return 'Timestamp unavailable';
  const date = new Date(rawTs);
  if (Number.isNaN(date.getTime())) return 'Timestamp unavailable';
  return new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: true,
  }).format(date) + ' IST';
};

const getActionTone = (action: string) => {
  const value = action.toUpperCase();
  if (value.includes('ACCEPT') || value.includes('APPROV')) return 'accept';
  if (value.includes('REJECT')) return 'reject';
  if (value.includes('ESCALATE') || value.includes('MANUAL')) return 'review';
  return 'pending';
};

export const DocumentHistorySidebar: React.FC<SidebarProps> = ({ onSelectDocument }) => {
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');

  const fetchHistory = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const response = await axios.get(`${API_BASE_URL}/review/history`);
      setHistory(Array.isArray(response.data?.history) ? response.data.history : []);
    } catch (requestError) {
      console.error('Failed to load document history:', requestError);
      setError('History could not be loaded. Refresh to try again.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchHistory();
    const handleAuditUpdate = () => void fetchHistory();
    window.addEventListener('audit_updated', handleAuditUpdate);
    return () => window.removeEventListener('audit_updated', handleAuditUpdate);
  }, [fetchHistory]);

  const filteredHistory = useMemo(() => {
    const query = search.trim().toLowerCase();
    if (!query) return history;
    return history.filter((item) =>
      [item.file_name, item.document_id, item.action, item.reviewer_email]
        .some((value) => (value || '').toLowerCase().includes(query))
    );
  }, [history, search]);

  return (
    <aside
      aria-label="Document review history"
      className="w-72 bg-[#001021] border-r border-[#002B49] flex flex-col h-full text-slate-300 font-sans select-none shrink-0"
    >
      <div className="shrink-0 border-b border-[#002B49] bg-[#001426] p-4">
        <div className="flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2">
            <div className="rounded-lg border border-[#004B87] bg-[#002B49] p-1.5">
              <History className="h-4 w-4 text-[#00A3E0]" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <h2 className="text-xs font-black uppercase tracking-wider text-white">Tata Group</h2>
              <p className="text-[10px] font-bold uppercase tracking-widest text-[#00A3E0]">
                Review history
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void fetchHistory()}
            disabled={loading}
            aria-label="Refresh review history"
            title="Refresh review history"
            className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-transparent text-slate-400 transition-colors hover:border-[#d8c7a7] hover:bg-[#f8f6f1] hover:text-[#17364b] disabled:cursor-wait disabled:opacity-60"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
          </button>
        </div>
        <label className="mt-3 flex items-center gap-2 rounded-xl border border-[#dce3e7] bg-white px-3 py-2 text-slate-500 focus-within:border-[#1d6b8b] focus-within:ring-2 focus-within:ring-[#1d6b8b]/15">
          <Search className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Find a document or decision"
            aria-label="Search review history"
            className="min-w-0 w-full bg-transparent text-xs text-[#172b3a] outline-none placeholder:text-slate-400"
          />
        </label>
        <div className="mt-2 flex items-center justify-between text-[10px] text-slate-500">
          <span>{filteredHistory.length} {filteredHistory.length === 1 ? 'record' : 'records'}</span>
          <span className="inline-flex items-center gap-1">
            <Clock3 className="h-3 w-3" aria-hidden="true" /> India Standard Time
          </span>
        </div>
      </div>

      <div className="custom-scrollbar flex-1 space-y-2.5 overflow-y-auto p-3">
        {loading && history.length === 0 ? (
          <div className="space-y-2" role="status" aria-live="polite">
            {[0, 1, 2].map((item) => (
              <div key={item} className="h-24 animate-pulse rounded-xl border border-[#e0e6e9] bg-white" />
            ))}
            <span className="sr-only">Loading review history</span>
          </div>
        ) : error ? (
          <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-center">
            <AlertCircle className="mx-auto h-6 w-6 text-rose-600" aria-hidden="true" />
            <p className="mt-2 text-xs font-semibold text-rose-800">{error}</p>
            <button
              type="button"
              onClick={() => void fetchHistory()}
              className="mt-3 rounded-lg border border-rose-300 bg-white px-3 py-2 text-xs font-bold text-rose-800 hover:bg-rose-100"
            >
              Retry loading history
            </button>
          </div>
        ) : filteredHistory.length === 0 ? (
          <div className="rounded-xl border border-dashed border-[#d4dde2] bg-white/70 px-4 py-9 text-center">
            <FileText className="mx-auto h-8 w-8 text-slate-400" aria-hidden="true" />
            <p className="mt-3 text-xs font-bold text-[#263d4c]">
              {search ? 'No matching records' : 'No review history yet'}
            </p>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
              {search
                ? 'Try another filename, document ID or decision.'
                : 'Uploaded documents and recorded review decisions will appear here.'}
            </p>
          </div>
        ) : (
          filteredHistory.map((item) => {
            const tone = getActionTone(item.action);
            const actionUpper = item.action.toUpperCase();
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelectDocument?.(item.document_id)}
                title={`Open ${item.file_name}`}
                className="group block w-full rounded-xl border border-[#e0e6e9] bg-white p-3 text-left shadow-sm transition-colors hover:border-[#cdbb99] hover:bg-[#f8f6f1] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1d6b8b]"
              >
                <div className="flex min-w-0 items-start gap-2">
                  <FileText className="mt-0.5 h-4 w-4 shrink-0 text-[#8c7047]" aria-hidden="true" />
                  <div className="min-w-0 flex-1">
                    <p className="break-words text-xs font-bold leading-snug text-[#172b3a] group-hover:text-[#173e55]">
                      {item.file_name}
                    </p>
                    <p className="mt-1 truncate font-mono text-[9px] text-slate-500" title={item.document_id}>
                      ID: {item.document_id}
                    </p>
                  </div>
                </div>
                <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[#edf0f1] pt-2">
                  <span className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[9px] font-black uppercase tracking-wider ${
                    tone === 'accept'
                      ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                      : tone === 'reject'
                        ? 'border-rose-200 bg-rose-50 text-rose-800'
                        : tone === 'review'
                          ? 'border-violet-200 bg-violet-50 text-violet-800'
                          : 'border-amber-200 bg-amber-50 text-amber-800'
                  }`}>
                    {tone === 'accept' ? (
                      <CheckCircle className="h-3 w-3" aria-hidden="true" />
                    ) : tone === 'reject' ? (
                      <XCircle className="h-3 w-3" aria-hidden="true" />
                    ) : (
                      <AlertCircle className="h-3 w-3" aria-hidden="true" />
                    )}
                    {actionUpper}
                  </span>
                  <time className="text-[10px] tabular-nums text-slate-500" dateTime={item.timestamp}>
                    {formatTimestamp(item.timestamp)}
                  </time>
                </div>
              </button>
            );
          })
        )}
      </div>

      <div className="shrink-0 border-t border-[#dce3e7] bg-[#f1f3f3] px-3 py-2 text-center text-[10px] font-semibold tracking-wide text-slate-500">
        Enterprise review activity
      </div>
    </aside>
  );
};
