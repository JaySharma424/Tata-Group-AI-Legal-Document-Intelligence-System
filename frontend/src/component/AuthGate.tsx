import React, { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { ShieldCheck, Building2, UserCheck, Mail, ArrowLeft, Award } from 'lucide-react';
import { API_BASE_URL } from '../config/api';
import './AuthGate.css';

interface GoogleCredentialResponse {
  credential: string;
}

interface GoogleIdentityServices {
  accounts: {
    id: {
      initialize: (options: {
        client_id: string;
        callback: (response: GoogleCredentialResponse) => void;
      }) => void;
      renderButton: (
        element: HTMLElement,
        options: {
          theme: 'outline';
          size: 'large';
          text: 'continue_with';
          shape: 'rectangular';
          width: number;
        },
      ) => void;
    };
  };
}

declare global {
  interface Window {
    google?: GoogleIdentityServices;
  }
}

interface UserData {
  name?: string;
  email: string;
  businessUnit?: string;
  role: string;
}

interface AuthProps {
  onLoginSuccess: (userOrToken: any, extraUser?: any) => void;
}

type AuthView = 'login' | 'register' | 'forgot';

const DEFAULT_BUSINESS_UNITS = [
  'Enterprise Legal',
  'Compliance & Risk',
  'Procurement',
  'Executive Office',
  'Legal',
  'Legal & Compliance',
  'Corporate Strategy',
  'Enterprise',
];

export const AuthGate: React.FC<AuthProps> = ({ onLoginSuccess }) => {
  const [view, setView] = useState<AuthView>('login');
  const [isGoogleSigningIn, setIsGoogleSigningIn] = useState(false);
  const [googleScriptError, setGoogleScriptError] = useState('');
  const googleButtonRef = useRef<HTMLDivElement>(null);
  const googleClientId = import.meta.env.VITE_GOOGLE_CLIENT_ID?.trim() || '';
  
  // Form States
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [businessUnit, setBusinessUnit] = useState('Enterprise Legal');
  const [businessUnits, setBusinessUnits] = useState(DEFAULT_BUSINESS_UNITS);
  const [role, setRole] = useState('Compliance Officer'); // Default standard operational role
  
  // Feedback Messages
  const [successMessage, setSuccessMessage] = useState('');
  const [error, setError] = useState('');

  const resetMessages = () => {
    setError('');
    setSuccessMessage('');
  };

  const handleGoogleCredential = useCallback(async (response: GoogleCredentialResponse) => {
    if (!response.credential) {
      setError('Google did not return a sign-in credential. Please try again.');
      return;
    }

    resetMessages();
    setIsGoogleSigningIn(true);
    try {
      const result = await axios.post(`${API_BASE_URL}/auth/google`, {
        credential: response.credential,
        business_unit: businessUnit,
      });
      const token = result.data?.access_token;
      const userData = result.data?.user;
      if (!token || !userData) {
        throw new Error('The sign-in service returned an incomplete response.');
      }

      sessionStorage.setItem('access_token', token);
      sessionStorage.setItem('user', JSON.stringify(userData));
      onLoginSuccess(token, userData);
    } catch (err: any) {
      console.error('Google sign-in failed:', err);
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : 'Google sign-in failed. Please try again.');
    } finally {
      setIsGoogleSigningIn(false);
    }
  }, [businessUnit, onLoginSuccess]);

  useEffect(() => {
    axios.get(`${API_BASE_URL}/auth/business-units`)
      .then((response) => {
        const units = response.data?.business_units;
        if (Array.isArray(units) && units.length > 0) {
          setBusinessUnits(units);
          setBusinessUnit((current) => units.includes(current) ? current : units[0]);
        }
      })
      .catch((loadError) => {
        console.warn('Business-unit list could not be refreshed; using standard options.', loadError);
      });
  }, []);

  useEffect(() => {
    if (view !== 'login' || !googleClientId) return;

    let active = true;
    const renderGoogleButton = () => {
      if (!active || !window.google || !googleButtonRef.current) return;
      googleButtonRef.current.replaceChildren();
      window.google.accounts.id.initialize({
        client_id: googleClientId,
        callback: handleGoogleCredential,
      });
      window.google.accounts.id.renderButton(googleButtonRef.current, {
        theme: 'outline',
        size: 'large',
        text: 'continue_with',
        shape: 'rectangular',
        width: Math.min(360, googleButtonRef.current.clientWidth),
      });
    };

    const script = document.querySelector<HTMLScriptElement>(
      'script[src="https://accounts.google.com/gsi/client"]',
    );
    if (window.google) {
      renderGoogleButton();
    } else if (script) {
      script.addEventListener('load', renderGoogleButton, { once: true });
      script.addEventListener('error', () => {
        if (active) setGoogleScriptError('Google sign-in could not be loaded. Check your connection and try again.');
      }, { once: true });
    }

    return () => {
      active = false;
    };
  }, [googleClientId, handleGoogleCredential, view]);

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    resetMessages();

    try {
      const formData = new URLSearchParams();
      formData.append('username', email);
      formData.append('password', password);
      formData.append('business_unit', businessUnit);
      
      const response = await axios.post(`${API_BASE_URL}/auth/login`, formData, {
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' }
      });

      const data = response.data;
      
      const token = 
        typeof data === 'string' ? data : (
        data?.access_token || 
        data?.accessToken || 
        data?.token || 
        data?.jwt || 
        data?.data?.access_token
      );

      if (token && token.length > 10) {
        const userData: UserData = data?.user || data?.data?.user || { 
          name: email.split('@')[0], 
          email, 
          role: 'Compliance Officer', 
          businessUnit: 'Enterprise Legal' 
        };
        
        sessionStorage.setItem('access_token', token);
        sessionStorage.setItem('user', JSON.stringify(userData));

        if (onLoginSuccess) {
          onLoginSuccess(token, userData);
        }
      } else {
        setError(`Token missing. Backend returned: ${JSON.stringify(data)}`);
      }
    } catch (err: any) {
      console.error("Login failed:", err);
      const detail = err.response?.data?.detail;
      setError(`Error: ${typeof detail === 'string' ? detail : 'Invalid credentials or server error.'}`);
    }
  };

  const handleRegister = async (e: React.FormEvent) => {
    e.preventDefault();
    resetMessages();

    if (!name || !email || !password) {
      setError('Please fill in all required fields.');
      return;
    }

    try {
      const response = await axios.post(`${API_BASE_URL}/auth/register`, {
        full_name: name,
        email: email,
        password: password,
        business_unit: businessUnit,
        role: role
      });
    
      setSuccessMessage(
        response.data?.message
        || 'Registration submitted. Sign-in will be available after owner approval.',
      );
      setPassword('');
      setView('login');
    } catch (err: any) {
      console.error('Registration failed:', err);
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : 'Failed to register user.');
    }
  };

  const handleForgotPassword = (e: React.FormEvent) => {
    e.preventDefault();
    resetMessages();
    setError('Email password recovery is not enabled. Please contact your administrator or use Google Sign-In.');
  };

  const formHeading = view === 'register'
    ? 'Create your account'
    : view === 'forgot'
      ? 'Account assistance'
      : 'Welcome back';
  const formSubtitle = view === 'register'
    ? 'Set up secure access to your legal operations workspace.'
    : view === 'forgot'
      ? 'Choose a sign-in method or contact your administrator for help.'
      : 'Sign in to continue to your legal intelligence workspace.';

  return (
    <main className="auth-shell">
      <section className="auth-visual" aria-label="Legal counsel workspace">
        <div className="auth-brand">
          <div className="auth-brand-mark"><Award size={22} strokeWidth={1.7} /></div>
          <div>
            <p className="auth-brand-name">TATA GROUP</p>
            <p className="auth-brand-product">AI LEGAL INTELLIGENCE</p>
          </div>
        </div>
        <div className="auth-visual-copy">
          <span className="auth-eyebrow">Counsel, considered</span>
          <h1>Clarity for every clause. Confidence in every decision.</h1>
          <p>Bring contracts, policies and legal work into one thoughtful workspace—ready for the people who protect your business.</p>
        </div>
        <img
          className="auth-illustration"
          src="/legal-counsel-illustration.svg"
          alt="Illustration of a lawyer reviewing documents at a desk surrounded by organized legal files"
        />
        <div className="auth-visual-footer">
          <ShieldCheck size={15} />
          <span>Private workspace · Built for legal teams</span>
        </div>
      </section>

      <section className="auth-panel" aria-label="Account sign in">
        <div className="auth-form-wrap">
          <p className="auth-eyebrow">Tata AI Legal</p>
          <h2 className="auth-form-heading">{formHeading}</h2>
          <p className="auth-form-subtitle">{formSubtitle}</p>

        {/* Feedback Banners */}
        {successMessage && (
          <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs rounded-lg font-medium text-center break-words shadow-sm">
            {successMessage}
          </div>
        )}
        {error && (
          <div className="p-3 bg-rose-50 border border-rose-200 text-rose-800 text-xs rounded-lg font-medium text-center break-words shadow-sm">
            {error}
          </div>
        )}

        {/* VIEW 1: LOGIN */}
        {view === 'login' && (
          <>
          <form onSubmit={handleLoginSubmit} className="space-y-4">
            <div>
              <label className="block text-xs font-bold text-slate-700 uppercase mb-1 flex items-center gap-1.5">
                <Building2 className="w-3.5 h-3.5 text-[#003B73]" /> Business unit
              </label>
              <select
                value={businessUnit}
                onChange={(e) => setBusinessUnit(e.target.value)}
                required
                className="w-full px-3.5 py-2.5 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-[#003B73] bg-slate-50 text-slate-900"
              >
                {businessUnits.map((unit) => <option key={unit} value={unit}>{unit}</option>)}
              </select>
              <p className="mt-1 text-[11px] text-slate-500">Sign in to the workspace assigned to your account.</p>
            </div>

            <div>
              <label className="block text-xs font-bold text-slate-700 uppercase mb-1 flex items-center gap-1.5">
                <Mail className="w-3.5 h-3.5 text-[#003B73]" /> Email address
              </label>
              <input 
                type="email" 
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full px-3.5 py-2.5 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-[#003B73] bg-slate-50 text-slate-900"
                placeholder="you@example.com"
              />
            </div>

            <div>
              <div className="flex justify-between items-center mb-1">
                <label className="block text-xs font-bold text-slate-700 uppercase">Password</label>
                <button 
                  type="button" 
                  onClick={() => { setView('forgot'); resetMessages(); }}
                  className="text-xs text-[#003B73] hover:underline font-bold cursor-pointer"
                >
                  Forgot password?
                </button>
              </div>
              <input 
                type="password" 
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full px-3.5 py-2.5 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-[#003B73] bg-slate-50 text-slate-900"
                placeholder="••••••••"
              />
            </div>

            <button 
              type="submit" 
              className="w-full bg-[#002B49] hover:bg-[#003B73] text-white py-3 rounded-lg text-sm font-bold transition-all shadow-lg shadow-[#002B49]/20 flex items-center justify-center gap-2 cursor-pointer mt-2"
            >
              <ShieldCheck className="w-4 h-4 text-[#00A3E0]" /> Sign in with email
            </button>

            <div className="text-center pt-2">
              <span className="text-xs text-slate-500">New reviewer or counsel? </span>
              <button 
                type="button" 
                onClick={() => { setView('register'); resetMessages(); }}
                className="text-xs font-bold text-[#003B73] hover:underline cursor-pointer"
              >
                Register an account
              </button>
            </div>
          </form>

          <div className="flex items-center gap-3 py-1" aria-hidden="true">
            <div className="h-px flex-1 bg-slate-200" />
            <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">or</span>
            <div className="h-px flex-1 bg-slate-200" />
          </div>

          {googleClientId ? (
            <div className="space-y-2">
              <div ref={googleButtonRef} className="flex min-h-10 justify-center" />
              {isGoogleSigningIn && (
                <p className="text-center text-xs text-slate-500" role="status">Verifying Google account…</p>
              )}
              {googleScriptError && (
                <p className="text-center text-xs text-rose-700" role="alert">{googleScriptError}</p>
              )}
            </div>
          ) : (
            <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-center text-xs leading-relaxed text-amber-900">
              Google Sign-In needs a web OAuth client ID configured for this deployment.
            </p>
          )}
          </>
        )}

        {/* VIEW 2: REGISTER */}
        {view === 'register' && (
          <form onSubmit={handleRegister} className="space-y-3">
            <p className="rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs leading-relaxed text-sky-900">
              New accounts need approval from dhananjayraj8210@gmail.com before sign-in and document access are enabled.
            </p>
            <div>
              <label className="block text-xs font-bold text-slate-700 uppercase mb-1 flex items-center gap-1.5">
                <UserCheck className="w-3.5 h-3.5 text-[#003B73]" /> Full Name
              </label>
              <input 
                type="text" 
                required
                autoComplete="name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-[#003B73] bg-slate-50 text-slate-900"
                placeholder="e.g. Ratan Tata"
              />
            </div>

            <div>
              <label className="block text-xs font-bold text-slate-700 uppercase mb-1">Email address</label>
              <input 
                type="email" 
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-[#003B73] bg-slate-50 text-slate-900"
                placeholder="you@example.com"
              />
            </div>

            <div>
              <label className="block text-xs font-bold text-slate-700 uppercase mb-1">Password</label>
              <input 
                type="password" 
                required
                autoComplete="new-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-[#003B73] bg-slate-50 text-slate-900"
                placeholder="Create secure password"
              />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-xs font-bold text-slate-700 uppercase mb-1 flex items-center gap-1">
                  <Building2 className="w-3 h-3 text-[#003B73]" /> Business Unit
                </label>
                <select 
                  value={businessUnit}
                  onChange={(e) => setBusinessUnit(e.target.value)}
                  className="w-full px-2 py-2 border border-slate-300 rounded-lg text-xs focus:outline-none bg-slate-50 text-slate-900 font-medium"
                >
                  {businessUnits.map((unit) => <option key={unit} value={unit}>{unit}</option>)}
                </select>
              </div>

              {/* SECURED ROLE SELECTOR: Standard Operational Roles Only */}
              <div>
                <label className="block text-xs font-bold text-slate-700 uppercase mb-1">Role</label>
                <select 
                  value={role}
                  onChange={(e) => setRole(e.target.value)}
                  className="w-full px-2 py-2 border border-slate-300 rounded-lg text-xs focus:outline-none bg-slate-50 text-slate-900 font-medium"
                >
                  <option value="Compliance Officer">Compliance Officer</option>
                  <option value="Procurement Specialist">Procurement Specialist</option>
                  <option value="Legal Analyst">Legal Analyst</option>
                </select>
              </div>
            </div>

            <button 
              type="submit" 
              className="w-full bg-[#002B49] text-white py-2.5 rounded-lg text-sm font-bold hover:bg-[#003B73] transition-colors shadow-md cursor-pointer mt-1"
            >
              Complete Registration
            </button>

            <div className="text-center pt-2">
              <button 
                type="button" 
                onClick={() => { setView('login'); resetMessages(); }}
                className="text-xs text-slate-600 hover:text-[#003B73] flex items-center justify-center gap-1 mx-auto cursor-pointer font-bold"
              >
                <ArrowLeft className="w-3 h-3" /> Back to Sign In
              </button>
            </div>
          </form>
        )}

        {/* VIEW 3: FORGOT PASSWORD */}
        {view === 'forgot' && (
          <form onSubmit={handleForgotPassword} className="space-y-4">
            <p className="text-xs text-slate-500 leading-relaxed">
              Email password recovery is not enabled for this deployment. Contact your administrator or use Google Sign-In.
            </p>

            <div className="text-center pt-2">
              <button 
                type="button" 
                onClick={() => { setView('login'); resetMessages(); }}
                className="text-xs text-slate-600 hover:text-[#003B73] flex items-center justify-center gap-1 mx-auto cursor-pointer font-bold"
              >
                <ArrowLeft className="w-3 h-3" /> Back to Sign In
              </button>
            </div>
          </form>
        )}

          <p className="auth-trust-note">
            <ShieldCheck size={14} />
            Secure access · Activity monitored for compliance
          </p>
        </div>
      </section>
    </main>
  );
};