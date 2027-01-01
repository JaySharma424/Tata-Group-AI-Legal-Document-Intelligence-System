import React, { useState, useEffect, useRef } from 'react';
import axios from 'axios';
import {
  Upload, CheckCircle2, ShieldAlert, Download, ArrowRight, Zap,
  AlertTriangle, ArchiveX, CheckCircle, XCircle, Award, FileSearch,
  Sparkles, BookOpen, Eye, Layers, FileText, Hash, BarChart3
} from 'lucide-react';
import { PipelineVisualizer } from './PipelineVisualizer';
import { API_BASE_URL } from '../config/api';

interface DocumentWorkspaceProps {
  selectedHistoryJobId?: string | null;
  onActiveJobChange?: (jobId: string) => void;
  activeTab?: 'clauses' | 'ocr' | 'parsing' | 'ragas';
  onActiveTabChange?: (tab: 'clauses' | 'ocr' | 'parsing' | 'ragas') => void;
}

const getSessionUser = () => {
  const emailRegex = /([a-zA-Z0-9._-]+@[a-zA-Z0-9._-]+\.[a-zA-Z0-9_-]+)/;
  const keys = ['user_email', 'email', 'user', 'currentUser', 'session', 'auth'];
  for (const k of keys) {
    const val = sessionStorage.getItem(k) || localStorage.getItem(k);
    if (val) {
      const match = val.match(emailRegex);
      if (match) return match[1];
    }
  }
  return "demo1@tata.com";
};

const getSessionBusinessUnit = () => {
  try {
    const storedUser = sessionStorage.getItem('user');
    const user = storedUser ? JSON.parse(storedUser) : null;
    return user?.business_unit || user?.businessUnit || 'Enterprise Legal';
  } catch {
    return 'Enterprise Legal';
  }
};

export const DocumentWorkspace: React.FC<DocumentWorkspaceProps> = ({
  selectedHistoryJobId,
  onActiveJobChange,
  activeTab: routeTab = 'clauses',
  onActiveTabChange,
}) => {
  const [activeTab, setActiveTab] = useState<'clauses' | 'ocr' | 'parsing' | 'ragas'>(routeTab);

  const [file, setFile] = useState<File | null>(null);
  const [businessUnit] = useState(getSessionBusinessUnit);
  const [category, setCategory] = useState('Vendor Agreement');
  
  const [documentType, setDocumentType] = useState('Master Services Agreement');
  const [counterparty, setCounterparty] = useState('');
  const [jurisdiction, setJurisdiction] = useState('Global');
  
  const [confidentiality, setConfidentiality] = useState('Confidential');
  const [priority, setPriority] = useState('High');
  const [loading, setLoading] = useState(false);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [analysisResult, setAnalysisResult] = useState<any>(null);
  const [clauses, setClauses] = useState<any[]>([]);

  // WebSocket Live Pipeline States
  const [pipelineStage, setPipelineStage] = useState<number>(1);
  const [pipelineMessage, setPipelineMessage] = useState<string>('');
  const activeWsRef = useRef<WebSocket | null>(null);
  const pollIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const [pipelineTransport, setPipelineTransport] = useState<'websocket' | 'polling'>('polling');

  const [reviewStatus, setReviewStatus] = useState<string | null>(null);
  const [reviewComments, setReviewComments] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  // LLM Configuration Check & Quick-Key Setup Modal States
  const [isConfigured, setIsConfigured] = useState<boolean | null>(null);
  
  const currentUser = getSessionUser();

  useEffect(() => {
    checkLLMConfig();
    return () => {
      if (pollIntervalRef.current) {
        clearInterval(pollIntervalRef.current);
        pollIntervalRef.current = null;
      }
      if (activeWsRef.current) {
        activeWsRef.current.close();
        activeWsRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    if (selectedHistoryJobId) {
      loadDocumentFromHistory(selectedHistoryJobId);
    }
  }, [selectedHistoryJobId]);

  useEffect(() => {
    setActiveTab(routeTab);
  }, [routeTab]);

  const selectWorkspaceTab = (tab: 'clauses' | 'ocr' | 'parsing' | 'ragas') => {
    setActiveTab(tab);
    onActiveTabChange?.(tab);
  };

  const checkLLMConfig = async () => {
    try {
      const token = sessionStorage.getItem('access_token');
      const res = await axios.get(`${API_BASE_URL}/documents/llm-config`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      setIsConfigured(res.data?.is_configured ?? false);
    } catch (err) {
      console.error('Failed to check LLM config:', err);
      setIsConfigured(false);
    }
  };

  const loadDocumentFromHistory = async (jobId: string): Promise<boolean> => {
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.get(`${API_BASE_URL}/documents/${jobId}`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      
      const safeClauses = Array.isArray(response.data?.clauses) 
        ? response.data.clauses.filter((c: any) => c !== null && typeof c === 'object') 
        : [];

      const loadedJobId = response.data?.document?.job_id || jobId;
      setActiveJobId(loadedJobId);
      onActiveJobChange?.(loadedJobId);

      setAnalysisResult({ 
        metrics: response.data?.document || {},
        page_breakdown: Array.isArray(response.data?.document?.page_breakdown)
          ? response.data.document.page_breakdown
          : [],
        llm_model_used: response.data?.document?.llm_model_used,
        api_key_masked: response.data?.document?.api_key_masked,
        ragas_scores: {
            faithfulness: response.data?.document?.ragas_faithfulness,
            answer_relevancy: response.data?.document?.ragas_answer_relevancy,
            context_precision: response.data?.document?.ragas_context_precision,
            context_recall: response.data?.document?.ragas_context_recall,
        }
      });
      
      setClauses(safeClauses);
      setReviewStatus(null);
      setReviewComments('');
      return true;
    } catch (error) {
      console.error('Failed to load document details:', error);
      setAnalysisResult(null);
      setClauses([]);
      return false;
    }
  };

  // Convert HTTP API URL to WebSocket protocol safely
  const getWebSocketUrl = (jobId: string, ticket: string) => {
    const httpUrl = API_BASE_URL.startsWith('http')
      ? API_BASE_URL
      : `${window.location.protocol}//${window.location.host}${API_BASE_URL}`;
    const wsProtocol = httpUrl.startsWith('https') ? 'wss:' : 'ws:';
    const cleanUrl = httpUrl.replace(/^https?:\/\//, '').replace(/\/+$/, '');
    return `${wsProtocol}//${cleanUrl}/documents/ws/${jobId}?ticket=${encodeURIComponent(ticket)}`;
  };

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) {
      alert('Please select a legal contract file first.');
      return;
    }
    if (file.size > 15 * 1024 * 1024) {
      alert('File size exceeds the 15 MB upload limit.');
      return;
    }

    const formData = new FormData();
    formData.append('file', file);
    formData.append('business_unit', businessUnit);
    formData.append('document_category', category);
    formData.append('document_type', documentType);
    formData.append('counterparty', counterparty || 'Unknown');
    formData.append('jurisdiction', jurisdiction || 'Global');
    formData.append('confidentiality_level', confidentiality);
    formData.append('review_priority', priority);
    formData.append('user_email', currentUser);
    formData.append('user_role', 'Compliance Officer');

    if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current);
      pollIntervalRef.current = null;
    }
    if (activeWsRef.current) {
      activeWsRef.current.close();
      activeWsRef.current = null;
    }
    setActiveJobId(null);
    setAnalysisResult(null);
    setClauses([]);
    setLoading(true);
    setReviewStatus(null);
    setReviewComments('');
    setPipelineStage(1);
    setPipelineTransport('polling');
    setPipelineMessage('Uploading legal contract to secure pipeline...');
    
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.post(`${API_BASE_URL}/documents/upload`, formData, {
        headers: { 
          ...(token ? { Authorization: `Bearer ${token}` } : {})
        }
      });

      const jobId = response.data?.job_id;
      if (!jobId) {
        throw new Error('No job identifier returned by the backend.');
      }

      setActiveJobId(jobId);
      onActiveJobChange?.(jobId);
      setAnalysisResult(null);
      setClauses([]);

      // A single terminal handler prevents WebSocket and polling from loading
      // the same job twice and owns cleanup of both transports.
      let terminalHandled = false;
      let wsCompleted = false;
      let pollInterval: ReturnType<typeof setInterval> | null = null;
      let pollInFlight = false;
      const startTime = Date.now();

      const cleanupProcessing = () => {
        if (pollInterval) {
          clearInterval(pollInterval);
          pollInterval = null;
        }
        if (pollIntervalRef.current) {
          clearInterval(pollIntervalRef.current);
          pollIntervalRef.current = null;
        }
        if (activeWsRef.current) {
          activeWsRef.current.close();
          activeWsRef.current = null;
        }
      };

      const finishCompleted = async () => {
        if (terminalHandled) return;
        terminalHandled = true;
        wsCompleted = true;
        cleanupProcessing();
        const loaded = await loadDocumentFromHistory(jobId);
        setLoading(false);
        if (!loaded) {
          setPipelineMessage('Processing completed, but results could not be loaded. Reopen this document from Audit & History.');
          alert('The server completed processing, but the results could not be loaded. Reopen the document from Audit & History.');
          return;
        }
        window.dispatchEvent(new Event('audit_updated'));
        setPipelineStage(5);
        setPipelineMessage('Document analysis completed.');
        selectWorkspaceTab('clauses');
      };

      const finishFailed = (message: string) => {
        if (terminalHandled) return;
        terminalHandled = true;
        wsCompleted = true;
        cleanupProcessing();
        setLoading(false);
        setPipelineMessage(message);
        alert(message || 'Document processing failed.');
      };

      const finishTimedOut = () => {
        if (terminalHandled || Date.now() - startTime <= 900000) return;
        terminalHandled = true;
        cleanupProcessing();
        setLoading(false);
        setPipelineMessage('Processing exceeded the 15-minute client wait limit. Check job status in Audit & History.');
        alert('Analysis exceeded the 15-minute wait limit. The job may still be running on the server; check Audit & History before retrying.');
      };

      // Stream ticket is scoped to this job. Polling remains a safety fallback
      // for networks that block WebSockets; both routes share terminal handling.
      let streamTicket = '';
      try {
        const ticketResponse = await axios.post(
          `${API_BASE_URL}/documents/${jobId}/stream-ticket`,
          {},
          { headers: { Authorization: `Bearer ${token}` }, timeout: 10000 },
        );
        streamTicket = ticketResponse.data?.ticket || '';
      } catch (ticketError) {
        console.warn('Secure processing stream unavailable; using polling.', ticketError);
      }

      if (streamTicket) {
        const ws = new WebSocket(getWebSocketUrl(jobId, streamTicket));
        activeWsRef.current = ws;
        ws.onopen = () => setPipelineTransport('websocket');
        ws.onmessage = (event) => {
          try {
            const data = JSON.parse(event.data);
            if (data.stage) setPipelineStage(data.stage);
            if (data.message) setPipelineMessage(data.message);
            if (data.step === 'COMPLETED') void finishCompleted();
            if (data.step === 'FAILED') finishFailed(data.message || 'Document processing failed.');
          } catch (err) {
            console.error('WebSocket message parsing error:', err);
          }
        };
        ws.onerror = () => {
          setPipelineTransport('polling');
          console.warn('WebSocket connection failed; polling is active.');
        };
        ws.onclose = () => {
          if (!terminalHandled) setPipelineTransport('polling');
        };
      } else {
        setPipelineTransport('polling');
      }

      pollInterval = setInterval(async () => {
        if (terminalHandled || wsCompleted) {
          if (pollInterval) clearInterval(pollInterval);
          return;
        }
        if (pollInFlight) return;
        // Enforce timeout even when every network status request errors.
        if (Date.now() - startTime > 900000) {
          finishTimedOut();
          return;
        }

        pollInFlight = true;
        try {
          const statusRes = await axios.get(`${API_BASE_URL}/documents/status/${jobId}`, {
            headers: { Authorization: `Bearer ${token}` },
            timeout: 10000,
          });
          if (statusRes.data?.stage) setPipelineStage(statusRes.data.stage);
          if (statusRes.data?.message) setPipelineMessage(statusRes.data.message);
          if (statusRes.data?.progress !== undefined && statusRes.data?.message) {
            setPipelineMessage(statusRes.data.message);
          }
          if (statusRes.data?.status === 'completed') {
            await finishCompleted();
          } else if (statusRes.data?.status === 'failed') {
            finishFailed(statusRes.data.message || 'Document processing failed.');
          }
        } catch (pollErr) {
          console.error('Polling status error:', pollErr);
          finishTimedOut();
        } finally {
          pollInFlight = false;
        }
      }, 2500);
      pollIntervalRef.current = pollInterval;
    } catch (error) {
      console.error('Upload error:', error);
      if (axios.isAxiosError(error)) {
        const detail = error.response?.data?.detail;
        const message = typeof detail === 'string'
          ? detail
          : error.response?.status === 413
            ? 'File size exceeds the 15 MB upload limit.'
            : error.response?.status === 401
              ? 'Your session has expired. Sign in again to upload a document.'
              : 'The document could not be uploaded. Check your connection and try again.';
        alert(message);
      } else {
        alert(error instanceof Error ? error.message : 'The document could not be uploaded.');
      }
      setLoading(false);
    }
  };

  const handleDownloadPdf = async () => {
    const targetId = activeJobId || selectedHistoryJobId;
    if (!targetId) {
      alert("Please select or analyze a document first.");
      return;
    }

    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.get(`${API_BASE_URL}/documents/${targetId}/export-pdf`, {
        responseType: 'blob',
        headers: { Authorization: `Bearer ${token}` },
      });

      const blob = new Blob([response.data], { type: 'application/pdf' });
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', `Tata_Audit_Report_${targetId}.pdf`);
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
    } catch (error) {
      console.error("PDF download failed:", error);
      alert("Failed to download audit package.");
    }
  };

  const handleDownloadRemediationDocx = async () => {
    const targetId = activeJobId || selectedHistoryJobId;
    if (!targetId) {
      alert("Please select or analyze a document first.");
      return;
    }
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.get(`${API_BASE_URL}/documents/${targetId}/export-remediation-docx`, {
        responseType: 'blob',
        headers: { Authorization: `Bearer ${token}` },
      });
      const blob = new Blob([response.data], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' });
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', `Schedule_of_Deviations_${targetId}.docx`);
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
    } catch (error) {
      console.error("DOCX download failed:", error);
      alert("Failed to download Schedule of Deviations report.");
    }
  };

  const handleReviewAction = async (action: 'ACCEPT' | 'REJECT') => {
    if (!activeJobId) {
      alert("No active document to review.");
      return;
    }

    setIsSubmitting(true);
    try {
      const token = sessionStorage.getItem('access_token');
      await axios.post(`${API_BASE_URL}/review/actions`, {
        document_id: activeJobId,
        user_email: currentUser,
        action: action,
        file_name: file?.name || "Analyzed Document",
        comments: reviewComments
      }, {
        headers: { Authorization: `Bearer ${token}` }
      });

      setReviewStatus(action);
      window.dispatchEvent(new Event('audit_updated'));
      alert(`Success: Document ${action.toLowerCase()}ed and securely logged to Tata Audit Archive.`);
    } catch (error) {
      console.error("Audit logging failed:", error);
      alert("Failed to record review action.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const totalPageCount = analysisResult?.metrics?.pages || (clauses.length > 0 ? Math.max(...clauses.map(c => parseInt(c?.page_reference || '1') || 1)) : 1);
  const pageBreakdown: Array<{
    page: number;
    ocr_confidence: number;
    extracted_text?: string;
    sections?: any[];
    isHighQuality: boolean;
    clauseCount: number;
    sampleHeading: string;
    sampleText: string;
  }> = Array.isArray(analysisResult?.page_breakdown)
    ? analysisResult.page_breakdown.map((page: any) => ({
      ...page,
      isHighQuality: Number(page.ocr_confidence) >= 90,
      clauseCount: Array.isArray(page.sections) ? page.sections.length : 0,
      sampleHeading: page.sections?.[0]?.clause_type || 'Parsed page text',
      sampleText: page.extracted_text || '',
    }))
    : [];
  const baseOcrScore = pageBreakdown.length > 0
    ? pageBreakdown.reduce((total, page) => total + (Number(page.ocr_confidence) || 0), 0) / pageBreakdown.length
    : Number(analysisResult?.metrics?.ocr_confidence) || 0;

  return (
    <div className="p-8 space-y-8 min-h-screen text-slate-200 font-sans max-w-7xl mx-auto bg-[#000D1A] relative">
      
      {/* BUSINESS-UNIT PROVIDER CONFIGURATION NOTICE */}
      {isConfigured === false && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md p-4">
          <div className="bg-[#00182C] border border-[#002B49] rounded-2xl p-6 w-full max-w-md shadow-2xl space-y-4">
            <div className="flex items-center gap-3">
              <div className="p-2 bg-amber-500/10 border border-amber-500/30 rounded-xl text-amber-400">
                <ShieldAlert className="w-6 h-6" />
              </div>
              <div>
                <h2 className="text-base font-bold text-white">Provider Setup Required</h2>
                <p className="text-xs text-slate-400">
                  No extraction provider is active for {businessUnit}. Ask an administrator to configure a provider for this business unit.
                </p>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Tata Corporate Workspace Header */}
      <div className="border-b border-[#002B49] pb-6 flex items-center justify-between">
        <div>
          <div className="flex items-center gap-2 mb-1.5">
            <Award className="w-5 h-5 text-[#00A3E0]" />
            <span className="text-xs font-black uppercase tracking-widest text-[#00A3E0]">
              TATA GROUP ENTERPRISE
            </span>
            <span className="text-slate-600">•</span>
            <span className="text-xs font-bold uppercase tracking-wider text-slate-400">
              GOVERNANCE PORTAL
            </span>
          </div>
          <h1 className="text-3xl font-black tracking-tight text-white">
            Tata AI Legal Intelligence System
          </h1>
          <p className="text-xs text-slate-400 mt-1 flex items-center gap-2">
            <Zap className="w-3.5 h-3.5 text-[#00A3E0]" /> Automated Clause Ingestion, Vector RAG Policy Grounding & Risk Governance
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
        
        {/* Upload Form Panel & Pipeline Visualizer */}
        <div className="flex flex-col gap-6">
          <div className="bg-[#00182C] border border-[#002B49] rounded-2xl p-6 shadow-2xl relative overflow-hidden flex flex-col justify-between">
            <div className="absolute top-0 right-0 w-32 h-32 bg-[#003B73]/10 rounded-full blur-2xl pointer-events-none"></div>
            
            <div>
              <h2 className="text-xs font-black uppercase tracking-widest text-[#00A3E0] mb-5 flex items-center gap-2">
                <Upload className="w-4 h-4 text-[#00A3E0]" /> Upload Legal Contract
              </h2>
              
              <form onSubmit={handleUpload} className="space-y-4 text-sm relative z-10">
                <div className="space-y-1.5">
                  <label className="block text-slate-300 text-xs font-bold uppercase tracking-wider">
                    Select Document File
                  </label>
                  <input 
                    type="file" 
                    accept=".pdf,.docx,.txt,.csv,.png,.jpg,.jpeg"
                    onChange={(e) => setFile(e.target.files?.[0] || null)} 
                    className="w-full text-slate-300 bg-[#001021] p-2.5 rounded-xl border border-[#002B49] focus:border-[#00A3E0] transition-all file:mr-4 file:py-2 file:px-4 file:rounded-lg file:border-0 file:text-xs file:font-bold file:bg-[#002B49] file:text-[#00A3E0] hover:file:bg-[#003B73] cursor-pointer" 
                  />
                </div>
                
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <label className="block text-slate-400 text-xs font-bold uppercase tracking-wider">Business Unit</label>
                    <div className="w-full bg-[#001021] p-2.5 rounded-xl border border-[#002B49] text-slate-200 text-xs font-medium" aria-label="Your business unit">
                      {businessUnit}
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label className="block text-slate-400 text-xs font-bold uppercase tracking-wider">Category</label>
                    <input type="text" value={category} onChange={(e) => setCategory(e.target.value)} className="w-full bg-[#001021] p-2.5 rounded-xl border border-[#002B49] text-slate-200 focus:border-[#00A3E0] outline-none text-xs" />
                  </div>
                </div>

                <div className="grid grid-cols-3 gap-2">
                  <div className="space-y-1.5">
                    <label className="block text-slate-400 text-[10px] font-bold uppercase tracking-wider">Doc Type</label>
                    <input type="text" value={documentType} onChange={(e) => setDocumentType(e.target.value)} placeholder="e.g. MSA" className="w-full bg-[#001021] p-2 rounded-xl border border-[#002B49] text-slate-200 text-xs outline-none" />
                  </div>

                  <div className="space-y-1.5">
                    <label className="block text-slate-400 text-[10px] font-bold uppercase tracking-wider">Counterparty</label>
                    <input type="text" value={counterparty} onChange={(e) => setCounterparty(e.target.value)} placeholder="e.g. Acme Inc" className="w-full bg-[#001021] p-2 rounded-xl border border-[#002B49] text-slate-200 text-xs outline-none" />
                  </div>

                  <div className="space-y-1.5">
                    <label className="block text-slate-400 text-[10px] font-bold uppercase tracking-wider">Jurisdiction</label>
                    <input type="text" value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value)} placeholder="e.g. Global" className="w-full bg-[#001021] p-2 rounded-xl border border-[#002B49] text-slate-200 text-xs outline-none" />
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <label className="block text-slate-400 text-xs font-bold uppercase tracking-wider">Confidentiality</label>
                    <select value={confidentiality} onChange={(e) => setConfidentiality(e.target.value)} className="w-full bg-[#001021] p-2.5 rounded-xl border border-[#002B49] text-slate-200 text-xs outline-none">
                      <option value="Confidential">Confidential</option>
                      <option value="Restricted">Restricted</option>
                      <option value="Standard">Standard</option>
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <label className="block text-slate-400 text-xs font-bold uppercase tracking-wider">Review Priority</label>
                    <select value={priority} onChange={(e) => setPriority(e.target.value)} className="w-full bg-[#001021] p-2.5 rounded-xl border border-[#002B49] text-slate-200 text-xs outline-none">
                      <option value="High">High</option>
                      <option value="Medium">Medium</option>
                      <option value="Normal">Normal</option>
                    </select>
                  </div>
                </div>

                <button 
                  type="submit" 
                  disabled={loading} 
                  className="w-full mt-4 bg-[#00A3E0] hover:bg-[#0082B3] text-[#001021] font-black py-3.5 rounded-xl transition-all duration-300 flex items-center justify-center gap-2 shadow-lg shadow-[#00A3E0]/20 disabled:opacity-50 cursor-pointer uppercase tracking-wider text-xs"
                >
                  {loading ? (
                    <><CheckCircle2 className="w-4 h-4 animate-spin text-[#001021]" /> Executing V2 Streaming Pipeline...</>
                  ) : (
                    <>Analyze Document <ArrowRight className="w-4 h-4 text-[#001021]" /></>
                  )}
                </button>
              </form>
            </div>
          </div>
          
          <PipelineVisualizer
            isAnalyzing={loading}
            activeStage={pipelineStage}
            statusMessage={pipelineMessage}
            providerLabel={String(analysisResult?.llm_model_used || 'Configured provider')}
            transport={pipelineTransport}
          />
        </div>

        {/* Processing Metric KPI Cards & Export Buttons */}
        <div className="lg:col-span-2 flex flex-col justify-between gap-6">
          <div className="grid grid-cols-3 gap-5">
            
            <div className="bg-[#00182C] border border-[#002B49] border-t-4 border-t-emerald-500 rounded-2xl p-5 shadow-lg space-y-1">
              <div className="text-slate-400 text-[10px] font-black uppercase tracking-widest">
                OCR Extraction Quality
              </div>
              <div className="text-3xl font-black text-emerald-400">
                {analysisResult?.metrics?.ocr_confidence ? `${Math.round(analysisResult.metrics.ocr_confidence)}%` : '—'}
              </div>
              <p className="text-[10px] text-slate-500 font-mono">Multimodal confidence</p>
            </div>
            
            <div className="bg-[#00182C] border border-[#002B49] border-t-4 border-t-[#00A3E0] rounded-2xl p-5 shadow-lg space-y-1">
              <div className="text-slate-400 text-[10px] font-black uppercase tracking-widest">
                Pages Processed
              </div>
              <div className="text-3xl font-black text-white">
                {analysisResult?.metrics?.pages || '—'}
              </div>
              <p className="text-[10px] text-slate-500 font-mono">Parsed pages</p>
            </div>
            
            <div className="bg-[#00182C] border border-[#002B49] border-t-4 border-t-cyan-400 rounded-2xl p-5 shadow-lg space-y-1">
              <div className="text-slate-400 text-[10px] font-black uppercase tracking-widest">
                Entities Detected
              </div>
              <div className="text-3xl font-black text-[#00A3E0]">
                {analysisResult?.metrics?.entities_detected || '—'}
              </div>
              <p className="text-[10px] text-slate-500 font-mono">Extracted NLP entities</p>
            </div>

          </div>

          {/* Executive Report & Remediation Export Banners */}
          <div className="bg-[#00182C] border border-[#002B49] rounded-2xl p-6 shadow-xl flex flex-col md:flex-row justify-between items-center gap-4">
            <div>
              <h3 className="text-sm font-bold text-white flex items-center gap-2">
                <CheckCircle2 className="w-5 h-5 text-emerald-400" /> Compliance Reports & Remediation
              </h3>
              <p className="text-xs text-slate-400 mt-1">
                Export certified PDF audit packages or download the automated Word (.docx) Schedule of Deviations.
              </p>
            </div>
            <div className="flex items-center gap-3">
              <button 
                onClick={handleDownloadPdf} 
                disabled={!activeJobId && !selectedHistoryJobId}
                className="bg-[#002B49] hover:bg-[#003B73] border border-[#004B87] text-white px-4 py-2.5 rounded-xl text-xs font-bold uppercase tracking-wider flex items-center gap-2 transition-all shadow-md disabled:opacity-50 cursor-pointer"
              >
                <Download className="w-4 h-4 text-[#00A3E0]" /> Audit PDF
              </button>
              
              <button 
                onClick={handleDownloadRemediationDocx} 
                disabled={!activeJobId && !selectedHistoryJobId}
                className="bg-[#002B49] hover:bg-[#003B73] border border-[#004B87] text-white px-4 py-2.5 rounded-xl text-xs font-bold uppercase tracking-wider flex items-center gap-2 transition-all shadow-md disabled:opacity-50 cursor-pointer"
              >
                <FileText className="w-4 h-4 text-[#00A3E0]" /> Schedule of Deviations (.docx)
              </button>
            </div>
          </div>
        </div>

      </div>

      {/* FOUR-SURFACE NAVIGATION TAB SWITCHER */}
      <div className="bg-[#00182C] border border-[#002B49] rounded-3xl p-8 shadow-2xl space-y-6">
        
        <div className="flex flex-wrap items-center justify-between pb-4 border-b border-[#002B49] gap-4">
          <div className="flex bg-[#001021] border border-[#002B49] rounded-xl p-1 gap-1">
            <button
              onClick={() => selectWorkspaceTab('clauses')}
              className={`px-4 py-2 rounded-lg text-xs font-bold uppercase tracking-wider transition-all cursor-pointer flex items-center gap-2 ${
                activeTab === 'clauses'
                  ? 'bg-[#002B49] text-[#00A3E0] border border-[#004B87] shadow-md'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              <ShieldAlert className="w-4 h-4" /> Clauses & RAG Risk Matrix
            </button>

            <button
              onClick={() => selectWorkspaceTab('ragas')}
              className={`px-4 py-2 rounded-lg text-xs font-bold uppercase tracking-wider transition-all cursor-pointer flex items-center gap-2 ${
                activeTab === 'ragas'
                  ? 'bg-[#002B49] text-[#00A3E0] border border-[#004B87] shadow-md'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              <BarChart3 className="w-4 h-4" /> AI RAGAS Scorecard
            </button>

            <button
              onClick={() => selectWorkspaceTab('ocr')}
              className={`px-4 py-2 rounded-lg text-xs font-bold uppercase tracking-wider transition-all cursor-pointer flex items-center gap-2 ${
                activeTab === 'ocr'
                  ? 'bg-[#002B49] text-[#00A3E0] border border-[#004B87] shadow-md'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              <Eye className="w-4 h-4" /> Page-by-Page OCR Quality
            </button>

            <button
              onClick={() => selectWorkspaceTab('parsing')}
              className={`px-4 py-2 rounded-lg text-xs font-bold uppercase tracking-wider transition-all cursor-pointer flex items-center gap-2 ${
                activeTab === 'parsing'
                  ? 'bg-[#002B49] text-[#00A3E0] border border-[#004B87] shadow-md'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              <Layers className="w-4 h-4" /> Page-by-Page Parsed Sections
            </button>
          </div>

          {clauses.length > 0 && (
            <span className="text-xs font-mono px-3 py-1 bg-[#001021] border border-[#002B49] rounded-lg text-[#00A3E0]">
              {clauses.length} Clauses Indexed
            </span>
          )}
        </div>

        {/* TAB 1: RAGAS SCORECARD */}
        {activeTab === 'ragas' && (
          <div className="space-y-6">
            <div className="bg-[#001021] p-5 rounded-xl border border-[#002B49] flex justify-between items-center text-xs shadow-md">
              <div>
                <span className="text-white font-black uppercase tracking-wider flex items-center gap-2 text-base">
                  <BarChart3 className="w-5 h-5 text-[#00A3E0]"/> Document AI Evaluation Report
                </span>
                <p className="text-[11px] text-slate-400 mt-1 font-mono">
                  Engine: <strong className="text-[#00A3E0]">{analysisResult?.llm_model_used || 'gemini-3.5-flash'}</strong>
                  {' • '} Active Key: <strong className="text-emerald-400">{analysisResult?.api_key_masked || '...N/A'}</strong>
                </p>
              </div>
              <span className="text-emerald-400 font-mono font-bold bg-emerald-500/10 px-3 py-1.5 rounded-lg border border-emerald-500/30">
                Live Evaluation Complete
              </span>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
              {[
                { label: 'Faithfulness', score: analysisResult?.ragas_scores?.faithfulness, color: 'text-emerald-400', bg: 'bg-emerald-500/10' },
                { label: 'Answer Relevancy', score: analysisResult?.ragas_scores?.answer_relevancy, color: 'text-blue-400', bg: 'bg-blue-500/10' },
                { label: 'Context Precision', score: analysisResult?.ragas_scores?.context_precision, color: 'text-purple-400', bg: 'bg-purple-500/10' },
                { label: 'Context Recall', score: analysisResult?.ragas_scores?.context_recall, color: 'text-amber-400', bg: 'bg-amber-500/10' },
              ].map((metric, idx) => (
                <div key={idx} className="bg-[#001021] border border-[#002B49] rounded-xl p-5 shadow-lg flex flex-col items-center text-center space-y-2">
                  <span className="text-[10px] font-black uppercase tracking-widest text-slate-400">{metric.label}</span>
                  <div className={`text-2xl font-black ${metric.color}`}>
                    {metric.score !== undefined && metric.score !== null ? (metric.score * 100).toFixed(1) + '%' : 'N/A'}
                  </div>
                  <div className={`text-[10px] font-mono px-2 py-0.5 rounded ${metric.bg} ${metric.color}`}>
                    Confidence Metric
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* TAB 2: EXTRACTED CLAUSES & AUTOMATED REDLINES */}
        {activeTab === 'clauses' && (
          <div className="space-y-5">
            {clauses.length > 0 ? (
              clauses.map((clause, idx) => {
                if (!clause) return null;
                
                const riskLevel = clause?.risk_level || 'LOW';
                const isHigh = riskLevel === 'HIGH';
                const isMed = riskLevel === 'MEDIUM';
                
                const borderLeft = isHigh ? 'border-l-rose-500' : isMed ? 'border-l-amber-500' : 'border-l-emerald-500';
                const badgeBg = isHigh ? 'bg-rose-500/10 text-rose-400 border-rose-500/30' : isMed ? 'bg-amber-500/10 text-amber-400 border-amber-500/30' : 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30';
                const icon = isHigh ? <AlertTriangle className="w-3.5 h-3.5" /> : isMed ? <ShieldAlert className="w-3.5 h-3.5" /> : <CheckCircle2 className="w-3.5 h-3.5" />;

                const ragReference = clause?.rag_reference_used || clause?.policy_citation || 'MISSING-POLICY';

                return (
                  <div key={idx} className={`bg-[#001021] border border-[#002B49] ${borderLeft} border-l-4 rounded-xl p-5 shadow-md space-y-4`}>
                    
                    <div className="flex justify-between items-center">
                      <span className="text-xs font-extrabold tracking-wider text-white uppercase flex items-center gap-2">
                        <span className="px-2 py-0.5 bg-[#002B49] rounded border border-[#004B87] text-[#00A3E0] font-mono text-[11px]">#{idx + 1}</span> {clause?.clause_type || 'General Provision'}
                      </span>
                      <span className={`px-3 py-1 rounded-md text-[10px] font-black tracking-widest border uppercase flex items-center gap-1.5 ${badgeBg}`}>
                        {icon} Risk: {riskLevel} ({Math.round((clause?.confidence_score || 0.95) * 100)}% Hybrid Match)
                      </span>
                    </div>
                    
                    <div className="text-[12px] text-slate-300 font-mono bg-[#000814] p-4 rounded-xl border border-[#002B49] leading-relaxed">
                      <span className="text-slate-500 select-none mr-2">// Extracted Contract Wording:</span><br/>
                      "{clause?.extracted_text || 'No text extracted.'}"
                    </div>
                    
                    <div className="text-[12px] text-slate-300 bg-[#00182C] p-4 rounded-xl border border-[#002B49] space-y-3">
                      <strong className="text-[#00A3E0] text-[11px] uppercase tracking-widest flex items-center gap-2 font-black">
                        <Sparkles className="w-3.5 h-3.5" /> Tata AI Policy Grounding & Rationale
                      </strong>
                      <div className="whitespace-pre-wrap leading-relaxed text-slate-200">
                        {clause?.risk_rationale || 'Awaiting policy grounding evaluation...'}
                      </div>

                      <div className="flex items-center gap-2 pt-3 border-t border-[#002B49] text-xs">
                        <BookOpen className="w-4 h-4 text-[#00A3E0] shrink-0" />
                        <span className="font-mono text-slate-400">
                          <strong className="text-[#00A3E0]">Cited RAG Knowledge Base Reference:</strong>{' '}
                          <span className="px-2 py-0.5 rounded bg-[#001021] border border-[#004B87] text-slate-200 font-bold">
                            {ragReference}
                          </span>
                        </span>
                      </div>
                    </div>

                    {clause?.edited_text && clause.edited_text !== clause.extracted_text && (
                      <div className="bg-emerald-950/30 border border-emerald-500/30 p-4 rounded-xl space-y-2 mt-3">
                        <span className="text-[11px] font-black text-emerald-300 uppercase tracking-wider">
                          Accepted Reviewer Wording
                        </span>
                        <div className="whitespace-pre-wrap break-words text-[12px] text-emerald-100 font-mono leading-relaxed">
                          {clause.edited_text}
                        </div>
                      </div>
                    )}

                    {/* AI Proposed Redline */}
                    {clause?.proposed_redline && (
                      <div className="bg-[#002B49]/40 border border-[#00A3E0]/30 p-4 rounded-xl space-y-2 mt-3">
                        <div className="flex justify-between items-center">
                          <span className="text-[11px] font-black text-[#00A3E0] uppercase tracking-wider flex items-center gap-1.5">
                            <Sparkles className="w-3.5 h-3.5" /> AI Proposed Redline (Remediation)
                          </span>
                          <button 
                            onClick={async () => {
                              try {
                                const token = sessionStorage.getItem('access_token');
                                await axios.post(`${API_BASE_URL}/review/actions`, {
                                  document_id: activeJobId,
                                  user_email: currentUser,
                                  action: "EDIT",
                                  file_name: file?.name || "Contract",
                                  edited_clauses: [{ id: clause.id, edited_text: clause.proposed_redline }]
                                }, { headers: { Authorization: `Bearer ${token}` } });
                                alert("Success: AI Redline accepted and applied to clause!");
                                loadDocumentFromHistory(activeJobId!);
                              } catch(err) {
                                alert("Failed to apply redline.");
                              }
                            }}
                            className="px-3 py-1 bg-[#00A3E0] hover:bg-[#0082B3] text-[#001021] rounded-lg text-[10px] font-black uppercase tracking-wider transition-all cursor-pointer"
                          >
                            Accept AI Redline
                          </button>
                        </div>
                        <div className="text-[12px] text-emerald-300 font-mono bg-[#000814] p-3 rounded-lg border border-emerald-500/20 leading-relaxed">
                          "{clause.proposed_redline}"
                        </div>
                      </div>
                    )}
                    
                  </div>
                );
              })
            ) : (
              <div className="flex flex-col items-center justify-center py-16 text-center bg-[#001021] rounded-2xl border border-dashed border-[#002B49]">
                <FileSearch className="w-10 h-10 text-[#00A3E0] mb-3 opacity-60" />
                <h3 className="text-slate-300 font-bold mb-1">No clauses analyzed yet</h3>
                <p className="text-slate-500 text-xs max-w-sm">Upload a legal contract file above to run automated parsing and RAG policy vector matching.</p>
              </div>
            )}
          </div>
        )}

        {/* TAB 3: OCR QUALITY */}
        {activeTab === 'ocr' && (
          <div className="space-y-4">
            <div className="bg-[#001021] p-4 rounded-xl border border-[#002B49] flex justify-between items-center text-xs">
              <span className="text-slate-400 font-bold uppercase tracking-wider flex items-center gap-2">
                <Eye className="w-4 h-4 text-[#00A3E0]" /> Multimodal Vision OCR Confidence Breakdown
              </span>
              <span className="text-emerald-400 font-mono font-bold">
                Overall Average: {baseOcrScore}%
              </span>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {pageBreakdown.map((p) => (
                <div key={p.page} className="bg-[#001021] border border-[#002B49] rounded-xl p-5 shadow-md space-y-3">
                  <div className="flex justify-between items-center">
                    <span className="text-xs font-bold text-white flex items-center gap-2">
                      <Hash className="w-3.5 h-3.5 text-[#00A3E0]" /> Page {p.page} Quality Status
                    </span>
                    <span className={`px-2.5 py-1 rounded text-[10px] font-mono font-bold uppercase border ${
                      p.isHighQuality ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30' : 'bg-amber-500/10 text-amber-400 border-amber-500/30'
                    }`}>
                      {p.isHighQuality ? 'HIGH CONFIDENCE' : 'REVIEW RECOMMENDED'} ({Number(p.ocr_confidence).toFixed(1)}%)
                    </span>
                  </div>

                  <div className="w-full bg-[#00182C] h-2.5 rounded-full overflow-hidden border border-[#002B49]">
                    <div 
                      className={`h-full transition-all ${p.isHighQuality ? 'bg-emerald-400' : 'bg-amber-400'}`} 
                      style={{ width: `${p.ocr_confidence}%` }}
                    ></div>
                  </div>

                  <div className="flex justify-between text-[11px] text-slate-400 font-mono">
                    <span>{p.extracted_text ? 'Text extracted' : 'No page text stored'}</span>
                    <span>{p.clauseCount} parsed sections</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* TAB 4: PARSED SECTIONS */}
        {activeTab === 'parsing' && (
          <div className="space-y-4">
            <div className="bg-[#001021] p-4 rounded-xl border border-[#002B49] flex justify-between items-center text-xs">
              <span className="text-slate-400 font-bold uppercase tracking-wider flex items-center gap-2">
                <Layers className="w-4 h-4 text-[#00A3E0]" /> Structural Document Section Parsing
              </span>
              <span className="text-[#00A3E0] font-mono font-bold">
                {totalPageCount} Pages Structured
              </span>
            </div>

            <div className="space-y-4">
              {pageBreakdown.map((p) => (
                <div key={p.page} className="bg-[#001021] border border-[#002B49] rounded-xl p-5 shadow-md space-y-3">
                  <div className="flex justify-between items-center pb-2 border-b border-[#002B49]">
                    <span className="text-xs font-bold text-white flex items-center gap-2">
                      <FileText className="w-4 h-4 text-[#00A3E0]" /> Page {p.page} Section Breakdown
                    </span>
                    <span className="text-[10px] font-mono text-slate-400">
                      {p.clauseCount} Legal Provisions Identified
                    </span>
                  </div>

                  <div className="text-xs text-slate-300 font-mono space-y-2">
                    <div className="text-[#00A3E0] font-bold uppercase">
                      Heading: {p.sampleHeading}
                    </div>
                    <div className="bg-[#000814] p-3 rounded-lg border border-[#002B49] text-slate-400">
                      "{p.sampleText || 'No page text was stored for this document.'}"
                    </div>
                    {Array.isArray(p.sections) && p.sections.length > 0 && (
                      <div className="space-y-2">
                        {p.sections.map((section: any, index: number) => (
                          <div key={`${section.page_reference}-${index}`} className="bg-[#00182C] p-3 rounded-lg border border-[#002B49]">
                            <div className="flex justify-between gap-3 text-[#00A3E0] font-bold">
                              <span>{section.clause_type}</span>
                              <span>Page {section.page_reference}</span>
                            </div>
                            <p className="mt-2 text-slate-300 whitespace-pre-wrap">{section.extracted_text}</p>
                            <p className="mt-2 text-[10px] text-slate-400 font-mono">
                              Policy reference: {section.rag_reference_used || 'MISSING-POLICY'}
                            </p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

      </div>

      {/* Human-in-the-Loop Governance Sign-Off */}
      {activeJobId && clauses.length > 0 && (
        <div className="bg-[#00182C] border border-[#002B49] rounded-3xl p-8 shadow-2xl space-y-4">
          <h3 className="text-sm font-bold text-white flex items-center gap-2">
            <ArchiveX className="w-5 h-5 text-[#00A3E0]" />
            Human-in-the-Loop Governance Sign-Off
          </h3>
          
          {reviewStatus ? (
            <div className={`p-5 rounded-xl flex items-center gap-4 ${reviewStatus === 'ACCEPT' ? 'bg-emerald-500/10 border border-emerald-500/30 text-emerald-400' : 'bg-rose-500/10 border border-rose-500/30 text-rose-400'}`}>
              {reviewStatus === 'ACCEPT' ? <CheckCircle className="w-8 h-8" /> : <XCircle className="w-8 h-8" />}
              <div>
                <p className="font-bold text-sm tracking-wide">Document {reviewStatus}ED</p>
                <p className="text-xs opacity-80 mt-0.5">Audit action securely logged and committed to Tata Corporate Archive.</p>
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              <textarea
                placeholder="Enter formal compliance notes or reviewer comments..."
                value={reviewComments}
                onChange={(e) => setReviewComments(e.target.value)}
                className="w-full bg-[#001021] border border-[#002B49] rounded-xl p-4 text-xs text-white focus:border-[#00A3E0] outline-none min-h-[90px] resize-none"
              />
              <div className="flex gap-4">
                <button 
                  onClick={() => handleReviewAction('ACCEPT')}
                  disabled={isSubmitting}
                  className="flex-1 bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/50 text-emerald-400 font-bold py-3.5 rounded-xl transition-all flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer text-xs uppercase tracking-wider"
                >
                  <CheckCircle className="w-4 h-4" /> Accept Contract
                </button>
                <button 
                  onClick={() => handleReviewAction('REJECT')}
                  disabled={isSubmitting}
                  className="flex-1 bg-rose-600/20 hover:bg-rose-600/30 border border-rose-500/50 text-rose-400 font-bold py-3.5 rounded-xl transition-all flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer text-xs uppercase tracking-wider"
                >
                  <XCircle className="w-4 h-4" /> Reject Contract
                </button>
              </div>
            </div>
          )}
        </div>
      )}

    </div>
  );
};