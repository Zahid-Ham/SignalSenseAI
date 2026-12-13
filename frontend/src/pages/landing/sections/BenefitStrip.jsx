import { BarChart3, Layers, ShieldCheck, Zap } from 'lucide-react';
import { BENEFIT_STRIP_ITEMS } from '@/constants/landingData.js';
import './BenefitStrip.css';

const BENEFIT_ICONS = {
  layers: Layers,
  shieldCheck: ShieldCheck,
  barChart3: BarChart3,
  zap: Zap,
};

export default function BenefitStrip() {
  return (
    <section className="benefit-strip" aria-label="Core platform benefits">
      <div className="container">
        <div className="benefit-strip__surface">
          {BENEFIT_STRIP_ITEMS.map((item) => {
            const Icon = BENEFIT_ICONS[item.icon];
            return (
              <div key={item.id} className="benefit-strip__item">
                <span className="benefit-strip__icon" aria-hidden="true">
                  <Icon size={20} strokeWidth={2} />
                </span>
                <div>
                  <h2 className="benefit-strip__title">{item.title}</h2>
                  <p className="benefit-strip__desc">{item.description}</p>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
