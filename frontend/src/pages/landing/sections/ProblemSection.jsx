import { PROBLEM_ITEMS } from '@/constants/landingData.js';
import ProblemItem from './ProblemItem.jsx';
import TelemetryComparison from './TelemetryComparison.jsx';
import './ProblemSection.css';

export default function ProblemSection() {
  return (
    <section id="problem" className="problem-section" aria-labelledby="problem-heading">
      <div className="container problem-section__grid">
        <div className="problem-section__copy">
          <span className="eyebrow-badge eyebrow-badge--upper">
            The Observability Noise Problem
          </span>

          <h2 id="problem-heading" className="problem-section__title">
            Modern Systems Generate
            <br />
            More Telemetry Than You
            <br />
            <span className="text-primary-accent">Actually Need.</span>
          </h2>

          <p className="problem-section__description">
            High-cardinality metrics, repetitive logs and low-value traces increase storage and
            processing costs, make it harder to identify real issues and obscure the signals that
            truly matter.
          </p>

          <div className="problem-section__items">
            {PROBLEM_ITEMS.map((item) => (
              <ProblemItem key={item.id} {...item} />
            ))}
          </div>
        </div>

        <TelemetryComparison />
      </div>
    </section>
  );
}
