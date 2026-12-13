import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import DashboardPage from '@/pages/dashboard/DashboardPage.jsx';
import LandingPage from '@/pages/landing/LandingPage.jsx';

export default function AppRoutes() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/dashboard" element={<DashboardPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
