import React, { useState, useEffect } from 'react';
import axios from 'axios';
import { DocumentHistorySidebar } from './component/DocumentHistorySidebar';
import { DocumentWorkspace } from './component/DocumentWorkspace';
import { AdminPortal } from './component/AdminPortal';
import { AuthGate } from './component/AuthGate';
import { LegalOpsDashboard } from './component/LegalOpsDashboard';
import { LegalChatWidget } from './component/LegalChatWidget';
import { API_BASE_URL } from './config/api';
import { User, Settings, LogOut, X, CheckCircle2, Award, ShieldAlert, FileText, Key, LayoutDashboard } from 'lucide-react';
import { BrowserRouter, useLocation, useNavigate } from 'react-router-dom';
import './AppTheme.css';

type PageSection = 'overview' | 'workspace' | 'admin';
type WorkspaceTab = 'clauses' | 'ocr' | 'parsing' | 'ragas';
type AdminPage = 'multiuser_directory' | 'llm_keysetting' | 'user_approval';

const OWNER_ADMIN_EMAIL = 'dhananjayraj8210@gmail.com';

const getUserRouteId = (user: any): string =>
  String(user?.id ?? user?.user_id ?? user?.email ?? user?.username ?? 'user').trim();

const hashUserRouteId = async (user: any): Promise<string> => {
  const identity = new TextEncoder().encode(getUserRouteId(user));
  const digest = await crypto.subtle.digest('SHA-256', identity);
  return Array.from(new Uint8Array(digest))
    .map((value) => value.toString(16).padStart(2, '0'))
    .join('')
    .slice(0, 32);
};

const decodeRouteSegment = (segment: string): string => {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
};
// Global Axios Interceptors (Reading from sessionStorage)
axios.interceptors.request.use((config) => {
  const token = sessionStorage.getItem('access_token');
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

axios.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response && error.response.status === 401 && sessionStorage.getItem('access_token')) {
      sessionStorage.removeItem('access_token');
      sessionStorage.removeItem('user');
      window.location.reload();
    }
    return Promise.reject(error);
  }
);

function AuthenticatedApp() {
  const navigate = useNavigate();
  const location = useLocation();
  const [user, setUser] = useState<any>(null);
  const [routeIdentity, setRouteIdentity] = useState('');
  const [hashedRouteId, setHashedRouteId] = useState('');
  const [clickedJobId, setClickedJobId] = useState<string | null>(null);
  
  // Profile / Settings Modal State
  const [showProfile, setShowProfile] = useState(false);
  const [editName, setEditName] = useState('');
  const [editPassword, setEditPassword] = useState('');
  const [currentPassword, setCurrentPassword] = useState('');
  const [isUpdating, setIsUpdating] = useState(false);

  const userEmail = (user?.email || 'user@tata.com').toLowerCase();
  const userName = user?.full_name || user?.name || user?.username || 'Enterprise User';
  const userRole = user?.role || 'Compliance Officer';
  const userBU = user?.businessUnit || user?.business_unit || 'Enterprise Legal';
  const isOwner = userEmail.trim() === OWNER_ADMIN_EMAIL;
  const isAdminUser = isOwner || ['Admin', 'General Counsel', 'Senior Reviewer'].includes(userRole);
  const userIdentity = user ? getUserRouteId(user) : '';
  const userRouteId = routeIdentity === userIdentity ? hashedRouteId : '';
  const userRouteBase = userRouteId ? `/${userRouteId}` : '';
  const routeSegments = location.pathname.split('/').filter(Boolean);
  const routeUserId = decodeRouteSegment(routeSegments[0] || '');
  const rawSection = routeSegments[1] || '';
  const routeSection = ['llm_key_setting', 'user_approval', 'multiuser_directory']
    .includes(rawSection)
    ? 'admin'
    : rawSection;
  const nestedSection = routeSegments[2] || '';
  const activeSection: PageSection = ['overview', 'workspace', 'admin'].includes(routeSection)
    ? routeSection as PageSection
    : 'overview';
  const adminPage: AdminPage = rawSection === 'llm_key_setting'
    ? 'llm_keysetting'
    : rawSection === 'user_approval'
      ? 'user_approval'
      : rawSection === 'multiuser_directory'
        ? 'multiuser_directory'
        : nestedSection === 'llm_keysetting' || nestedSection === 'llm_key_setting'
          ? 'llm_keysetting'
          : nestedSection === 'user_approval'
            ? 'user_approval'
            : 'multiuser_directory';
  const workspaceTab: WorkspaceTab = ['ragasmatrics', 'ragas_metrics'].includes(nestedSection)
    ? 'ragas'
    : ['page_by_page_parshing', 'page_by_page_parsing'].includes(nestedSection)
      ? 'parsing'
      : nestedSection === 'page_by_page_ocr'
        ? 'ocr'
        : 'clauses';
  const isAdminSection = routeSection === 'admin';
  const isLegacySection = ['llm_key_setting', 'user_approval', 'multiuser_directory', 'multiuser_directory']
    .includes(rawSection);
  const isValidWorkspacePath = routeSection === 'workspace'
    && (routeSegments.length === 2 || (
      routeSegments.length === 3
      && ['ragasmatrics', 'ragas_metrics', 'page_by_page_parshing', 'page_by_page_parsing', 'page_by_page_ocr']
        .includes(nestedSection)
    ));
  const isValidAdminPath = routeSection === 'admin'
    && (routeSegments.length === 2 || (
      routeSegments.length === 3
      && ['llm_keysetting', 'llm_key_setting', 'user_approval', 'multiuser_directory', 'multiuser_directory']
        .includes(nestedSection)
    ));
  const hasValidRoute = routeUserId === userRouteId
    && routeSegments.length <= 3
    && (
      (routeSection === 'overview' && routeSegments.length === 2)
      || isValidWorkspacePath
      || isValidAdminPath
      || (routeSection === '' && routeSegments.length === 1)
      || isLegacySection && routeSegments.length === 2
    );

  useEffect(() => {
    const storedUser = sessionStorage.getItem('user');
    const token = sessionStorage.getItem('access_token');
    if (storedUser && token) {
      setUser(JSON.parse(storedUser));
    }
  }, []);

  useEffect(() => {
    let active = true;
    setRouteIdentity('');
    setHashedRouteId('');
    if (!userIdentity) return () => { active = false; };

    hashUserRouteId(user)
      .then((routeId) => {
        if (active) {
          setRouteIdentity(userIdentity);
          setHashedRouteId(routeId);
        }
      })
      .catch((error) => {
        console.error('Could not create the user route identifier:', error);
      });

    return () => { active = false; };
  }, [user, userIdentity]);

  useEffect(() => {
    if (!user || !userRouteId) return;

    if (
      !hasValidRoute
      || (isAdminSection && !isAdminUser)
      || (adminPage === 'user_approval' && !isOwner)
    ) {
      navigate(`${userRouteBase}/overview`, { replace: true });
    } else if (isLegacySection || !routeSection) {
      const legacyTarget = rawSection === 'llm_key_setting'
        ? `${userRouteBase}/admin/llm_keysetting`
        : rawSection === 'user_approval'
          ? `${userRouteBase}/admin/user_approval`
          : rawSection === 'multiuser_directory' || rawSection === 'multiuser_directory'
            ? `${userRouteBase}/admin/multiuser_directory`
            : `${userRouteBase}/overview`;
      navigate(legacyTarget, { replace: true });
    }
  }, [
    adminPage,
    hasValidRoute,
    isAdminSection,
    isAdminUser,
    isLegacySection,
    isOwner,
    navigate,
    rawSection,
    routeSection,
    user,
    userRouteId,
    userRouteBase,
  ]);

  const navigateToSection = (section: string) => {
    if (!userRouteBase) return;
    navigate(`${userRouteBase}/${section}`);
  };

  const handleLogout = () => {
    sessionStorage.removeItem('access_token');
    sessionStorage.removeItem('user');
    setUser(null);
    setClickedJobId(null);
    navigate('/', { replace: true });
  };

  const handleLoginSuccess = (arg1: any, arg2?: any) => {
    let token = arg2 ? arg1 : (arg1?.access_token || sessionStorage.getItem('access_token') || '');
    let userData = arg2 ? arg2 : (arg1?.user || arg1);

    if (token) sessionStorage.setItem('access_token', token);
    if (userData) {
      sessionStorage.setItem('user', JSON.stringify(userData));
      setUser(userData);
      navigate('/', { replace: true });
    }
    setClickedJobId(null);
  };

  const openProfileModal = () => {
    setEditName(userName);
    setEditPassword('');
    setCurrentPassword('');
    setShowProfile(true);
  };

  const handleProfileUpdate = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsUpdating(true);
    
    const token = sessionStorage.getItem('access_token');
    const updatePayload: any = {
      email: userEmail,
      full_name: editName
    };

    if (editPassword) {
      updatePayload.new_password = editPassword;
      updatePayload.current_password = currentPassword;
    }

    try {
      const response = await axios.put(`${API_BASE_URL}/auth/profile`, updatePayload, {
        headers: { Authorization: `Bearer ${token}` }
      });
      
      const updatedUser = response.data?.user || response.data?.data?.user || {
        ...user,
        full_name: editName,
        name: editName
      };

      setUser(updatedUser);
      sessionStorage.setItem('user', JSON.stringify(updatedUser));
      if (response.data?.access_token) {
        sessionStorage.setItem('access_token', response.data.access_token);
      }
      setEditPassword('');
      setCurrentPassword('');
      setShowProfile(false);
      alert('Profile updated successfully.');
    } catch (error: any) {
      console.error('Profile update failed:', error);
      const detail = error.response?.data?.detail;

      alert(detail || 'Profile update failed. Your saved profile was not changed.');
    } finally {
      setIsUpdating(false);
    }
  };

  if (!user) return <AuthGate onLoginSuccess={handleLoginSuccess} />;

  return (
    <div className="legal-app flex h-screen w-full overflow-hidden bg-[#000D1A] text-slate-200 font-sans relative">
      <DocumentHistorySidebar onSelectDocument={(jobId) => {
        setClickedJobId(jobId);
        navigateToSection('workspace');
      }} />

      <main className="flex-1 overflow-y-auto custom-scrollbar flex flex-col relative">
        
        {/* Navigation Header */}
        <header className="flex justify-between items-center px-8 py-3.5 bg-[#001021]/95 backdrop-blur-md border-b border-[#002B49] sticky top-0 z-20 shadow-md">
          <div className="flex items-center gap-6">
            <div className="flex items-center gap-2">
              <div className="p-1.5 bg-[#002B49] rounded-lg border border-[#004B87]">
                <Award className="w-5 h-5 text-[#00A3E0]" />
              </div>
              <div>
                <span className="text-[10px] font-black uppercase tracking-widest text-[#00A3E0]">TATA GROUP</span>
                <h2 className="text-xs font-bold text-white tracking-tight">AI Legal Intelligence Portal</h2>
              </div>
            </div>

            <nav aria-label="Main navigation">
              <div className="flex flex-wrap bg-[#001021] border border-[#002B49] rounded-xl p-1 gap-1">
                <button
                  type="button"
                  onClick={() => navigateToSection('overview')}
                  aria-current={activeSection === 'overview' ? 'page' : undefined}
                  className={`px-3 py-1.5 rounded-lg text-xs font-bold uppercase tracking-wider transition-all cursor-pointer flex items-center gap-1.5 ${
                    activeSection === 'overview'
                      ? 'bg-[#002B49] text-[#00A3E0] border border-[#004B87]'
                      : 'text-slate-400 hover:text-white'
                  }`}
                >
                  <LayoutDashboard className="w-3.5 h-3.5" /> Overview
                </button>

                <button 
                  type="button"
                  onClick={() => navigateToSection('workspace')}
                  aria-current={activeSection === 'workspace' ? 'page' : undefined}
                  className={`px-3 py-1.5 rounded-lg text-xs font-bold uppercase tracking-wider transition-all cursor-pointer flex items-center gap-1.5 ${
                    activeSection === 'workspace'
                      ? 'bg-[#002B49] text-[#00A3E0] border border-[#004B87]'
                      : 'text-slate-400 hover:text-white'
                  }`}
                >
                  <FileText className="w-3.5 h-3.5" /> Workspace
                </button>

                {isAdminUser && (
                  <button
                    type="button"
                    onClick={() => navigateToSection('admin')}
                    aria-current={isAdminSection ? 'page' : undefined}
                    className={`px-3 py-1.5 rounded-lg text-xs font-bold uppercase tracking-wider transition-all cursor-pointer flex items-center gap-1.5 ${
                      isAdminSection
                        ? 'bg-[#002B49] text-[#00A3E0] border border-[#004B87]'
                        : 'text-slate-400 hover:text-white'
                    }`}
                  >
                    <ShieldAlert className="w-3.5 h-3.5" /> Admin
                  </button>
                )}
              </div>
            </nav>
          </div>

          <div className="flex items-center gap-4">
            <div className="text-right">
              <p className="text-xs font-bold text-white tracking-wide">{userName}</p>
              <p className="text-[10px] font-bold tracking-widest uppercase text-[#00A3E0]">{userRole} • {userBU}</p>
            </div>
            
            <div className="h-9 w-9 rounded-xl bg-[#002B49] border border-[#004B87] flex items-center justify-center text-[#00A3E0] font-black text-sm">
              {userName.charAt(0).toUpperCase()}
            </div>
            
            <div className="h-6 w-px bg-[#002B49] mx-1"></div>
            
            {/* Account Settings Button (Name & Password Change) */}
            <button 
              onClick={openProfileModal} 
              className="p-2 text-slate-400 hover:text-[#00A3E0] hover:bg-[#002B49] rounded-lg transition-all cursor-pointer" 
              title="Account Settings (Change Name / Password)"
              aria-label="Open account settings"
            >
              <Settings className="w-4 h-4" />
            </button>

            {/* Logout Button */}
            <button 
              onClick={handleLogout} 
              className="p-2 text-slate-400 hover:text-rose-400 hover:bg-[#002B49] rounded-lg transition-all cursor-pointer" 
              title="Sign Out"
              aria-label="Sign out"
            >
              <LogOut className="w-4 h-4" />
            </button>
          </div>
        </header>

        {/* View Switch */}
        <div className="flex-1">
          {activeSection === 'overview' ? (
            <LegalOpsDashboard
              userName={userName}
              onOpenWorkspace={() => navigateToSection('workspace')}
              onSelectDocument={(jobId) => {
                setClickedJobId(jobId);
                navigateToSection('workspace');
              }}
            />
          ) : isAdminSection && isAdminUser ? (
            <AdminPortal
              section={
                adminPage === 'llm_keysetting'
                  ? 'llm_key_setting'
                  : adminPage === 'user_approval'
                    ? 'user_approval'
                    : 'multiuser_directory'
              }
              onSectionChange={(section) => {
                navigateToSection(
                  section === 'llm_key_setting'
                    ? 'admin/llm_keysetting'
                    : section === 'user_approval'
                      ? 'admin/user_approval'
                      : 'admin/multiuser_directory'
                );
              }}
            />
          ) : (
            <DocumentWorkspace
              selectedHistoryJobId={clickedJobId}
              onActiveJobChange={(jobId) => setClickedJobId(jobId)}
              activeTab={workspaceTab}
              onActiveTabChange={(tab) => navigateToSection(
                tab === 'ragas'
                  ? 'workspace/ragasmatrics'
                  : tab === 'parsing'
                    ? 'workspace/page_by_page_parshing'
                    : tab === 'ocr'
                      ? 'workspace/page_by_page_ocr'
                      : 'workspace'
              )}
            />
          )}
        </div>
      </main>

      {/* Account Settings Modal */}
      {showProfile && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-[#00182C] border border-[#002B49] rounded-2xl p-6 w-full max-w-md shadow-2xl relative">
            <button 
              onClick={() => setShowProfile(false)} 
              aria-label="Close account settings"
              className="absolute top-4 right-4 text-slate-400 hover:text-white transition-colors cursor-pointer"
            >
              <X className="w-5 h-5" />
            </button>
            
            <h2 className="text-base font-bold text-white mb-1 flex items-center gap-2">
              <User className="w-5 h-5 text-[#00A3E0]" /> Corporate Account Settings
            </h2>
            <p className="text-xs text-slate-400 mb-6">Update your display name or reset your access password.</p>
            
            <form className="space-y-4" onSubmit={handleProfileUpdate}>
              <div>
                <label className="block text-xs font-bold text-slate-300 uppercase tracking-wider mb-1">
                  Full Name
                </label>
                <input 
                  type="text" 
                  value={editName} 
                  onChange={(e) => setEditName(e.target.value)} 
                  required 
                  className="w-full bg-[#001021] border border-[#002B49] rounded-xl p-2.5 text-sm text-white focus:border-[#00A3E0] outline-none" 
                  placeholder="Enter full name"
                />
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-300 uppercase tracking-wider mb-1">
                  Corporate Email (SSO Locked)
                </label>
                <input 
                  type="email" 
                  value={userEmail} 
                  disabled 
                  className="w-full bg-[#001021]/50 border border-[#002B49]/50 rounded-xl p-2.5 text-sm text-slate-500 cursor-not-allowed font-mono" 
                />
              </div>

              {editPassword && (
                <div>
                  <label className="block text-xs font-bold text-slate-300 uppercase tracking-wider mb-1">
                    Current Password
                  </label>
                  <input
                    type="password"
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    required
                    autoComplete="current-password"
                    className="w-full bg-[#001021] border border-[#002B49] rounded-xl p-2.5 text-sm text-white focus:border-[#00A3E0] outline-none"
                    placeholder="Enter your current password"
                  />
                </div>
              )}
              <div>
                <label className="block text-xs font-bold text-slate-300 uppercase tracking-wider mb-1 flex items-center gap-1.5">
                  <Key className="w-3.5 h-3.5 text-[#00A3E0]" /> New Password (Optional)
                </label>
                <input 
                  type="password" 
                  value={editPassword} 
                  onChange={(e) => setEditPassword(e.target.value)} 
                  placeholder="Leave blank to keep current password" 
                  className="w-full bg-[#001021] border border-[#002B49] rounded-xl p-2.5 text-sm text-white focus:border-[#00A3E0] outline-none" 
                />
              </div>

              <button 
                type="submit" 
                disabled={isUpdating} 
                className="w-full bg-[#00A3E0] hover:bg-[#0082B3] text-[#001021] font-black py-3 rounded-xl transition-all mt-4 disabled:opacity-50 flex items-center justify-center gap-2 cursor-pointer uppercase tracking-wider text-xs"
              >
                {isUpdating ? 'Saving Changes...' : <><CheckCircle2 className="w-4 h-4 text-[#001021]"/> Save Account Settings</>}
              </button>
            </form>
          </div>
        </div>
      )}

      <LegalChatWidget currentDocumentId={clickedJobId || undefined} />
    </div>
  );
}

function App() {
  return (
    <BrowserRouter>
      <AuthenticatedApp />
    </BrowserRouter>
  );
}

export default App;