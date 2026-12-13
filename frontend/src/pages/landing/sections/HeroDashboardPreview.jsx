import {
  BarChart3,
  ClipboardCheck,
  Coins,
  DollarSign,
  FileText,
  Gauge,
  GitBranch,
  Home,
  Layers,
  PieChart as PieChartIcon,
  Shield,
  Sparkles,
  Target,
} from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import BrandLogo from '@/components/common/BrandLogo.jsx';
import {
  COST_COMPOSITION_SNAPSHOT,
  HERO_KPI_SNAPSHOT,
  HERO_PREVIEW_SIDEBAR,
  LOG_EXPERIMENTS,
} from '@/constants/landingData.js';
import './HeroDashboardPreview.css';

const SIDEBAR_ICONS = {
  home: Home,
  layers: Layers,
  barChart: BarChart3,
  fileText: FileText,
  gitBranch: GitBranch,
  dollar: DollarSign,
  sparkles: Sparkles,
  shield: Shield,
  gauge: Gauge,
  clipboard: ClipboardCheck,
};

const KPI_ICONS = {
  coins: { Icon: Coins, color: '#D97706' },
  target: { Icon: Target, color: '#008C76' },
  pie: { Icon: PieChartIcon, color: '#3B82F6' },
  clipboardCheck: { Icon: ClipboardCheck, color: '#059669' },
};

export default function HeroDashboardPreview() {
  return (
    <div
      className="preview-shell"
      role="region"
      aria-label="SignalSense AI workspace overview demonstration snapshot"
    >
      <aside className="preview-sidebar" aria-hidden="true">
        <div className="preview-sidebar__brand">
          <BrandLogo compact />
        </div>
        <ul className="preview-sidebar__nav">
          {HERO_PREVIEW_SIDEBAR.map((item) => {
            const Icon = SIDEBAR_ICONS[item.icon];
            return (
              <li
                key={item.id}
                className={`preview-sidebar__item${item.active ? ' preview-sidebar__item--active' : ''}`}
              >
                <Icon size={13} strokeWidth={1.9} />
                <span>{item.label}</span>
              </li>
            );
          })}
        </ul>
      </aside>

      <div className="preview-main">
        <div className="preview-header">
          <div>
            <p className="preview-header__title">Workspace Overview</p>
            <p className="preview-header__sub">
              Observability intelligence, cost control and reliability at a glance.
            </p>
          </div>
          <span className="preview-header__badge">Demonstration Snapshot</span>
        </div>

        <div className="preview-kpis">
          {HERO_KPI_SNAPSHOT.map((kpi) => {
            const { Icon, color } = KPI_ICONS[kpi.icon];
            return (
              <div key={kpi.id} className="preview-kpi">
                <span className="preview-kpi__label">
                  <Icon size={12} color={color} aria-hidden="true" />
                  <span>{kpi.label}</span>
                </span>
                <p
                  className={`preview-kpi__value tabular-nums${
                    kpi.tone === 'danger' ? ' preview-kpi__value--danger' : ''
                  }${kpi.tone === 'success' ? ' preview-kpi__value--success' : ''}`}
                >
                  {kpi.value}
                </p>
                {kpi.delta && (
                  <span
                    className={`preview-kpi__delta${
                      kpi.tone === 'warning'
                        ? ' preview-kpi__delta--warning'
                        : ' preview-kpi__delta--success'
                    }`}
                  >
                    {kpi.delta}
                  </span>
                )}
              </div>
            );
          })}
        </div>

        <div className="preview-charts">
          <div className="preview-card">
            <p className="preview-card__title">Log Volume (3 Experiments)</p>
            <div className="preview-card__legend">
              <span className="preview-legend-item">
                <span className="preview-dot" style={{ backgroundColor: '#CBD5E1' }} />
                Before (Baseline)
              </span>
              <span className="preview-legend-item">
                <span className="preview-dot" style={{ backgroundColor: '#008C76' }} />
                After (Optimised)
              </span>
            </div>
            <div className="preview-bar-wrap" aria-label="Before and after log volume bar chart">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={LOG_EXPERIMENTS}
                  margin={{ top: 8, right: 4, left: -24, bottom: 0 }}
                  barGap={3}
                >
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#EDF2F0" />
                  <XAxis
                    dataKey="name"
                    tick={{ fontSize: 10, fill: '#667085' }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    tick={{ fontSize: 10, fill: '#667085' }}
                    axisLine={false}
                    tickLine={false}
                    domain={[0, 260]}
                  />
                  <Tooltip
                    formatter={(val, name) => [
                      `${val} logs`,
                      name === 'totalBefore' ? 'Before (Baseline)' : 'After (Optimised)',
                    ]}
                    contentStyle={{
                      fontSize: '11px',
                      borderRadius: '8px',
                      border: '1px solid #E4E9E7',
                      boxShadow: '0 4px 12px rgba(16,24,40,0.08)',
                    }}
                  />
                  <Bar dataKey="totalBefore" fill="#CBD5E1" radius={[4, 4, 0, 0]} maxBarSize={22} />
                  <Bar dataKey="totalAfter" fill="#008C76" radius={[4, 4, 0, 0]} maxBarSize={22} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="preview-card">
            <p className="preview-card__title">Est. Cost Composition</p>
            <div className="preview-donut-row">
              <div className="preview-donut-wrap" aria-label="Estimated monthly cost breakdown chart">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={COST_COMPOSITION_SNAPSHOT}
                      dataKey="value"
                      nameKey="name"
                      cx="50%"
                      cy="50%"
                      innerRadius={27}
                      outerRadius={41}
                      strokeWidth={2}
                      stroke="#FFFFFF"
                    >
                      {COST_COMPOSITION_SNAPSHOT.map((entry) => (
                        <Cell key={entry.name} fill={entry.color} />
                      ))}
                    </Pie>
                    <Tooltip
                      formatter={(val) => [`$${Number(val).toFixed(2)}/mo`, 'Est. Cost']}
                      contentStyle={{
                        fontSize: '11px',
                        borderRadius: '8px',
                        border: '1px solid #E4E9E7',
                      }}
                    />
                  </PieChart>
                </ResponsiveContainer>
                <div className="preview-donut-center">
                  <strong className="tabular-nums">$239.91</strong>
                  <span>Est. / mo</span>
                </div>
              </div>

              <div className="preview-donut-legend">
                {COST_COMPOSITION_SNAPSHOT.map((item) => (
                  <div key={item.name} className="preview-donut-legend-row">
                    <span className="preview-legend-item">
                      <span className="preview-dot" style={{ backgroundColor: item.color }} />
                      {item.name}
                    </span>
                    <strong className="tabular-nums">{item.pct}</strong>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>

        <p className="preview-footnote">
          Historical illustrative snapshot (not live data). Log counts reflect 3 synthetic
          experiments.
        </p>
      </div>
    </div>
  );
}
