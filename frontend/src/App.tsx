import React from 'react';
import { BrowserRouter, Routes, Route, Navigate, Outlet, useLocation } from 'react-router-dom';
import { AppProvider, useApp } from './context/AppContext';
import { Layout } from './components/Layout';
import { LandingPage } from './pages/LandingPage';
import { AuthPage } from './pages/AuthPage';
import { OnboardingPage } from './pages/OnboardingPage';
import { DashboardPage } from './pages/DashboardPage';
import { LearnPage } from './pages/LearnPage';
import { StrategiesPage } from './pages/StrategiesPage';
import { RadarPage } from './pages/RadarPage';
import { PlannerPage } from './pages/PlannerPage';
import { ExpressionPage } from './pages/ExpressionPage';
import { GrowthPage } from './pages/GrowthPage';
import { AnalyticsPage } from './pages/AnalyticsPage';
import { CoachStudioPage } from './pages/CoachStudioPage';
import { SettingsPage } from './pages/SettingsPage';
import { StudyVaultPage } from './pages/StudyVaultPage';

const RequireAuth: React.FC = () => {
  const { isAuthenticated, authLoading } = useApp();
  const location = useLocation();

  if (authLoading) {
    return (
      <div className="min-h-[60vh] flex items-center justify-center">
        <div className="glass-card rounded-2xl px-6 py-4 text-xs font-semibold text-[#786866] dark:text-[#aa9896]">
          Verifying your Limitless session...
        </div>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/auth" state={{ from: location }} replace />;
  }

  return <Outlet />;
};

export function App() {
  return (
    <BrowserRouter>
      <AppProvider>
        <Routes>
          <Route path="/" element={<Layout />}>
            <Route index element={<LandingPage />} />
            <Route path="auth" element={<AuthPage />} />
            <Route element={<RequireAuth />}>
              <Route path="onboarding" element={<OnboardingPage />} />
              <Route path="dashboard" element={<DashboardPage />} />
              <Route path="coach" element={<CoachStudioPage />} />
              <Route path="vault" element={<StudyVaultPage />} />
              <Route path="learn" element={<LearnPage />} />
              <Route path="strategies" element={<StrategiesPage />} />
              <Route path="radar" element={<RadarPage />} />
              <Route path="planner" element={<PlannerPage />} />
              <Route path="expression" element={<ExpressionPage />} />
              <Route path="growth" element={<GrowthPage />} />
              <Route path="analytics" element={<AnalyticsPage />} />
              <Route path="settings" element={<SettingsPage />} />
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </AppProvider>
    </BrowserRouter>
  );
}

export default App;
