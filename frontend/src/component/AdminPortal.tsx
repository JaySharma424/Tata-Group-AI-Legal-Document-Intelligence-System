import React, { useCallback, useState, useEffect } from 'react';
import axios from 'axios';
import {
  ShieldCheck, CheckCircle2, AlertTriangle, Eye,
  RefreshCw, Award, Filter, Search, FileText, UserCheck, Clock, Layers,
  BookOpen, Sparkles, Cpu, Key, Sliders, Save, CheckCircle, XCircle, Activity,
  Download, Trash2, ClipboardList
} from 'lucide-react';
import { API_BASE_URL } from '../config/api';

interface AdminDocRecord {
  job_id: string;
  file_name: string;
  uploader_email: string;
  business_unit: string;
  document_type: string;
  confidentiality_level: string;
  review_priority: string;
  created_at: string;
  status: string;
  processing_status: string;
  processing_progress: number;
  processing_message: string;
  ocr_confidence: number;
  page_count: number;
  high_risk_count: number;
  clauses_count: number;
  audit_trail: Array<{
    action: string;
    user_email: string;
    timestamp: string;
    comments: string;
  }>;
}

interface AdminActivityRecord {
  id: string;
  job_id: string;
  file_name: string;
  actor: string;
  action: string;
  notes: string;
  escalated: boolean;
  event_type: 'review' | 'pipeline';
  timestamp: string | null;
}

interface ProviderStatus {
  provider: 'nvidia' | 'gemini' | 'openai' | 'claude';
  llm_model: string;
  is_configured: boolean;
  is_active: boolean;
}

type ApprovalRole = 'Admin' | 'General Counsel' | 'Senior Reviewer'
  | 'Compliance Officer' | 'Procurement Specialist' | 'Legal Analyst';

interface PendingUserRecord {
  id: number;
  full_name: string;
  email: string;
  business_unit: string;
  requested_role: string;
  approval_role: ApprovalRole;
  created_at: string;
}

interface ManagedUserRecord {
  id: number;
  full_name: string;
  email: string;
  business_unit: string;
  role: string;
  approval_status: string;
  is_active: boolean;
  created_at: string;
}

const DEFAULT_PROVIDER_SCOPE = '__default__';

const BUSINESS_UNITS = [
  DEFAULT_PROVIDER_SCOPE,
  'Enterprise Legal',
  'Compliance & Risk',
  'Procurement',
  'Executive Office',
  'Legal',
  'Legal & Compliance',
  'Corporate Strategy',
  'Enterprise',
];

const OWNER_ADMIN_EMAIL = 'dhananjayraj8210@gmail.com';
const APPROVAL_ROLES: ApprovalRole[] = [
  'Compliance Officer',
  'Procurement Specialist',
  'Legal Analyst',
  'Admin',
  'General Counsel',
  'Senior Reviewer',
];

const PROVIDER_DEFAULTS = {
  nvidia: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  gemini: 'gemini-4-hydrogen',
  openai: 'gpt-4o-mini',
  claude: 'claude-sonnet-5-6',
};

export type AdminPortalSection = 'multiuser_directory' | 'llm_key_setting' | 'user_approval';
type AdminTab = 'documents' | 'llm_settings' | 'user_approvals';

interface AdminPortalProps {
  section?: AdminPortalSection;
  onSectionChange?: (section: AdminPortalSection) => void;
}

export const AdminPortal: React.FC<AdminPortalProps> = ({ section, onSectionChange }) => {
  const [localAdminTab, setLocalAdminTab] = useState<AdminTab>('documents');
  const adminTab: AdminTab = section === 'llm_key_setting'
    ? 'llm_settings'
    : section === 'user_approval'
      ? 'user_approvals'
      : section === 'multiuser_directory'
        ? 'documents'
        : localAdminTab;
  const selectAdminTab = (tab: AdminTab) => {
    setLocalAdminTab(tab);
    if (onSectionChange) {
      onSectionChange(
        tab === 'llm_settings'
          ? 'llm_key_setting'
          : tab === 'user_approvals'
            ? 'user_approval'
            : 'multiuser_directory'
      );
    }
  };
  const [isOwner] = useState(() => {
    try {
      const currentUser = JSON.parse(sessionStorage.getItem('user') || '{}');
      return currentUser.email?.trim().toLowerCase() === OWNER_ADMIN_EMAIL;
    } catch {
      return false;
    }
  });

  const [documents, setDocuments] = useState<AdminDocRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [filterBu, setFilterBu] = useState<string>('ALL');
  const [filterStatus, setFilterStatus] = useState<string>('ALL');
  const [searchQuery, setSearchQuery] = useState('');
  
  // LLM Config State
  const [businessUnits, setBusinessUnits] = useState(BUSINESS_UNITS);
  const [selectedBusinessUnit, setSelectedBusinessUnit] = useState(DEFAULT_PROVIDER_SCOPE);
  const [selectedProvider, setSelectedProvider] = useState<ProviderStatus['provider']>('gemini');
  const [providerConfigs, setProviderConfigs] = useState<ProviderStatus[]>([]);
  const [selectedLlm, setSelectedLlm] = useState(PROVIDER_DEFAULTS.gemini);
  const [apiKey, setApiKey] = useState('');
  const [keyConfigured, setKeyConfigured] = useState(false);
  const [activeConfigSource, setActiveConfigSource] = useState<'admin_override' | 'global_default' | 'gcp_default' | 'unconfigured'>('unconfigured');
  const [gcpDefaultConfigured, setGcpDefaultConfigured] = useState(false);
  const [globalDefaultConfigured, setGlobalDefaultConfigured] = useState(false);
  const [configSaving, setConfigSaving] = useState(false);
  const [testingConnection, setTestingConnection] = useState(false);
  const [testResult, setTestResult] = useState<{ success: boolean; msg: string } | null>(null);
  const [pendingUsers, setPendingUsers] = useState<PendingUserRecord[]>([]);
  const [pendingUsersLoading, setPendingUsersLoading] = useState(false);
  const [approvingUserId, setApprovingUserId] = useState<number | null>(null);
  const [managedUsers, setManagedUsers] = useState<ManagedUserRecord[]>([]);
  const [managedUsersLoading, setManagedUsersLoading] = useState(false);
  const [userStatusUpdating, setUserStatusUpdating] = useState<number | null>(null);
  const [deletingUserId, setDeletingUserId] = useState<number | null>(null);
  const [deletingDocumentId, setDeletingDocumentId] = useState<string | null>(null);
  const [adminActivity, setAdminActivity] = useState<AdminActivityRecord[]>([]);
  const [activityLoading, setActivityLoading] = useState(false);
  const [activityActorFilter, setActivityActorFilter] = useState('');
  const [activityActionFilter, setActivityActionFilter] = useState('ALL');

  // Inspection Modal
  const [inspectDoc, setInspectDoc] = useState<AdminDocRecord | null>(null);
  const [docClauses, setDocClauses] = useState<any[]>([]);
  const [inspectLoading, setInspectLoading] = useState(false);
  const [inspectError, setInspectError] = useState<string | null>(null);
  
  const [actionSubmitting, setActionSubmitting] = useState<string | null>(null);

  const fetchAdminDocuments = useCallback(async () => {
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.get(`${API_BASE_URL}/review/admin/documents`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      setDocuments(response.data.documents || []);
    } catch (err) {
      console.error('Failed to load admin documents:', err);
    } finally {
      setLoading(false);
    }
  }, []);

  const fetchManagedUsers = useCallback(async () => {
    if (!isOwner) return;
    setManagedUsersLoading(true);
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.get(`${API_BASE_URL}/admin/users`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      setManagedUsers(response.data.users || []);
    } catch (error) {
      console.error('Failed to load managed user accounts:', error);
    } finally {
      setManagedUsersLoading(false);
    }
  }, [isOwner]);

  const handleUserStatusChange = async (user: ManagedUserRecord) => {
    const nextActive = !user.is_active;
    const verb = nextActive ? 'enable' : 'disable';
    if (!window.confirm(`Are you sure you want to ${verb} ${user.email}?`)) return;
    setUserStatusUpdating(user.id);
    try {
      const token = sessionStorage.getItem('access_token');
      await axios.post(`${API_BASE_URL}/admin/users/${user.id}/status`, {
        is_active: nextActive,
      }, {
        headers: { Authorization: `Bearer ${token}` },
      });
      setManagedUsers((items) => items.map((item) => (
        item.id === user.id ? { ...item, is_active: nextActive } : item
      )));
    } catch (error: any) {
      alert(error.response?.data?.detail || 'Could not update this account.');
    } finally {
      setUserStatusUpdating(null);
    }
  };

  const fetchAdminActivity = useCallback(async () => {
    setActivityLoading(true);
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.get(`${API_BASE_URL}/admin/activity`, {
        params: {
          limit: 150,
          actor: activityActorFilter.trim() || undefined,
          action: activityActionFilter === 'ALL' ? undefined : activityActionFilter,
        },
        headers: { Authorization: `Bearer ${token}` },
      });
      setAdminActivity(response.data.activities || []);
    } catch (error) {
      console.error('Failed to load admin activity:', error);
    } finally {
      setActivityLoading(false);
    }
  }, [activityActorFilter, activityActionFilter]);

  const handleDeleteManagedUser = async (user: ManagedUserRecord) => {
    const confirmation = window.prompt(
      `Permanently delete ${user.email}? This removes their login account and sessions. Their documents and audit records will be retained. Type DELETE to confirm.`
    );
    if (confirmation !== 'DELETE') return;
    setDeletingUserId(user.id);
    try {
      const token = sessionStorage.getItem('access_token');
      await axios.delete(`${API_BASE_URL}/admin/users/${user.id}`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      setManagedUsers((items) => items.filter((item) => item.id !== user.id));
      await fetchAdminActivity();
    } catch (error: any) {
      alert(error.response?.data?.detail || 'Could not delete this account.');
    } finally {
      setDeletingUserId(null);
    }
  };

  const handleDeleteDocument = async (doc: AdminDocRecord) => {
    const confirmation = window.prompt(
      `Permanently delete "${doc.file_name}" and all its analysis, clauses, pipeline and audit records? Type DELETE to confirm.`
    );
    if (confirmation !== 'DELETE') return;
    setDeletingDocumentId(doc.job_id);
    try {
      const token = sessionStorage.getItem('access_token');
      await axios.delete(`${API_BASE_URL}/admin/documents/${encodeURIComponent(doc.job_id)}`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      setDocuments((items) => items.filter((item) => item.job_id !== doc.job_id));
      if (inspectDoc?.job_id === doc.job_id) setInspectDoc(null);
      await fetchAdminActivity();
    } catch (error: any) {
      alert(error.response?.data?.detail || 'Document deletion could not be completed.');
    } finally {
      setDeletingDocumentId(null);
    }
  };

  const exportAdminDocumentRegister = () => {
    const headers = [
      'Document ID', 'File name', 'Uploader', 'Business unit', 'Document type',
      'Review status', 'Processing status', 'OCR confidence (%)', 'Pages',
      'High-risk clauses', 'Total clauses', 'Created at (IST)',
    ];
    const rows = filteredDocs.map((doc) => [
      doc.job_id, doc.file_name, doc.uploader_email, doc.business_unit, doc.document_type,
      doc.status, doc.processing_status, doc.ocr_confidence ?? '', doc.page_count ?? '',
      doc.high_risk_count ?? '', doc.clauses_count ?? '',
      doc.created_at ? new Intl.DateTimeFormat('en-IN', {
        timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short',
      }).format(new Date(doc.created_at)) : '',
    ]);
    const quote = (value: unknown) => `"${String(value ?? '').replace(/"/g, '""')}"`;
    const csv = [headers, ...rows].map((row) => row.map(quote).join(',')).join('\r\n');
    const blob = new Blob(['\uFEFF', csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'tata-legal-admin-document-register.csv';
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const formatIstTimestamp = (value: string | null) => {
    if (!value) return 'Timestamp unavailable';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return 'Timestamp unavailable';
    return new Intl.DateTimeFormat('en-IN', {
      timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short',
    }).format(date) + ' IST';
  };

  const fetchPendingUsers = useCallback(async () => {
    if (!isOwner) return;
    setPendingUsersLoading(true);
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.get(`${API_BASE_URL}/admin/user-approvals`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      setPendingUsers((response.data.users || []).map((user: Omit<PendingUserRecord, 'approval_role'>) => ({
        ...user,
        approval_role: APPROVAL_ROLES.includes(user.requested_role as ApprovalRole)
          ? user.requested_role as ApprovalRole
          : 'Compliance Officer',
      })));
    } catch (error) {
      console.error('Failed to load pending user approvals:', error);
    } finally {
      setPendingUsersLoading(false);
    }
  }, [isOwner]);

  const handleApproveUser = async (user: PendingUserRecord) => {
    setApprovingUserId(user.id);
    try {
      const token = sessionStorage.getItem('access_token');
      await axios.post(`${API_BASE_URL}/admin/user-approvals/${user.id}/approve`, {
        role: user.approval_role,
      }, {
        headers: { Authorization: `Bearer ${token}` }
      });
      setPendingUsers((current) => current.filter((pendingUser) => pendingUser.id !== user.id));
    } catch (error: any) {
      console.error('Failed to approve user:', error);
      alert(error.response?.data?.detail || 'Could not approve this account.');
    } finally {
      setApprovingUserId(null);
    }
  };

  const handleRejectUser = async (user: PendingUserRecord) => {
    if (!window.confirm(`Permanently delete the pending registration for ${user.email}?`)) return;
    setApprovingUserId(user.id);
    try {
      const token = sessionStorage.getItem('access_token');
      await axios.post(`${API_BASE_URL}/admin/user-approvals/${user.id}/reject`, {}, {
        headers: { Authorization: `Bearer ${token}` }
      });
      setPendingUsers((current) => current.filter((pendingUser) => pendingUser.id !== user.id));
    } catch (error: any) {
      console.error('Failed to reject user:', error);
      alert(error.response?.data?.detail || 'Could not reject this account.');
    } finally {
      setApprovingUserId(null);
    }
  };

  const fetchLlmConfig = useCallback(async (
    provider: ProviderStatus['provider'] = selectedProvider,
    preferEffectiveProvider = false,
  ) => {
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.get(`${API_BASE_URL}/admin/llm-config`, {
        params: { business_unit: selectedBusinessUnit },
        headers: { Authorization: `Bearer ${token}` }
      });
      const configs: ProviderStatus[] = response.data.providers || [];
      const effectiveProvider = response.data.provider as ProviderStatus['provider'] | '';
      const providerToDisplay = preferEffectiveProvider && effectiveProvider
        ? effectiveProvider
        : provider;
      const selectedConfig = configs.find((item) => item.provider === providerToDisplay);
      const isEffectiveProvider = Boolean(effectiveProvider && providerToDisplay === effectiveProvider);

      setProviderConfigs(configs);
      setActiveConfigSource(response.data.config_source || 'unconfigured');
      setGcpDefaultConfigured(Boolean(response.data.gcp_default_available));
      setGlobalDefaultConfigured(Boolean(response.data.global_default_available));
      if (preferEffectiveProvider && effectiveProvider) {
        setSelectedProvider(effectiveProvider);
      }
      setSelectedLlm(
        (isEffectiveProvider ? response.data.llm_model : '')
        || selectedConfig?.llm_model
        || PROVIDER_DEFAULTS[providerToDisplay]
      );
      setKeyConfigured(
        isEffectiveProvider
          ? Boolean(response.data.is_configured)
          : Boolean(selectedConfig?.is_configured)
      );
    } catch (err) {
      console.error('Failed to load LLM config:', err);
    }
  }, [selectedBusinessUnit, selectedProvider]);

  useEffect(() => {
    fetchAdminDocuments();
    void fetchAdminActivity();
    if (isOwner) {
      void fetchPendingUsers();
      void fetchManagedUsers();
    }
    axios.get(`${API_BASE_URL}/auth/business-units`)
      .then((response) => {
        const units = response.data?.business_units;
        if (Array.isArray(units) && units.length > 0) {
          setBusinessUnits(units);
          setSelectedBusinessUnit((current) => current === DEFAULT_PROVIDER_SCOPE || units.includes(current) ? current : units[0]);
        }
      })
      .catch((error) => console.warn('Business-unit list could not be refreshed.', error));

    // 🚀 FIX: Hardcoded 5-second setInterval removed to stop log flooding
    // Switched to event-driven sync
    const handleAuditUpdate = () => fetchAdminDocuments();
    window.addEventListener('audit_updated', handleAuditUpdate);

    return () => {
      window.removeEventListener('audit_updated', handleAuditUpdate);
    };
  }, [fetchAdminDocuments, fetchAdminActivity, fetchPendingUsers, fetchManagedUsers, isOwner]);
  const handleSetGlobalDefault = async () => {
    if (!window.confirm(
      `Use the active ${selectedProvider} provider for ${selectedBusinessUnit} as the default for business units without their own override?`
    )) return;

    setConfigSaving(true);
    setTestResult(null);
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.post(
        `${API_BASE_URL}/admin/llm-config/set-global-default`,
        {},
        {
          params: { business_unit: selectedBusinessUnit },
          headers: { Authorization: `Bearer ${token}` },
        }
      );
      setTestResult({
        success: true,
        msg: `Global default saved: ${response.data.provider} / ${response.data.llm_model}. New business units inherit it unless they have their own override.`,
      });
      if (selectedBusinessUnit !== DEFAULT_PROVIDER_SCOPE) {
        await fetchLlmConfig(selectedProvider, false);
      }
    } catch (error: any) {
      console.error('Failed to set global provider default:', error);
      setTestResult({
        success: false,
        msg: error.response?.data?.detail || 'Could not set the global provider default.',
      });
    } finally {
      setConfigSaving(false);
    }
  };

  const handleUseGlobalDefault = async () => {
    if (!window.confirm(
      `Deactivate the local ${selectedBusinessUnit} override and inherit the shared Admin default? The saved local keys will be kept but inactive.`
    )) return;

    setConfigSaving(true);
    setTestResult(null);
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.post(
        `${API_BASE_URL}/admin/llm-config/use-global-default`,
        {},
        {
          params: { business_unit: selectedBusinessUnit },
          headers: { Authorization: `Bearer ${token}` },
        }
      );
      await fetchLlmConfig(selectedProvider, true);
      setApiKey('');
      setTestResult({
        success: true,
        msg: `${selectedBusinessUnit} now inherits ${response.data.provider} / ${response.data.llm_model} from the shared Admin default. Saved local keys were retained.`,
      });
    } catch (error: any) {
      console.error('Failed to activate shared provider default:', error);
      setTestResult({
        success: false,
        msg: error.response?.data?.detail || 'Could not switch this business unit to the shared Admin default.',
      });
    } finally {
      setConfigSaving(false);
    }
  };

  const handleUseGcpDefault = async () => {
    if (!window.confirm(
      `Use the Cloud Run Gemini default for ${selectedBusinessUnit}? Saved provider keys will be kept but made inactive.`
    )) return;

    setConfigSaving(true);
    setTestResult(null);
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.post(
        `${API_BASE_URL}/admin/llm-config/use-gcp-default`,
        {},
        {
          params: { business_unit: selectedBusinessUnit },
          headers: { Authorization: `Bearer ${token}` },
        }
      );
      setSelectedProvider('gemini');
      setSelectedLlm(response.data.llm_model || PROVIDER_DEFAULTS.gemini);
      setApiKey('');
      setKeyConfigured(true);
      setActiveConfigSource('gcp_default');
      setProviderConfigs((current) => current.map((item) => ({ ...item, is_active: false })));
      setGcpDefaultConfigured(true);
      setTestResult({
        success: true,
        msg: `Cloud Run Gemini default is active for ${selectedBusinessUnit} using ${response.data.llm_model}.`,
      });
    } catch (error: any) {
      console.error('Failed to activate Cloud Run Gemini default:', error);
      setTestResult({
        success: false,
        msg: error.response?.data?.detail || 'Could not activate the Cloud Run Gemini default.',
      });
    } finally {
      setConfigSaving(false);
    }
  };

  useEffect(() => {
    void fetchLlmConfig(selectedProvider, true);
    // Business-unit changes should select the effective provider reported by the backend.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedBusinessUnit]);

  useEffect(() => {
    void fetchLlmConfig(selectedProvider, false);
  }, [selectedProvider, fetchLlmConfig]);

  const handleSaveLlmConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    setConfigSaving(true);
    setTestResult(null);

    try {
      const token = sessionStorage.getItem('access_token');
      await axios.post(`${API_BASE_URL}/admin/llm-config`, {
        business_unit: selectedBusinessUnit,
        provider: selectedProvider,
        api_key: apiKey || undefined,
        llm_model: selectedLlm,
      }, {
        headers: { Authorization: `Bearer ${token}` }
      });

      // Refresh the active provider chips/model from the server before
      // claiming that this provider is now active.
      await fetchLlmConfig(selectedProvider, false);
      setActiveConfigSource(selectedBusinessUnit === DEFAULT_PROVIDER_SCOPE ? 'global_default' : 'admin_override');
      setApiKey('');
      alert(selectedBusinessUnit === DEFAULT_PROVIDER_SCOPE
        ? `Saved ${selectedProvider} / ${selectedLlm} as the default for all business units without an override.`
        : `Saved and activated ${selectedProvider} / ${selectedLlm} for ${selectedBusinessUnit}.`);
    } catch (err: any) {
      console.error('Failed to save LLM config:', err);
      alert(err.response?.data?.detail || 'Failed to update LLM configuration.');
    } finally {
      setConfigSaving(false);
    }
  };

  const handleTestConnection = async () => {
    setTestingConnection(true);
    setTestResult(null);

    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.post(`${API_BASE_URL}/admin/llm-config/test`, {
        business_unit: selectedBusinessUnit,
        provider: selectedProvider,
        api_key: apiKey || undefined,
        llm_model: selectedLlm
      }, {
        headers: { Authorization: `Bearer ${token}` }
      });

      setTestResult({ success: true, msg: response.data.message });
    } catch (err: any) {
      setTestResult({ 
        success: false, 
        msg: err.response?.data?.detail || 'Connection test failed. Please verify API key.' 
      });
    } finally {
      setTestingConnection(false);
    }
  };

  const handleAdminAction = async (docId: string, action: 'ACCEPT' | 'REJECT' | 'MANUAL_REVIEW') => {
    setActionSubmitting(docId);
    try {
      const token = sessionStorage.getItem('access_token');
      let currentUser = 'unknown';
      try {
        currentUser = JSON.parse(sessionStorage.getItem('user') || '{}').email || 'unknown';
      } catch {
        currentUser = 'unknown';
      }
      
      await axios.post(`${API_BASE_URL}/review/admin/review/action`, {
        job_id: docId,
        action: action,
        comments: `Admin (${currentUser}) marked document as ${action}`
      }, {
        headers: { Authorization: `Bearer ${token}` }
      });

      setDocuments(prev => prev.map(d => {
        if (d.job_id === docId) {
          return { ...d, status: `ADMIN_${action}` };
        }
        return d;
      }));

      window.dispatchEvent(new Event('audit_updated'));
      alert(`Admin Action Success: Document updated to ${action.replace('_', ' ')}`);
    } catch (err) {
      console.error('Admin action failed:', err);
      alert('Failed to update document status in database.');
    } finally {
      setActionSubmitting(null);
    }
  };

  const handleInspectDocument = async (doc: AdminDocRecord) => {
    setInspectDoc(doc);
    setDocClauses([]);
    setInspectError(null);
    setInspectLoading(true);
    try {
      const token = sessionStorage.getItem('access_token');
      const response = await axios.get(`${API_BASE_URL}/documents/${doc.job_id}`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      setDocClauses(response.data.clauses || []);
    } catch (err: any) {
      console.error('Failed to inspect document clauses:', err);
      setDocClauses([]);
      setInspectError(err.response?.data?.detail || 'Could not load this document. No previous document data is shown.');
    } finally {
      setInspectLoading(false);
    }
  };

  const filteredDocs = documents.filter(doc => {
    const matchesBu = filterBu === 'ALL' || doc.business_unit === filterBu;
    const storedStatus = String(doc.status || '').toUpperCase();
    const statusAliases: Record<string, string[]> = {
      ACCEPT: ['ACCEPT', 'ADMIN_ACCEPT', 'APPROVED'],
      REJECT: ['REJECT', 'ADMIN_REJECT', 'REJECTED'],
      MANUAL_REVIEW: ['MANUAL_REVIEW', 'ADMIN_MANUAL_REVIEW', 'ESCALATE'],
      PENDING_REVIEW: ['PENDING_REVIEW', 'PENDING'],
    };
    const matchesStatus = filterStatus === 'ALL'
      || doc.processing_status === filterStatus
      || (statusAliases[filterStatus] || [filterStatus]).includes(storedStatus);
    const matchesSearch = doc.file_name.toLowerCase().includes(searchQuery.toLowerCase()) || 
                          doc.uploader_email.toLowerCase().includes(searchQuery.toLowerCase());
    return matchesBu && matchesStatus && matchesSearch;
  });

  const totalUploads = documents.length;
  const pendingReview = documents.filter(d => d.status === 'PENDING_REVIEW' || !d.status).length;
  const acceptedDocs = documents.filter(d => d.status.includes('ACCEPT')).length;
  const manualReviewDocs = documents.filter(d => d.status.includes('MANUAL')).length;

  if (loading) {
    return <div className="p-8 text-[#00A3E0] font-mono text-xs">Loading Tata Admin Governance Console...</div>;
  }

  return (
    <div className="p-8 space-y-8 bg-[#000D1A] min-h-screen text-slate-100 font-sans max-w-7xl mx-auto">
      
      {/* Header with Tab Navigation */}
      <div className="border-b border-[#002B49] pb-6 flex items-center justify-between">
        <div>
          <div className="flex items-center gap-2 mb-1">
            <Award className="w-5 h-5 text-[#00A3E0]" />
            <span className="text-xs font-black uppercase tracking-widest text-[#00A3E0]">TATA GROUP CENTRAL GOVERNANCE</span>
          </div>
          <h1 className="text-3xl font-black tracking-tight text-white">
            Admin Governance & Control Portal
          </h1>
          <p className="text-xs text-slate-400 mt-1 flex items-center gap-2">
            <UserCheck className="w-3.5 h-3.5 text-emerald-400" /> Executive Oversight • Cross-User Document Audit & LLM Engine Settings
          </p>
        </div>

        {/* Tab Switcher */}
        <div className="flex bg-[#001021] border border-[#002B49] rounded-xl p-1 gap-1">
          <button 
            onClick={() => selectAdminTab('documents')}
            className={`px-4 py-2 rounded-lg text-xs font-bold uppercase tracking-wider transition-all cursor-pointer flex items-center gap-2 ${
              adminTab === 'documents' 
                ? 'bg-[#002B49] text-[#00A3E0] border border-[#004B87] shadow-md' 
                : 'text-slate-400 hover:text-white'
            }`}
          >
            <Layers className="w-4 h-4" /> Multi-User Directory
          </button>

          <button 
            onClick={() => selectAdminTab('llm_settings')}
            className={`px-4 py-2 rounded-lg text-xs font-bold uppercase tracking-wider transition-all cursor-pointer flex items-center gap-2 ${
              adminTab === 'llm_settings' 
                ? 'bg-[#002B49] text-[#00A3E0] border border-[#004B87] shadow-md' 
                : 'text-slate-400 hover:text-white'
            }`}
          >
            <Sliders className="w-4 h-4" /> LLM & Key Settings
          </button>

          {isOwner && (
            <button
              onClick={() => selectAdminTab('user_approvals')}
              className={`px-4 py-2 rounded-lg text-xs font-bold uppercase tracking-wider transition-all cursor-pointer flex items-center gap-2 ${
                adminTab === 'user_approvals'
                  ? 'bg-[#002B49] text-[#00A3E0] border border-[#004B87] shadow-md'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              <UserCheck className="w-4 h-4" /> User approvals ({pendingUsers.length})
            </button>
          )}
        </div>
      </div>

      {adminTab === 'user_approvals' && isOwner && (
        <section className="space-y-5" aria-labelledby="pending-approvals-heading">
          <div className="flex items-center justify-between border-b border-[#002B49] pb-4">
            <div>
              <h2 id="pending-approvals-heading" className="text-xl font-black text-white">Pending account approvals</h2>
              <p className="text-xs text-slate-400 mt-1">
                Only {OWNER_ADMIN_EMAIL} can approve registrations and assign access roles.
              </p>
            </div>
            <button
              onClick={() => void fetchPendingUsers()}
              disabled={pendingUsersLoading}
              className="rounded-xl border border-[#004B87] bg-[#002B49] p-2 text-[#00A3E0] disabled:opacity-50"
              aria-label="Refresh pending accounts"
            >
              <RefreshCw className={`w-4 h-4 ${pendingUsersLoading ? 'animate-spin' : ''}`} />
            </button>
          </div>

          {pendingUsersLoading ? (
            <p className="rounded-xl border border-[#002B49] bg-[#00182C] p-6 text-center text-sm text-slate-400">
              Loading pending registrations…
            </p>
          ) : pendingUsers.length === 0 ? (
            <p className="rounded-xl border border-[#002B49] bg-[#00182C] p-6 text-center text-sm text-slate-400">
              No accounts are waiting for approval.
            </p>
          ) : (
            <div className="grid gap-4">
              {pendingUsers.map((user) => (
                <article key={user.id} className="rounded-2xl border border-[#002B49] bg-[#00182C] p-5 flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
                  <div>
                    <h3 className="font-bold text-white">{user.full_name}</h3>
                    <p className="text-xs text-slate-300">{user.email}</p>
                    <p className="mt-1 text-[11px] text-slate-500">
                      {user.business_unit} · Requested role: {user.requested_role}
                      {user.created_at ? ` · Submitted ${new Date(user.created_at).toLocaleDateString()}` : ''}
                    </p>
                  </div>
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
                    <label className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                      Role after approval
                      <select
                        value={user.approval_role}
                        onChange={(event) => {
                          const role = event.target.value as ApprovalRole;
                          setPendingUsers((current) => current.map((pendingUser) => (
                            pendingUser.id === user.id ? { ...pendingUser, approval_role: role } : pendingUser
                          )));
                        }}
                        className="mt-1 block min-w-48 rounded-lg border border-[#002B49] bg-[#001021] px-3 py-2 text-xs text-white"
                      >
                        {APPROVAL_ROLES.map((role) => <option key={role} value={role}>{role}</option>)}
                      </select>
                    </label>
                    <button
                      onClick={() => void handleApproveUser(user)}
                      disabled={approvingUserId !== null}
                      className="rounded-lg bg-emerald-500 px-4 py-2 text-xs font-black uppercase tracking-wide text-[#001021] disabled:opacity-50"
                    >
                      {approvingUserId === user.id ? 'Approving…' : 'Approve account'}
                    </button>
                    <button
                      onClick={() => void handleRejectUser(user)}
                      disabled={approvingUserId !== null}
                      className="rounded-lg border border-rose-500/50 bg-rose-500/10 px-4 py-2 text-xs font-black uppercase tracking-wide text-rose-300 disabled:opacity-50"
                    >
                      {approvingUserId === user.id ? 'Processing…' : 'Reject & delete'}
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      )}

      {adminTab === 'user_approvals' && isOwner && (
        <section className="space-y-4 rounded-2xl border border-[#002B49] bg-[#00182C] p-5">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-lg font-black text-white">Approved user accounts</h2>
              <p className="text-xs text-slate-400">Disabled accounts cannot sign in or access protected APIs. Historical documents and audit records are retained.</p>
            </div>
            <button onClick={() => void fetchManagedUsers()} disabled={managedUsersLoading} className="rounded-lg border border-[#004B87] bg-[#002B49] p-2 text-[#00A3E0]" aria-label="Refresh user accounts">
              <RefreshCw className={`h-4 w-4 ${managedUsersLoading ? 'animate-spin' : ''}`} />
            </button>
          </div>
          {managedUsersLoading ? (
            <p className="text-sm text-slate-400">Loading accounts…</p>
          ) : (
            <div className="space-y-2">
              {managedUsers.filter((item) => item.approval_status === 'APPROVED').map((account) => (
                <article key={account.id} className="flex flex-col gap-3 rounded-xl border border-[#002B49] p-4 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    <p className="font-bold text-white">{account.full_name}</p>
                    <p className="text-xs text-slate-300">{account.email}</p>
                    <p className="text-[11px] text-slate-500">{account.business_unit} · {account.role}</p>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className={`rounded-md px-2 py-1 text-[10px] font-bold uppercase ${account.is_active ? 'bg-emerald-500/10 text-emerald-300' : 'bg-rose-500/10 text-rose-300'}`}>
                      {account.is_active ? 'Active' : 'Disabled'}
                    </span>
                    {account.email.trim().toLowerCase() !== OWNER_ADMIN_EMAIL && (
                      <button
                        onClick={() => void handleDeleteManagedUser(account)}
                        disabled={deletingUserId !== null}
                        className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 px-3 py-2 text-xs font-bold text-rose-300 hover:bg-rose-500/10 disabled:opacity-50"
                        title="Permanently delete this account"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        {deletingUserId === account.id ? 'Deleting…' : 'Delete'}
                      </button>
                    )}
                    <button
                      onClick={() => void handleUserStatusChange(account)}
                      disabled={userStatusUpdating !== null}
                      className={`rounded-lg border px-3 py-2 text-xs font-bold disabled:opacity-50 ${account.is_active ? 'border-rose-500/40 text-rose-300' : 'border-emerald-500/40 text-emerald-300'}`}
                    >
                      {userStatusUpdating === account.id ? 'Saving…' : account.is_active ? 'Disable account' : 'Enable account'}
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      )}

      {/* TAB 1: MULTI-USER DOCUMENT DIRECTORY */}
      {adminTab === 'documents' && (
        <div className="space-y-8">
          {/* KPI Cards */}
          <div className="grid grid-cols-1 md:grid-cols-4 gap-5">
            <div className="bg-[#00182C] border border-[#002B49] border-t-4 border-t-[#00A3E0] rounded-2xl p-5 shadow-lg space-y-1">
              <div className="text-slate-400 text-[10px] font-black uppercase tracking-widest flex justify-between">
                <span>Total Uploads</span>
                <Layers className="w-4 h-4 text-[#00A3E0]" />
              </div>
              <div className="text-3xl font-black text-white">{totalUploads}</div>
              <p className="text-[10px] text-slate-500 font-mono">Across all business units</p>
            </div>

            <div className="bg-[#00182C] border border-[#002B49] border-t-4 border-t-amber-500 rounded-2xl p-5 shadow-lg space-y-1">
              <div className="text-slate-400 text-[10px] font-black uppercase tracking-widest flex justify-between">
                <span>Pending Review</span>
                <Clock className="w-4 h-4 text-amber-400" />
              </div>
              <div className="text-3xl font-black text-amber-400">{pendingReview}</div>
              <p className="text-[10px] text-slate-500 font-mono">Awaiting admin sign-off</p>
            </div>

            <div className="bg-[#00182C] border border-[#002B49] border-t-4 border-t-emerald-500 rounded-2xl p-5 shadow-lg space-y-1">
              <div className="text-slate-400 text-[10px] font-black uppercase tracking-widest flex justify-between">
                <span>Approved Contracts</span>
                <CheckCircle2 className="w-4 h-4 text-emerald-400" />
              </div>
              <div className="text-3xl font-black text-emerald-400">{acceptedDocs}</div>
              <p className="text-[10px] text-slate-500 font-mono">Committed to archive</p>
            </div>

            <div className="bg-[#00182C] border border-[#002B49] border-t-4 border-t-purple-500 rounded-2xl p-5 shadow-lg space-y-1">
              <div className="text-slate-400 text-[10px] font-black uppercase tracking-widest flex justify-between">
                <span>Manual Review Queue</span>
                <AlertTriangle className="w-4 h-4 text-purple-400" />
              </div>
              <div className="text-3xl font-black text-purple-400">{manualReviewDocs}</div>
              <p className="text-[10px] text-slate-500 font-mono">Flagged for legal counsel</p>
            </div>
          </div>

          {/* Filter Toolbar */}
          <div className="bg-[#00182C] border border-[#002B49] rounded-2xl p-4 flex flex-wrap gap-4 items-center justify-between shadow-xl">
            <div className="flex items-center gap-3 flex-1 min-w-[280px]">
              <Search className="w-4 h-4 text-[#00A3E0]" />
              <input 
                type="text" 
                placeholder="Search by file name or uploader email..." 
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full bg-[#001021] border border-[#002B49] rounded-xl px-3.5 py-2 text-xs text-white outline-none focus:border-[#00A3E0]"
              />
            </div>

            <div className="flex items-center gap-3">
              <Filter className="w-4 h-4 text-slate-400" />
              <select 
                value={filterBu} 
                onChange={(e) => setFilterBu(e.target.value)}
                className="bg-[#001021] border border-[#002B49] rounded-xl px-3 py-2 text-xs text-slate-300 outline-none"
              >
                <option value="ALL">All Business Units</option>
                {businessUnits.map((unit) => <option key={unit} value={unit}>{unit}</option>)}
              </select>

              <select 
                value={filterStatus} 
                onChange={(e) => setFilterStatus(e.target.value)}
                className="bg-[#001021] border border-[#002B49] rounded-xl px-3 py-2 text-xs text-slate-300 outline-none"
              >
                <option value="ALL">All Statuses</option>
                <option value="QUEUED">Queued</option>
                <option value="PROCESSING">Processing</option>
                <option value="COMPLETED">Completed</option>
                <option value="FAILED">Failed</option>
                <option value="PENDING_REVIEW">Pending Review</option>
                <option value="ACCEPT">Accepted</option>
                <option value="REJECT">Rejected</option>
                <option value="MANUAL_REVIEW">Manual Review</option>
              </select>

              <button 
                onClick={fetchAdminDocuments} 
                className="bg-[#002B49] hover:bg-[#003B73] border border-[#004B87] text-[#00A3E0] p-2 rounded-xl text-xs font-bold uppercase transition-all cursor-pointer"
                title="Refresh Directory"
              >
                <RefreshCw className="w-4 h-4" />
              </button>
            </div>
          </div>

          {/* Document Table */}
          <div className="bg-[#00182C] border border-[#002B49] rounded-2xl overflow-hidden shadow-2xl">
            <div className="p-5 border-b border-[#002B49] flex justify-between items-center bg-[#001021]">
              <h2 className="text-xs font-black uppercase tracking-widest text-[#00A3E0] flex items-center gap-2">
                <FileText className="w-4 h-4" /> Multi-User Document Master Directory ({filteredDocs.length})
              </h2>
              <button
                type="button"
                onClick={exportAdminDocumentRegister}
                disabled={filteredDocs.length === 0}
                className="mr-3 inline-flex items-center gap-1.5 rounded-lg border border-[#17608A] bg-[#06243A] px-3 py-2 text-[10px] font-bold uppercase tracking-wide text-sky-200 hover:bg-[#0A3451] disabled:opacity-40"
              >
                <Download className="h-3.5 w-3.5" /> Export CSV
              </button>
              <span className="text-[10px] font-mono text-emerald-400 flex items-center gap-1">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-ping"></span> Live Database Sync
              </span>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="bg-[#001424] border-b border-[#002B49] text-slate-400 font-bold uppercase tracking-wider text-[10px]">
                    <th className="p-4">Uploader / User</th>
                    <th className="p-4">Document Details</th>
                    <th className="p-4">BU & Type</th>
                    <th className="p-4 text-center">Risk Score</th>
                    <th className="p-4 text-center">Current Status</th>
                    <th className="p-4 text-center">Admin Controls</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#002B49]/60">
                  {filteredDocs.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="p-8 text-center text-slate-500 text-xs">
                        No user document records found matching filters.
                      </td>
                    </tr>
                  ) : (
                    filteredDocs.map((doc) => {
                      const statusStr = doc.status || 'PENDING';
                      const processingStatus = doc.processing_status || 'QUEUED';
                      const isAccepted = statusStr.includes('ACCEPT');
                      const isRejected = statusStr.includes('REJECT');
                      const isManual = statusStr.includes('MANUAL');

                      return (
                        <tr key={doc.job_id} className="hover:bg-[#002340]/50 transition-colors">
                          <td className="p-4">
                            <div className="font-bold text-white text-xs">{doc.uploader_email}</div>
                            <div className="text-[10px] text-slate-500 font-mono mt-0.5">
                              ID: {doc.job_id.substring(0, 8)}...
                            </div>
                          </td>

                          <td className="p-4">
                            <div className="font-bold text-slate-200">{doc.file_name}</div>
                            <div className="text-[10px] text-slate-400 mt-0.5 flex gap-2">
                              <span>{doc.page_count ?? '—'} Pages</span> • 
                              <span>OCR Quality: {doc.ocr_confidence > 0 ? `${Math.round(doc.ocr_confidence)}%` : 'Not available'}</span>
                            </div>
                          </td>

                          <td className="p-4">
                            <span className="px-2 py-1 bg-[#002B49] text-[#00A3E0] border border-[#004B87] rounded text-[10px] font-bold uppercase">
                              {doc.business_unit}
                            </span>
                            <div className="text-[10px] text-slate-400 mt-1">{doc.document_type}</div>
                          </td>

                          <td className="p-4 text-center">
                            {processingStatus !== 'COMPLETED' || doc.clauses_count === 0 ? (
                              <span className="px-2.5 py-1 bg-slate-500/10 border border-slate-500/30 text-slate-400 rounded-md font-bold text-[10px]">
                                Not analyzed
                              </span>
                            ) : doc.high_risk_count > 0 ? (
                              <span className="px-2.5 py-1 bg-rose-500/10 border border-rose-500/30 text-rose-400 rounded-md font-bold text-[10px] inline-flex items-center gap-1">
                                <AlertTriangle className="w-3 h-3" /> {doc.high_risk_count} High Risk
                              </span>
                            ) : (
                              <span className="px-2.5 py-1 bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 rounded-md font-bold text-[10px] inline-flex items-center gap-1">
                                <ShieldCheck className="w-3 h-3" /> Low Risk
                              </span>
                            )}
                          </td>

                          <td className="p-4 text-center">
                            <div className={`px-2.5 py-1 rounded-md text-[10px] font-black uppercase tracking-wider border inline-block ${
                              processingStatus === 'COMPLETED' ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30' :
                              processingStatus === 'FAILED' ? 'bg-rose-500/10 text-rose-400 border-rose-500/30' :
                              'bg-sky-500/10 text-sky-300 border-sky-500/30'
                            }`} title={doc.processing_message || ''}>
                              {processingStatus} {processingStatus !== 'COMPLETED' && processingStatus !== 'FAILED' ? `· ${doc.processing_progress || 0}%` : ''}
                            </div>
                            <div className={`mt-1 px-2.5 py-1 rounded-md text-[10px] font-black uppercase tracking-wider border inline-block ${
                              isAccepted ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30' :
                              isRejected ? 'bg-rose-500/10 text-rose-400 border-rose-500/30' :
                              isManual ? 'bg-purple-500/10 text-purple-400 border-purple-500/30' :
                              'bg-amber-500/10 text-amber-400 border-amber-500/30'
                            }`}>
                              Review: {statusStr}
                            </div>
                          </td>

                          <td className="p-4 text-center">
                            <div className="flex items-center justify-center gap-1.5">
                              <button 
                                onClick={() => handleInspectDocument(doc)}
                                className="p-1.5 bg-[#002B49] hover:bg-[#003B73] border border-[#004B87] text-[#00A3E0] rounded-lg transition-colors cursor-pointer"
                                title="Inspect Extracted Clauses & RAG Rationale"
                              >
                                <Eye className="w-3.5 h-3.5" />
                              </button>

                              <button 
                                onClick={() => handleAdminAction(doc.job_id, 'ACCEPT')}
                                disabled={actionSubmitting === doc.job_id}
                                className="px-2.5 py-1.5 bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/50 text-emerald-400 rounded-lg text-[10px] font-bold uppercase tracking-wider transition-all cursor-pointer disabled:opacity-50"
                              >
                                Accept
                              </button>

                              <button 
                                onClick={() => handleAdminAction(doc.job_id, 'REJECT')}
                                disabled={actionSubmitting === doc.job_id}
                                className="px-2.5 py-1.5 bg-rose-600/20 hover:bg-rose-600/30 border border-rose-500/50 text-rose-400 rounded-lg text-[10px] font-bold uppercase tracking-wider transition-all cursor-pointer disabled:opacity-50"
                              >
                                Reject
                              </button>

                              <button
                                onClick={() => void handleDeleteDocument(doc)}
                                disabled={deletingDocumentId !== null}
                                className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/10 px-2 py-1.5 text-[10px] font-bold uppercase tracking-wide text-rose-300 hover:bg-rose-500/20 disabled:opacity-50"
                                title="Permanently delete document and analysis"
                              >
                                <Trash2 className="h-3 w-3" />
                                {deletingDocumentId === doc.job_id ? 'Deleting…' : 'Delete'}
                              </button>

                              <button 
                                onClick={() => handleAdminAction(doc.job_id, 'MANUAL_REVIEW')}
                                disabled={actionSubmitting === doc.job_id}
                                className="px-2.5 py-1.5 bg-amber-600/20 hover:bg-amber-600/30 border border-amber-500/50 text-amber-400 rounded-lg text-[10px] font-bold uppercase tracking-wider transition-all cursor-pointer disabled:opacity-50"
                              >
                                Manual Review
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <section className="overflow-hidden rounded-2xl border border-[#17415D] bg-gradient-to-br from-[#071F34] via-[#061A2B] to-[#041321] shadow-xl">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#17415D] px-5 py-4">
              <div>
                <h2 className="flex items-center gap-2 text-sm font-black uppercase tracking-wider text-sky-200">
                  <ClipboardList className="h-4 w-4" /> Governance activity timeline
                </h2>
                <p className="mt-1 text-[11px] text-slate-400">Review decisions, escalation events, actors and audit notes.</p>
              </div>
              <button onClick={() => void fetchAdminActivity()} disabled={activityLoading} className="rounded-lg border border-[#23516E] px-3 py-2 text-xs font-bold text-sky-200 hover:bg-[#0B2A41] disabled:opacity-50">
                <RefreshCw className={`mr-1 inline h-3.5 w-3.5 ${activityLoading ? 'animate-spin' : ''}`} /> Refresh
              </button>
            </div>
            <div className="grid gap-3 border-b border-[#17415D] p-4 sm:grid-cols-2">
              <input value={activityActorFilter} onChange={(event) => setActivityActorFilter(event.target.value)} onBlur={() => void fetchAdminActivity()} placeholder="Filter by actor email" className="rounded-lg border border-[#23516E] bg-[#041321] px-3 py-2 text-xs text-white placeholder:text-slate-500 focus:border-sky-400 focus:outline-none" />
              <select value={activityActionFilter} onChange={(event) => setActivityActionFilter(event.target.value)} className="rounded-lg border border-[#23516E] bg-[#041321] px-3 py-2 text-xs text-white focus:border-sky-400 focus:outline-none">
                <option value="ALL">All actions</option>
                <option value="ACCEPT">Accept</option>
                <option value="REJECT">Reject</option>
                <option value="EDIT">Edit</option>
                <option value="ESCALATE">Escalate</option>
              </select>
            </div>
            {activityLoading ? (
              <p className="p-5 text-xs text-slate-400">Loading activity…</p>
            ) : adminActivity.length === 0 ? (
              <p className="p-5 text-xs text-slate-400">No matching audit activity was found.</p>
            ) : (
              <div className="max-h-[440px] divide-y divide-[#17415D]/70 overflow-y-auto">
                {adminActivity.map((activity) => (
                  <article key={activity.id} className="grid gap-2 px-5 py-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start hover:bg-[#0A2940]/50">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded-md border border-sky-500/30 bg-sky-500/10 px-2 py-1 text-[10px] font-black uppercase tracking-wide text-sky-200">{activity.action}</span>
                        <span className="truncate text-xs font-semibold text-slate-200">{activity.actor}</span>
                        {activity.escalated && <span className="text-[10px] font-bold text-amber-300">Escalated</span>}
                      </div>
                      <p className="mt-1 truncate text-xs text-slate-300">{activity.file_name}</p>
                      <p className="mt-1 break-words text-[11px] leading-relaxed text-slate-400">{activity.notes || 'No audit note supplied.'}</p>
                      <p className="mt-1 font-mono text-[10px] text-slate-500">Document: {activity.job_id}</p>
                    </div>
                    <time className="whitespace-nowrap text-[10px] text-slate-400">{formatIstTimestamp(activity.timestamp)}</time>
                  </article>
                ))}
              </div>
            )}
          </section>
        </div>
      )}

      {/* TAB 2: DYNAMIC LLM MODEL & API KEY CONTROL CENTER */}
      {adminTab === 'llm_settings' && (
        <div className="bg-[#00182C] border border-[#002B49] rounded-3xl p-8 shadow-2xl space-y-6 max-w-3xl mx-auto">
          
          <div className="border-b border-[#002B49] pb-4 flex items-center justify-between">
            <div>
              <h2 className="text-base font-black text-white flex items-center gap-2">
                <Cpu className="w-5 h-5 text-[#00A3E0]" /> LLM Provider & Key Management
              </h2>
              <p className="text-xs text-slate-400 mt-1">
                Configure one shared default provider and optional business-unit overrides. New business units inherit the shared default automatically.
              </p>
            </div>
            
            <span className="px-3 py-1 bg-[#001021] border border-[#004B87] text-[#00A3E0] rounded-lg text-xs font-mono font-bold">
              {keyConfigured ? 'Key configured · value never displayed' : 'No key configured'}
            </span>
          </div>

          <section
            aria-labelledby="provider-setup-guide"
            className="rounded-2xl border border-[#004B87]/60 bg-[#001021] p-5 space-y-3"
          >
            <h3 id="provider-setup-guide" className="text-xs font-black uppercase tracking-widest text-[#00A3E0] flex items-center gap-2">
              <BookOpen className="w-4 h-4" /> Provider setup
            </h3>
            <ol className="grid gap-2 text-xs text-slate-300 sm:grid-cols-3">
              <li><span className="font-bold text-white">1.</span> Choose the business unit, provider, and model.</li>
              <li><span className="font-bold text-white">2.</span> Enter its API key, then test the connection. For a saved key, leave this field blank.</li>
              <li><span className="font-bold text-white">3.</span> Save to activate the provider for the selected unit.</li>
            </ol>
            <p className="text-[11px] leading-relaxed text-slate-400">
              Set a provider under “All Business Units (default)” once, then override individual business units only when needed. Unit-specific overrides always take precedence. Keys are encrypted at rest and never displayed after saving.
            </p>
          </section>

          <form onSubmit={handleSaveLlmConfig} className="space-y-6">
            
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-2">
                <label className="block text-xs font-bold uppercase tracking-wider text-slate-300">
                  Business unit
                </label>
                <select
                  value={selectedBusinessUnit}
                  onChange={(event) => setSelectedBusinessUnit(event.target.value)}
                  className="w-full bg-[#001021] border border-[#002B49] rounded-xl p-3 text-sm text-white focus:border-[#00A3E0] outline-none"
                >
                  <option value={DEFAULT_PROVIDER_SCOPE}>All Business Units (default)</option>
                  {businessUnits.filter((unit) => unit !== DEFAULT_PROVIDER_SCOPE).map((unit) => <option key={unit} value={unit}>{unit}</option>)}
                </select>
              </div>
              <div className="space-y-2">
                <label className="block text-xs font-bold uppercase tracking-wider text-slate-300">
                  AI provider
                </label>
                <select
                  value={selectedProvider}
                  onChange={(event) => {
                    const value = event.target.value as ProviderStatus['provider'];
                    setSelectedProvider(value);
                    setSelectedLlm(PROVIDER_DEFAULTS[value]);
                    setApiKey('');
                    setTestResult(null);
                  }}
                  className="w-full bg-[#001021] border border-[#002B49] rounded-xl p-3 text-sm text-white focus:border-[#00A3E0] outline-none"
                >
                  <option value="nvidia">NVIDIA NIM</option>
                  <option value="gemini">Google Gemini</option>
                  <option value="openai">OpenAI</option>
                  <option value="claude">Anthropic Claude</option>
                </select>
              </div>
            </div>

            <div className="flex flex-wrap gap-2">
              {activeConfigSource === 'global_default' && (
                <span className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 text-[10px] font-bold uppercase text-sky-300">
                  Shared Admin default active
                </span>
              )}
              {activeConfigSource === 'gcp_default' && (
                <span className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-[10px] font-bold uppercase text-emerald-300">
                  Google Gemini: GCP default active
                </span>
              )}
              {providerConfigs.map((config) => (
                <span
                  key={config.provider}
                  className={`rounded-lg border px-2.5 py-1 text-[10px] font-bold uppercase ${
                    config.is_active
                      ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
                      : 'border-[#002B49] bg-[#001021] text-slate-400'
                  }`}
                >
                  {config.provider}: {config.is_active ? 'active' : config.is_configured ? 'saved' : 'not configured'}
                </span>
              ))}
            </div>
            <p className="text-[11px] text-slate-500">
              {selectedBusinessUnit === DEFAULT_PROVIDER_SCOPE
                ? 'This provider is inherited by every business unit that does not have its own active override.'
                : activeConfigSource === 'global_default'
                  ? 'This business unit inherits the shared Admin default. Saving a local provider creates an override for this unit only.'
                  : activeConfigSource === 'gcp_default'
                    ? 'The Cloud Run Gemini secret was explicitly enabled for this business unit.'
                    : activeConfigSource === 'admin_override'
                      ? 'This business unit uses its own Admin-saved provider override.'
                      : 'No provider is configured. Save a shared default or a provider override before uploading documents.'}
              {' '}Unit-specific overrides take precedence over the shared default.
            </p>
            <div className="space-y-2">
              <label className="block text-xs font-bold uppercase tracking-wider text-slate-300 flex items-center gap-2">
                <Sliders className="w-4 h-4 text-[#00A3E0]" /> Provider model
              </label>
              <input
                type="text"
                value={selectedLlm}
                onChange={(event) => setSelectedLlm(event.target.value)}
                required
                className="w-full bg-[#001021] border border-[#002B49] rounded-xl p-3 text-sm text-white focus:border-[#00A3E0] outline-none font-mono"
              />
            </div>

            {/* Custom API Key Input */}
            <div className="space-y-2">
              <label className="block text-xs font-bold uppercase tracking-wider text-slate-300 flex items-center gap-2">
                <Key className="w-4 h-4 text-[#00A3E0]" /> {selectedProvider} API key
              </label>
              <input 
                type="password" 
                value={apiKey} 
                onChange={(e) => setApiKey(e.target.value)}
                placeholder="Paste key; leave blank to keep this provider's saved key"
                className="w-full bg-[#001021] border border-[#002B49] rounded-xl p-3 text-sm text-white focus:border-[#00A3E0] outline-none font-mono placeholder:text-slate-600"
              />
              <p className="text-[11px] text-slate-500 font-mono">
                Keys are encrypted before storage. Saving this provider activates it for {selectedBusinessUnit}; other saved provider keys remain available.
              </p>
            </div>

            {/* Connection Test Output Box */}
            {testResult && (
              <div className={`p-4 rounded-xl border flex items-center gap-3 text-xs font-mono ${
                testResult.success 
                  ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400' 
                  : 'bg-rose-500/10 border-rose-500/30 text-rose-400'
              }`}>
                {testResult.success ? <CheckCircle className="w-5 h-5 shrink-0" /> : <XCircle className="w-5 h-5 shrink-0" />}
                <span>{testResult.msg}</span>
              </div>
            )}

            {/* Action Buttons */}
            <div className="flex flex-wrap gap-4 pt-2">
              {selectedBusinessUnit !== DEFAULT_PROVIDER_SCOPE && activeConfigSource === 'admin_override' && (
                <button
                  type="button"
                  onClick={handleSetGlobalDefault}
                  disabled={configSaving}
                  className="flex-1 border border-amber-500/40 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 font-bold py-3.5 rounded-xl transition-all text-xs uppercase tracking-wider disabled:opacity-40"
                >
                  Make Global Default
                </button>
              )}
              <button
                type="button"
                onClick={handleUseGlobalDefault}
                disabled={configSaving || !globalDefaultConfigured || selectedBusinessUnit === DEFAULT_PROVIDER_SCOPE || activeConfigSource === 'global_default'}
                title={globalDefaultConfigured ? 'Deactivate this unit override and inherit the shared Admin provider' : 'Save a provider under All Business Units (default) first'}
                className="flex-1 border border-sky-500/40 bg-sky-500/10 text-sky-300 hover:bg-sky-500/20 font-bold py-3.5 rounded-xl transition-all flex items-center justify-center gap-2 text-xs uppercase tracking-wider cursor-pointer disabled:opacity-40"
              >
                Use Shared Default
              </button>

              <button
                type="button"
                onClick={handleUseGcpDefault}
                disabled={configSaving || !gcpDefaultConfigured || selectedBusinessUnit === DEFAULT_PROVIDER_SCOPE || providerConfigs.length === 0}
                title={gcpDefaultConfigured ? 'Use the Cloud Run Gemini key for a unit that has saved provider settings' : 'Cloud Run GEMINI_API_KEY is not available'}
                className="flex-1 border border-emerald-500/40 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20 font-bold py-3.5 rounded-xl transition-all flex items-center justify-center gap-2 text-xs uppercase tracking-wider cursor-pointer disabled:opacity-40"
              >
                Use GCP Default
              </button>

              <button 
                type="button" 
                onClick={handleTestConnection}
                disabled={testingConnection}
                className="flex-1 bg-[#002B49] hover:bg-[#003B73] border border-[#004B87] text-[#00A3E0] font-bold py-3.5 rounded-xl transition-all flex items-center justify-center gap-2 text-xs uppercase tracking-wider cursor-pointer disabled:opacity-50"
              >
                {testingConnection ? 'Testing API Key...' : <><Activity className="w-4 h-4" /> Test Connection</>}
              </button>

              <button 
                type="submit" 
                disabled={configSaving}
                className="flex-1 bg-[#00A3E0] hover:bg-[#0082B3] text-[#001021] font-black py-3.5 rounded-xl transition-all flex items-center justify-center gap-2 text-xs uppercase tracking-wider shadow-lg shadow-[#00A3E0]/20 cursor-pointer disabled:opacity-50"
              >
                {configSaving ? 'Saving Settings...' : <><Save className="w-4 h-4 text-[#001021]" /> Save Configuration</>}
              </button>
            </div>

          </form>

        </div>
      )}

      {/* Clause Inspection Modal */}
      {inspectDoc && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-sm p-4">
          <div className="bg-[#00182C] border border-[#002B49] rounded-2xl p-6 w-full max-w-3xl shadow-2xl space-y-4 max-h-[85vh] overflow-y-auto custom-scrollbar">
            <div className="flex justify-between items-start border-b border-[#002B49] pb-3">
              <div>
                <span className="text-[10px] font-bold text-[#00A3E0] uppercase tracking-widest">Admin Deep Inspection</span>
                <h3 className="text-base font-black text-white">{inspectDoc.file_name}</h3>
                <p className="text-xs text-slate-400">Uploaded by: {inspectDoc.uploader_email}</p>
              </div>
              <button 
                onClick={() => setInspectDoc(null)} 
                className="p-1.5 bg-[#002B49] text-slate-400 hover:text-white rounded-lg cursor-pointer"
              >
                ✕
              </button>
            </div>

            {inspectLoading ? (
              <div className="p-8 text-center text-xs text-[#00A3E0] font-mono">Loading clauses and RAG reasoning...</div>
            ) : (
              <div className="space-y-4">
                {docClauses.map((clause, idx) => {
                  const ragRef = clause?.rag_reference_used || clause?.policy_citation || `KB-POLICY-${(clause?.clause_type || 'GENERAL').toUpperCase().replace(/\s+/g, '_')}-00${idx + 1}`;

                  return (
                    <div key={idx} className="bg-[#001021] border border-[#002B49] p-4 rounded-xl space-y-3 shadow-md">
                      <div className="flex justify-between items-center text-xs">
                        <span className="font-bold text-white uppercase flex items-center gap-2">
                          <span className="px-1.5 py-0.5 bg-[#002B49] border border-[#004B87] text-[#00A3E0] rounded font-mono text-[10px]">#{idx + 1}</span> {clause.clause_type}
                        </span>
                        <span className={`px-2.5 py-0.5 rounded text-[10px] font-black uppercase border ${
                          clause.risk_level === 'HIGH' ? 'bg-rose-500/10 text-rose-400 border-rose-500/30' : 
                          clause.risk_level === 'MEDIUM' ? 'bg-amber-500/10 text-amber-400 border-amber-500/30' :
                          'bg-emerald-500/10 text-emerald-400 border-emerald-500/30'
                        }`}>
                          Risk: {clause.risk_level}
                        </span>
                      </div>

                      <p className="text-xs text-slate-300 font-mono bg-[#000814] p-3 rounded-lg border border-[#002B49]">
                        "{clause.extracted_text}"
                      </p>

                      <div className="text-xs text-slate-300 bg-[#00182C] p-3 rounded-lg border border-[#002B49] space-y-2">
                        <div className="text-[#00A3E0] font-bold uppercase tracking-wider text-[11px] flex items-center gap-1.5">
                          <Sparkles className="w-3.5 h-3.5" /> RAG Rationale
                        </div>
                        <p className="text-slate-300 leading-relaxed">
                          {clause.risk_rationale}
                        </p>

                        <div className="flex items-center gap-2 pt-2 border-t border-[#002B49] text-[11px]">
                          <BookOpen className="w-3.5 h-3.5 text-[#00A3E0] shrink-0" />
                          <span className="font-mono text-slate-400">
                            <strong className="text-[#00A3E0]">Cited RAG Policy Reference:</strong>{' '}
                            <span className="px-2 py-0.5 rounded bg-[#001021] border border-[#004B87] text-slate-200 font-bold">
                              {ragRef}
                            </span>
                          </span>
                        </div>
                      </div>

                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

    </div>
  );
};
