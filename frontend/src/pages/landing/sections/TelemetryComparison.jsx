import { ArrowRight, Layers } from 'lucide-react';
import { MEASURED_LOG_COMPARISON } from '@/constants/landingData.js';
import './TelemetryComparison.css';

function ComparisonCard({ data, variant }) {
  return (
    <article
      className={`comp-card comp-card--${variant}`}
      aria-label={`${data.badge}: ${data.total} ${data.unit}`}
    >
      <span className={`comp-card__pill comp-card__pill--${variant}`}>{data.badge}</span>

      <div className="comp-card__metric">
        <p className="comp-card__number tabular-nums">{data.total}</p>
        <p className="comp-card__unit">{data.unit}</p>
      </div>

      <div className="comp-card__rows">
        {data.rows.map((row) => (
          <div key={row.label} className="comp-card__row">
            <div className="comp-card__row-head">
              <span className="comp-card__row-label">
                <span className={`comp-card__dot comp-card__dot--${row.tone}`} aria-hidden="true" />
                <span>{row.label}</span>
              </span>
              <span className="comp-card__row-val tabular-nums">{row.value}</span>
            </div>
            <div
              className="comp-card__track"
              role="progressbar"
              aria-label={row.label}
              aria-valuenow={row.value}
              aria-valuemin={0}
              aria-valuemax={647}
            >
              <div
                className={`comp-card__bar comp-card__bar--${row.tone}`}
                style={{ width: `${Math.max(0, Math.min(100, (row.value / 647) * 100))}%` }}
              />
            </div>
          </div>
        ))}
      </div>
    </article>
  );
}

export default function TelemetryComparison() {
  const { title, subtitle, before, after, highlights, disclaimer } = MEASURED_LOG_COMPARISON;

  return (
    <div className="telemetry-comp">
      <div className="telemetry-comp__header">
        <h3 className="telemetry-comp__title">{title}</h3>
        <span className="telemetry-comp__subtitle">{subtitle}</span>
      </div>

      <div className="telemetry-comp__cards">
        <ComparisonCard data={before} variant="before" />
        <span className="telemetry-comp__arrow" aria-hidden="true">
          <ArrowRight size={18} strokeWidth={2.2} />
        </span>
        <ComparisonCard data={after} variant="after" />
      </div>

      <div className="telemetry-comp__highlights">
        {highlights.map((item) => (
          <div key={item.label} className="comp-highlight">
            <span className="comp-highlight__value tabular-nums">{item.value}</span>
            <span className="comp-highlight__label">{item.label}</span>
          </div>
        ))}
      </div>

      <p className="telemetry-comp__disclaimer">{disclaimer}</p>

      <div className="insight-panel">
        <span className="insight-panel__icon" aria-hidden="true">
          <Layers size={30} strokeWidth={1.9} />
        </span>
        <div className="insight-panel__content">
          <h4 className="insight-panel__title">A Smarter Observability Approach</h4>
          <p className="insight-panel__desc">
            Keep the telemetry that drives reliability, remove eligible noise and control costs
            through evidence-backed, incident-aware optimisation.
          </p>
        </div>
      </div>
    </div>
  );
}
