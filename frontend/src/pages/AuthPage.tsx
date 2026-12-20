import React, { useId, useRef, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { ArrowRight, Eye, EyeOff, Lock, Mail, ShieldCheck, Sparkles, User } from 'lucide-react';
import { useApp } from '../context/AppContext';

export const AuthPage: React.FC = () => {
  const { isAuthenticated, login, register, demoLogin, showToast } = useApp();
  const navigate = useNavigate();
  const location = useLocation();
  const fromPath = (location.state as { from?: { pathname?: string } } | null)?.from?.pathname || '/dashboard';

  const [mode, setMode] = useState<'signin' | 'signup'>('signin');
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [demoLoading, setDemoLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<{ fullName?: string; email?: string; password?: string }>({});

  const nameId = useId();
  const emailId = useId();
  const passwordId = useId();
  const passwordHelpId = useId();
  const nameRef = useRef<HTMLInputElement>(null);
  const emailRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);

  if (isAuthenticated) {
    return <Navigate to={fromPath} replace />;
  }

  const validateFields = (): boolean => {
    const nextErrors: { fullName?: string; email?: string; password?: string } = {};
    if (mode === 'signup' && fullName.trim().length < 2) {
      nextErrors.fullName = 'Please enter your full name (at least 2 characters).';
    }
    if (!email.trim() || !email.includes('@')) {
      nextErrors.email = 'Please enter a valid email address.';
    }
    if (password.length < 8) {
      nextErrors.password = 'Password must be at least 8 characters long.';
    }
    setFieldErrors(nextErrors);

    if (nextErrors.fullName) {
      nameRef.current?.focus();
    } else if (nextErrors.email) {
      emailRef.current?.focus();
    } else if (nextErrors.password) {
      passwordRef.current?.focus();
    }
    return Object.keys(nextErrors).length === 0;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMessage(null);
    if (!validateFields()) return;

    setSubmitting(true);
    try {
      if (mode === 'signin') {
        await login(email, password);
        showToast('Signed in! Welcome back to Limitless.', 'success');
        navigate(fromPath, { replace: true });
      } else {
        await register(email, password, fullName);
        showToast('Account created! Let us calibrate your learning journey.', 'success');
        navigate('/onboarding', { replace: true });
      }
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Authentication failed. Please try again.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleDemoEntry = async () => {
    setErrorMessage(null);
    setDemoLoading(true);
    try {
      await demoLogin();
      showToast('Entered instant isolated demo workspace!', 'success');
      navigate('/dashboard', { replace: true });
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Demo sign-in failed.');
    } finally {
      setDemoLoading(false);
    }
  };

  return (
    <div className="min-h-[calc(100vh-5rem)] flex items-center justify-center py-8 px-4">
      <div className="w-full max-w-md glass-card rounded-3xl p-6 sm:p-8 border border-beige-200/90 dark:border-brand-900/50 shadow-xl space-y-6">
        <div className="text-center space-y-2">
          <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold bg-brand-50 dark:bg-brand-950/60 text-brand-700 dark:text-brand-300 border border-brand-200 dark:border-brand-900">
            <Sparkles className="w-3.5 h-3.5" />
            <span>Multi-User JWT Workspace</span>
          </div>
          <h1 className="font-display font-extrabold text-2xl text-[#2e2322] dark:text-[#f7ede6]">
            {mode === 'signin' ? 'Sign In to Limitless' : 'Create Your Account'}
          </h1>
          <p className="text-xs text-[#786866] dark:text-[#aa9896]">
            Your diagnostics, DKT mastery state, RAG notes, and study tasks stay isolated to your personal account.
          </p>
        </div>

        {/* Mode Toggle */}
        <div className="grid grid-cols-2 gap-2 p-1 rounded-2xl bg-beige-100 dark:bg-[#2b2120] border border-beige-200 dark:border-brand-900/40">
          <button
            type="button"
            onClick={() => {
              setMode('signin');
              setErrorMessage(null);
              setFieldErrors({});
            }}
            className={`py-2 rounded-xl text-xs font-bold transition-all ${
              mode === 'signin'
                ? 'bg-white dark:bg-[#3a2d2b] text-brand-700 dark:text-brand-200 shadow-sm'
                : 'text-[#786866] dark:text-[#aa9896] hover:text-[#2e2322]'
            }`}
          >
            Sign In
          </button>
          <button
            type="button"
            onClick={() => {
              setMode('signup');
              setErrorMessage(null);
              setFieldErrors({});
            }}
            className={`py-2 rounded-xl text-xs font-bold transition-all ${
              mode === 'signup'
                ? 'bg-white dark:bg-[#3a2d2b] text-brand-700 dark:text-brand-200 shadow-sm'
                : 'text-[#786866] dark:text-[#aa9896] hover:text-[#2e2322]'
            }`}
          >
            Create Account
          </button>
        </div>

        {errorMessage && (
          <div
            role="alert"
            aria-live="polite"
            className="p-3 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-300 dark:border-rose-800 text-xs text-rose-700 dark:text-rose-200 font-medium"
          >
            {errorMessage}
          </div>
        )}

        <form onSubmit={handleSubmit} noValidate className="space-y-4">
          {mode === 'signup' && (
            <div className="space-y-1.5">
              <label
                htmlFor={nameId}
                className="block text-xs font-semibold text-[#2e2322] dark:text-[#f7ede6]"
              >
                Full Name <span aria-hidden="true" className="text-brand-600">*</span>
              </label>
              <div className="relative">
                <User className="w-4 h-4 text-[#8c7a77] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  ref={nameRef}
                  id={nameId}
                  name="full_name"
                  type="text"
                  autoComplete="name"
                  enterKeyHint="next"
                  required
                  value={fullName}
                  onChange={(e) => {
                    setFullName(e.target.value);
                    if (fieldErrors.fullName) setFieldErrors((p) => ({ ...p, fullName: undefined }));
                  }}
                  aria-invalid={Boolean(fieldErrors.fullName)}
                  aria-describedby={fieldErrors.fullName ? `${nameId}-err` : undefined}
                  placeholder="Priya Sharma"
                  className="w-full pl-10 pr-3.5 py-2.5 rounded-xl border border-beige-300 dark:border-brand-900/60 bg-white dark:bg-[#241d1d] text-sm text-[#2e2322] dark:text-[#f7ede6] outline-none focus:ring-2 focus:ring-brand-500"
                />
              </div>
              {fieldErrors.fullName && (
                <p id={`${nameId}-err`} className="text-[11px] text-rose-600 dark:text-rose-300">
                  {fieldErrors.fullName}
                </p>
              )}
            </div>
          )}

          <div className="space-y-1.5">
            <label
              htmlFor={emailId}
              className="block text-xs font-semibold text-[#2e2322] dark:text-[#f7ede6]"
            >
              Email Address <span aria-hidden="true" className="text-brand-600">*</span>
            </label>
            <div className="relative">
              <Mail className="w-4 h-4 text-[#8c7a77] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                ref={emailRef}
                id={emailId}
                name="email"
                type="email"
                autoComplete="username"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                enterKeyHint="next"
                required
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (fieldErrors.email) setFieldErrors((p) => ({ ...p, email: undefined }));
                }}
                aria-invalid={Boolean(fieldErrors.email)}
                aria-describedby={fieldErrors.email ? `${emailId}-err` : undefined}
                placeholder="student@university.edu"
                className="w-full pl-10 pr-3.5 py-2.5 rounded-xl border border-beige-300 dark:border-brand-900/60 bg-white dark:bg-[#241d1d] text-sm text-[#2e2322] dark:text-[#f7ede6] outline-none focus:ring-2 focus:ring-brand-500"
              />
            </div>
            {fieldErrors.email && (
              <p id={`${emailId}-err`} className="text-[11px] text-rose-600 dark:text-rose-300">
                {fieldErrors.email}
              </p>
            )}
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor={passwordId}
              className="block text-xs font-semibold text-[#2e2322] dark:text-[#f7ede6]"
            >
              Password <span aria-hidden="true" className="text-brand-600">*</span>
            </label>
            <div className="relative">
              <Lock className="w-4 h-4 text-[#8c7a77] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                ref={passwordRef}
                id={passwordId}
                name="password"
                type={showPassword ? 'text' : 'password'}
                autoComplete={mode === 'signin' ? 'current-password' : 'new-password'}
                enterKeyHint="done"
                minLength={8}
                required
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (fieldErrors.password) setFieldErrors((p) => ({ ...p, password: undefined }));
                }}
                aria-invalid={Boolean(fieldErrors.password)}
                aria-describedby={`${passwordHelpId}${fieldErrors.password ? ` ${passwordId}-err` : ''}`}
                placeholder="At least 8 characters"
                className="w-full pl-10 pr-11 py-2.5 rounded-xl border border-beige-300 dark:border-brand-900/60 bg-white dark:bg-[#241d1d] text-sm text-[#2e2322] dark:text-[#f7ede6] outline-none focus:ring-2 focus:ring-brand-500"
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 p-1.5 rounded-lg text-[#786866] hover:text-[#2e2322] dark:hover:text-[#f7ede6]"
              >
                {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
            <p id={passwordHelpId} className="text-[11px] text-[#786866] dark:text-[#aa9896]">
              Minimum 8 characters. Protected with salted bcrypt + JWT.
            </p>
            {fieldErrors.password && (
              <p id={`${passwordId}-err`} className="text-[11px] text-rose-600 dark:text-rose-300">
                {fieldErrors.password}
              </p>
            )}
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full inline-flex items-center justify-center gap-2 py-2.5 px-4 rounded-xl text-sm font-bold text-white bg-gradient-to-r from-brand-600 to-electric-600 hover:from-brand-500 hover:to-electric-500 shadow-md shadow-brand-500/20 disabled:opacity-60 transition-all"
          >
            <span>
              {submitting
                ? 'Please wait...'
                : mode === 'signin'
                  ? 'Sign In'
                  : 'Create Account'}
            </span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </form>

        <div className="relative flex py-1 items-center">
          <div className="flex-grow border-t border-beige-200 dark:border-brand-900/50" />
          <span className="shrink mx-3 text-[11px] font-medium text-[#786866] dark:text-[#aa9896]">
            Or evaluate immediately
          </span>
          <div className="flex-grow border-t border-beige-200 dark:border-brand-900/50" />
        </div>

        <button
          type="button"
          onClick={handleDemoEntry}
          disabled={demoLoading}
          className="w-full inline-flex items-center justify-center gap-2 py-2.5 px-4 rounded-xl text-xs font-bold text-brand-800 dark:text-brand-200 bg-beige-100 dark:bg-[#2b2120] border border-brand-300/70 dark:border-brand-800 hover:bg-brand-50 dark:hover:bg-brand-950/50 transition-all disabled:opacity-60"
        >
          <ShieldCheck className="w-4 h-4 text-brand-600 dark:text-brand-400" />
          <span>{demoLoading ? 'Preparing Isolated Demo...' : '1-Click Demo Entry'}</span>
        </button>
      </div>
    </div>
  );
};
