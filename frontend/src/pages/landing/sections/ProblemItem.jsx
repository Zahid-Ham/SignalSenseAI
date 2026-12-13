import { AlertTriangle, Clock, Database } from 'lucide-react';

const ICONS = {
  database: Database,
  alertTriangle: AlertTriangle,
  clock: Clock,
};

export default function ProblemItem({ title, description, icon, tone }) {
  const Icon = ICONS[icon] || AlertTriangle;
  return (
    <div className="problem-item">
      <span className={`problem-item__icon problem-item__icon--${tone}`} aria-hidden="true">
        <Icon size={20} strokeWidth={1.9} />
      </span>
      <div>
        <h3 className="problem-item__title">{title}</h3>
        <p className="problem-item__desc">{description}</p>
      </div>
    </div>
  );
}
