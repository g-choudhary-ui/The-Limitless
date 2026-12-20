import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { AuthUser, UserProfile } from '../types';
import { api, getStoredToken, setStoredToken, setUnauthorizedHandler } from '../services/api';

const DEMO_CREDS_KEY = 'limitless_demo_creds';

interface AppContextType {
  token: string | null;
  user: AuthUser | null;
  isAuthenticated: boolean;
  authLoading: boolean;
  profile: UserProfile | null;
  refreshProfile: () => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, fullName: string) => Promise<void>;
  demoLogin: () => Promise<void>;
  logout: () => void;
  theme: 'light' | 'dark';
  toggleTheme: () => void;
  apiStatus: { status: string; api_key_configured: boolean; mode: string } | null;
  toast: { message: string; type: 'success' | 'info' | 'warning' } | null;
  showToast: (message: string, type?: 'success' | 'info' | 'warning') => void;
  activeStage: number;
  setActiveStage: (stage: number) => void;
}

const AppContext = createContext<AppContextType | undefined>(undefined);

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [token, setToken] = useState<string | null>(() => getStoredToken());
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authLoading, setAuthLoading] = useState<boolean>(() => Boolean(getStoredToken()));
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [theme, setTheme] = useState<'light' | 'dark'>('light');
  const [apiStatus, setApiStatus] = useState<{ status: string; api_key_configured: boolean; mode: string } | null>(null);
  const [toast, setToast] = useState<{ message: string; type: 'success' | 'info' | 'warning' } | null>(null);
  const [activeStage, setActiveStage] = useState<number>(1);

  useEffect(() => {
    const savedTheme = localStorage.getItem('limitless_theme') as 'light' | 'dark' | null;
    if (savedTheme) {
      setTheme(savedTheme);
      document.documentElement.classList.toggle('dark', savedTheme === 'dark');
    } else if (window.matchMedia('(prefers-color-scheme: dark)').matches) {
      setTheme('dark');
      document.documentElement.classList.add('dark');
    }
  }, []);

  const toggleTheme = () => {
    const nextTheme = theme === 'light' ? 'dark' : 'light';
    setTheme(nextTheme);
    localStorage.setItem('limitless_theme', nextTheme);
    document.documentElement.classList.toggle('dark', nextTheme === 'dark');
  };

  const showToast = useCallback(
    (message: string, type: 'success' | 'info' | 'warning' = 'info') => {
      setToast({ message, type });
      setTimeout(() => {
        setToast(null);
      }, 4000);
    },
    []
  );

  const logout = useCallback(() => {
    setStoredToken(null);
    setToken(null);
    setUser(null);
    setProfile(null);
    setActiveStage(1);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      logout();
      showToast('Session expired or unauthorized. Please sign in again.', 'warning');
    });
    return () => setUnauthorizedHandler(null);
  }, [logout, showToast]);

  const refreshProfile = useCallback(async () => {
    if (!getStoredToken()) return;
    try {
      const [meData, profData] = await Promise.all([api.getMe(), api.getProfile()]);
      setUser(meData);
      setProfile(profData);
      setActiveStage(profData.current_cycle_stage || 1);
    } catch (err) {
      console.warn('Could not load authenticated profile:', err);
    }
  }, []);

  useEffect(() => {
    api
      .getHealth()
      .then((res) => setApiStatus(res))
      .catch(() =>
        setApiStatus({
          status: 'offline',
          api_key_configured: false,
          mode: 'deterministic_demo',
        })
      );

    const existingToken = getStoredToken();
    if (!existingToken) {
      setAuthLoading(false);
      return;
    }

    Promise.all([api.getMe(), api.getProfile()])
      .then(([meData, profData]) => {
        setUser(meData);
        setProfile(profData);
        setActiveStage(profData.current_cycle_stage || 1);
      })
      .catch(() => {
        setStoredToken(null);
        setToken(null);
        setUser(null);
        setProfile(null);
      })
      .finally(() => {
        setAuthLoading(false);
      });
  }, []);

  const login = async (email: string, password: string) => {
    const tokenRes = await api.login({ email: email.trim(), password });
    setStoredToken(tokenRes.access_token);
    setToken(tokenRes.access_token);
    const [meData, profData] = await Promise.all([api.getMe(), api.getProfile()]);
    setUser(meData);
    setProfile(profData);
    setActiveStage(profData.current_cycle_stage || 1);
  };

  const register = async (email: string, password: string, fullName: string) => {
    await api.register({
      email: email.trim(),
      password,
      full_name: fullName.trim(),
    });
    await login(email.trim(), password);
  };

  const demoLogin = async () => {
    const savedRaw = localStorage.getItem(DEMO_CREDS_KEY);
    if (savedRaw) {
      try {
        const parsed = JSON.parse(savedRaw) as { email?: string; password?: string };
        if (parsed.email && parsed.password) {
          await login(parsed.email, parsed.password);
          return;
        }
      } catch {
        localStorage.removeItem(DEMO_CREDS_KEY);
      }
    }

    const email = `demo_${Date.now()}@limitless.local`;
    const password = 'DemoLimitless2026!';
    await register(email, password, 'Demo Learner');
    localStorage.setItem(DEMO_CREDS_KEY, JSON.stringify({ email, password }));
  };

  return (
    <AppContext.Provider
      value={{
        token,
        user,
        isAuthenticated: Boolean(token && user),
        authLoading,
        profile,
        refreshProfile,
        login,
        register,
        demoLogin,
        logout,
        theme,
        toggleTheme,
        apiStatus,
        toast,
        showToast,
        activeStage,
        setActiveStage,
      }}
    >
      {children}
    </AppContext.Provider>
  );
};

export const useApp = () => {
  const context = useContext(AppContext);
  if (!context) {
    throw new Error('useApp must be used within an AppProvider');
  }
  return context;
};
