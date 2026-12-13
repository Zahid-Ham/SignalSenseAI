import { BarChart3, Play } from 'lucide-react';
import { GRAFANA_BASE_URL } from '@/constants/landingData.js';
import HeroDashboardPreview from './HeroDashboardPreview.jsx';
import './HeroSection.css';

export default function HeroSection() {
  return (
    <section id="home" className="hero-section" aria-labelledby="hero-heading">
      <div className="container hero-section__grid">
        <div className="hero-section__copy">
          <span className="eyebrow-badge">AI-Powered Observability</span>

          <h1 id="hero-heading" className="hero-section__title">
            Collect Less Noise.
            <br />
            Preserve More
            <br />
            <span className="text-primary-accent">Intelligence.</span>
          </h1>

          <p className="hero-section__description">
            Turn your observability data into actionable intelligence — detect telemetry waste,
            protect critical diagnostics, control costs and keep your services reliable with
            evidence-backed optimisation.
          </p>

          <div className="hero-section__ctas">
            <a href="#problem" className="btn btn--primary">
              <Play size={15} fill="currentColor" aria-hidden="true" />
              <span>Explore the Platform</span>
            </a>

            <a
              href={GRAFANA_BASE_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="btn btn--secondary"
            >
              <BarChart3 size={16} aria-hidden="true" />
              <span>View Live Dashboards</span>
            </a>
          </div>
        </div>

        <div className="hero-section__preview-wrap">
          <HeroDashboardPreview />
        </div>
      </div>
    </section>
  );
}
