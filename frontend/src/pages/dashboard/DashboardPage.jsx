import { Link } from 'react-router-dom';
import { ArrowLeft, ExternalLink } from 'lucide-react';
import { GRAFANA_BASE_URL } from '@/constants/landingData.js';
import PublicLayout from '@/layouts/PublicLayout.jsx';

export default function DashboardPage() {
  return (
    <PublicLayout>
      <section className="container" style={{ paddingBlock: '5rem', maxWidth: '680px' }}>
        <span className="eyebrow-badge">Workspace Coming Soon</span>
        <h1
          style={{
            marginTop: '1rem',
            fontSize: 'clamp(1.75rem, 3vw, 2.5rem)',
            fontWeight: 800,
            letterSpacing: '-0.025em',
            color: 'var(--color-text-primary)',
          }}
        >
          SignalSense AI Workspace
        </h1>
        <p
          style={{
            marginTop: '0.85rem',
            color: 'var(--color-text-secondary)',
            lineHeight: 1.6,
          }}
        >
          This is a temporary placeholder route for Frontend Command 01. The interactive workspace
          screens will be implemented in upcoming frontend commands. All 17 backend phases and the
          six provisioned Grafana dashboards are already live and available.
        </p>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.75rem', marginTop: '1.75rem' }}>
          <Link to="/" className="btn btn--primary">
            <ArrowLeft size={16} aria-hidden="true" />
            <span>Back to Landing Page</span>
          </Link>
          <a
            href={GRAFANA_BASE_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="btn btn--secondary"
          >
            <span>Open Grafana Dashboards</span>
            <ExternalLink size={15} aria-hidden="true" />
          </a>
        </div>
      </section>
    </PublicLayout>
  );
}
