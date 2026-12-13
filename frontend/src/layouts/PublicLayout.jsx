import LandingNavbar from '@/components/navigation/LandingNavbar.jsx';

export default function PublicLayout({ children }) {
  return (
    <div className="public-page">
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>
      <LandingNavbar />
      <main id="main-content" className="public-page__main">
        {children}
      </main>
    </div>
  );
}
