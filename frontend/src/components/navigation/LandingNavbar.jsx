import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ChevronDown, ExternalLink, Home, Menu, X } from 'lucide-react';
import BrandLogo from '@/components/common/BrandLogo.jsx';
import { LANDING_NAV_ITEMS } from '@/constants/landingData.js';
import './LandingNavbar.css';

export default function LandingNavbar() {
  const [openDropdown, setOpenDropdown] = useState(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [notice, setNotice] = useState('');
  const navRef = useRef(null);

  useEffect(() => {
    function handleOutsideClick(event) {
      if (navRef.current && !navRef.current.contains(event.target)) {
        setOpenDropdown(null);
      }
    }

    function handleKeyDown(event) {
      if (event.key === 'Escape') {
        setOpenDropdown(null);
        setMobileOpen(false);
      }
    }

    document.addEventListener('mousedown', handleOutsideClick);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, []);

  function showUpcomingNotice(label) {
    setNotice(`"${label}" section is planned for a future landing-page command.`);
    setOpenDropdown(null);
    setMobileOpen(false);
  }

  return (
    <header className="landing-nav" ref={navRef}>
      <div className="container landing-nav__inner">
        <a
          href="#home"
          className="landing-nav__brand"
          aria-label="SignalSense AI — Home"
          onClick={() => setNotice('')}
        >
          <BrandLogo />
        </a>

        <nav className="landing-nav__links" aria-label="Primary navigation">
          {LANDING_NAV_ITEMS.map((item) => {
            if (item.type === 'anchor') {
              return (
                <a
                  key={item.id}
                  href={item.href}
                  className="landing-nav__link landing-nav__link--active"
                  aria-current="page"
                  onClick={() => setNotice('')}
                >
                  <Home size={16} aria-hidden="true" />
                  <span>{item.label}</span>
                </a>
              );
            }

            if (item.type === 'dropdown') {
              const isOpen = openDropdown === item.id;
              return (
                <div key={item.id} className="landing-nav__item">
                  <button
                    type="button"
                    className="landing-nav__trigger"
                    aria-expanded={isOpen}
                    aria-haspopup="menu"
                    onClick={() => setOpenDropdown(isOpen ? null : item.id)}
                  >
                    <span>{item.label}</span>
                    <ChevronDown size={15} className="landing-nav__chevron" aria-hidden="true" />
                  </button>

                  {isOpen && (
                    <div className="landing-nav__dropdown" role="menu" aria-label={item.label}>
                      {item.items.map((sub) => {
                        if (!sub.available) {
                          return (
                            <button
                              key={sub.label}
                              type="button"
                              role="menuitem"
                              className="landing-nav__dropdown-item landing-nav__dropdown-item--disabled"
                              style={{ border: 0, background: 'transparent' }}
                              onClick={() => showUpcomingNotice(sub.label)}
                            >
                              <span className="landing-nav__dropdown-title">{sub.label}</span>
                              <span className="landing-nav__dropdown-desc">{sub.description}</span>
                            </button>
                          );
                        }

                        if (sub.external) {
                          return (
                            <a
                              key={sub.label}
                              href={sub.href}
                              target="_blank"
                              rel="noopener noreferrer"
                              role="menuitem"
                              className="landing-nav__dropdown-item"
                              onClick={() => setOpenDropdown(null)}
                            >
                              <span className="landing-nav__dropdown-title">
                                {sub.label}
                                <ExternalLink size={13} aria-hidden="true" />
                              </span>
                              <span className="landing-nav__dropdown-desc">{sub.description}</span>
                            </a>
                          );
                        }

                        return (
                          <a
                            key={sub.label}
                            href={sub.href}
                            role="menuitem"
                            className="landing-nav__dropdown-item"
                            onClick={() => {
                              setOpenDropdown(null);
                              setNotice('');
                            }}
                          >
                            <span className="landing-nav__dropdown-title">{sub.label}</span>
                            <span className="landing-nav__dropdown-desc">{sub.description}</span>
                          </a>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            }

            return (
              <button
                key={item.id}
                type="button"
                className="landing-nav__link landing-nav__link--upcoming"
                title={`${item.label} section coming soon`}
                onClick={() => showUpcomingNotice(item.label)}
              >
                {item.label}
              </button>
            );
          })}
        </nav>

        <div className="landing-nav__actions">
          <Link to="/dashboard" className="btn btn--primary btn--compact landing-nav__cta-desktop">
            <span>Launch Workspace</span>
            <ExternalLink size={15} aria-hidden="true" />
          </Link>

          <button
            type="button"
            className="landing-nav__mobile-toggle"
            aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
            aria-expanded={mobileOpen}
            aria-controls="mobile-nav-panel"
            onClick={() => setMobileOpen((prev) => !prev)}
          >
            {mobileOpen ? <X size={20} /> : <Menu size={20} />}
          </button>
        </div>
      </div>

      {mobileOpen && (
        <div id="mobile-nav-panel" className="landing-nav__mobile-panel">
          <nav aria-label="Mobile navigation">
            <ul className="landing-nav__mobile-list">
              <li>
                <a
                  href="#home"
                  className="landing-nav__link landing-nav__link--active"
                  style={{ width: '100%' }}
                  onClick={() => {
                    setMobileOpen(false);
                    setNotice('');
                  }}
                >
                  <Home size={16} aria-hidden="true" />
                  <span>Home</span>
                </a>
              </li>

              <li className="landing-nav__mobile-group-title">Product</li>
              <li>
                <a
                  href="#problem"
                  className="landing-nav__link"
                  style={{ width: '100%' }}
                  onClick={() => {
                    setMobileOpen(false);
                    setNotice('');
                  }}
                >
                  The Noise Problem
                </a>
              </li>

              <li className="landing-nav__mobile-group-title">Resources</li>
              {LANDING_NAV_ITEMS.find((i) => i.id === 'resources')?.items.map((sub) =>
                sub.available && sub.external ? (
                  <li key={sub.label}>
                    <a
                      href={sub.href}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="landing-nav__link"
                      style={{ width: '100%' }}
                      onClick={() => setMobileOpen(false)}
                    >
                      <span>{sub.label}</span>
                      <ExternalLink size={14} aria-hidden="true" />
                    </a>
                  </li>
                ) : (
                  <li key={sub.label}>
                    <button
                      type="button"
                      className="landing-nav__link landing-nav__link--upcoming"
                      style={{ width: '100%', justifyContent: 'flex-start' }}
                      onClick={() => showUpcomingNotice(sub.label)}
                    >
                      {sub.label}
                    </button>
                  </li>
                )
              )}

              <li className="landing-nav__mobile-group-title">Upcoming Sections</li>
              {LANDING_NAV_ITEMS.filter((i) => i.type === 'upcoming').map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    className="landing-nav__link landing-nav__link--upcoming"
                    style={{ width: '100%', justifyContent: 'flex-start' }}
                    onClick={() => showUpcomingNotice(item.label)}
                  >
                    {item.label}
                  </button>
                </li>
              ))}
            </ul>

            <Link
              to="/dashboard"
              className="btn btn--primary landing-nav__mobile-cta"
              onClick={() => setMobileOpen(false)}
            >
              <span>Launch Workspace</span>
              <ExternalLink size={16} aria-hidden="true" />
            </Link>
          </nav>
        </div>
      )}

      {notice && (
        <div className="landing-nav__notice" role="status" aria-live="polite">
          {notice}
        </div>
      )}
    </header>
  );
}
