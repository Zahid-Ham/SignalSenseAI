/**
 * Central verified historical demonstration snapshot for the public landing page.
 *
 * Provenance:
 * - Financial KPIs & signal cost breakdown: persisted SignalSense AI SQLite snapshot
 *   read via GET /metrics during Command 16/17 verification (illustrative USD pricing model).
 * - Before/after log counts: three comparable bounded synthetic `log_overload` evaluations
 *   persisted in Command 15 (`seeds=1511, 1512, 1513`).
 * - Trace tail sampling remains deferred / non-deployable; metric cardinality removal
 *   remains projected only and is not represented as deployed savings.
 */

export const GRAFANA_BASE_URL =
  import.meta.env.VITE_GRAFANA_URL?.replace(/\/$/, '') || 'http://localhost:3000';

export const LANDING_NAV_ITEMS = [
  { id: 'home', label: 'Home', href: '#home', type: 'anchor' },
  {
    id: 'product',
    label: 'Product',
    type: 'dropdown',
    items: [
      {
        label: 'The Noise Problem',
        description: 'Measured synthetic log-overload comparison',
        href: '#problem',
        available: true,
      },
      {
        label: 'Waste Detection',
        description: 'Multi-signal waste analysis (coming soon)',
        available: false,
      },
      {
        label: 'Incident-Aware Governor',
        description: 'Automatic diagnostic restoration (coming soon)',
        available: false,
      },
    ],
  },
  { id: 'how-it-works', label: 'How It Works', type: 'upcoming' },
  { id: 'results', label: 'Results', type: 'upcoming' },
  { id: 'integrations', label: 'Integrations', type: 'upcoming' },
  {
    id: 'resources',
    label: 'Resources',
    type: 'dropdown',
    items: [
      {
        label: 'Live Grafana Dashboards',
        description: 'Open provisioned observability dashboards',
        href: GRAFANA_BASE_URL,
        external: true,
        available: true,
      },
      {
        label: 'API Documentation',
        description: 'FastAPI OpenAPI docs on local backend',
        href: 'http://127.0.0.1:8000/docs',
        external: true,
        available: true,
      },
      {
        label: 'Evaluation Methodology',
        description: 'Section coming in a future release',
        available: false,
      },
    ],
  },
];

export const HERO_PREVIEW_SIDEBAR = [
  { id: 'overview', label: 'Overview', icon: 'home', active: true },
  { id: 'services', label: 'Services', icon: 'layers' },
  { id: 'metrics', label: 'Metrics & Cardinality', icon: 'barChart' },
  { id: 'logs', label: 'Logs & Waste', icon: 'fileText' },
  { id: 'traces', label: 'Traces', icon: 'gitBranch' },
  { id: 'costs', label: 'Cost Intelligence', icon: 'dollar' },
  { id: 'recommendations', label: 'Recommendations', icon: 'sparkles' },
  { id: 'policies', label: 'Policies', icon: 'shield' },
  { id: 'governor', label: 'Governor', icon: 'gauge' },
  { id: 'evaluations', label: 'Evaluations', icon: 'clipboard' },
];

export const HERO_KPI_SNAPSHOT = [
  {
    id: 'monthly-cost',
    label: 'Monthly Cost (Est.)',
    value: '$239.91',
    delta: '+19.95% vs budget',
    tone: 'warning',
    icon: 'coins',
  },
  {
    id: 'budget',
    label: 'Monthly Budget',
    value: '$200.00',
    tone: 'neutral',
    icon: 'target',
  },
  {
    id: 'utilisation',
    label: 'Budget Utilisation',
    value: '119.95%',
    tone: 'danger',
    icon: 'pie',
  },
  {
    id: 'evaluations',
    label: 'Completed Evaluations',
    value: '6',
    delta: 'Persisted runs',
    tone: 'success',
    icon: 'clipboardCheck',
  },
];

export const LOG_EXPERIMENTS = [
  {
    name: 'Exp 1',
    seed: 1511,
    noiseBefore: 90,
    noiseAfter: 0,
    protectedBefore: 105,
    protectedAfter: 105,
    totalBefore: 195,
    totalAfter: 105,
  },
  {
    name: 'Exp 2',
    seed: 1512,
    noiseBefore: 110,
    noiseAfter: 0,
    protectedBefore: 120,
    protectedAfter: 120,
    totalBefore: 230,
    totalAfter: 120,
  },
  {
    name: 'Exp 3',
    seed: 1513,
    noiseBefore: 105,
    noiseAfter: 0,
    protectedBefore: 117,
    protectedAfter: 117,
    totalBefore: 222,
    totalAfter: 117,
  },
];

/**
 * Historical illustrative monthly cost breakdown (USD) from persisted backend snapshot.
 * Total = $239.91 ($230.844 + $8.3913 + $0.6741 = $239.9094).
 */
export const COST_COMPOSITION_SNAPSHOT = [
  { name: 'Metrics', value: 230.84, pct: '96.2%', color: '#008C76' },
  { name: 'Traces', value: 8.39, pct: '3.5%', color: '#8B5CF6' },
  { name: 'Logs', value: 0.67, pct: '0.3%', color: '#3B82F6' },
];

export const BENEFIT_STRIP_ITEMS = [
  {
    id: 'reduce-waste',
    title: 'Reduce Waste',
    description: 'Identify and remove eligible low-value telemetry.',
    icon: 'layers',
  },
  {
    id: 'protect-diagnostics',
    title: 'Protect Diagnostics',
    description: 'Preserve important business and failure signals.',
    icon: 'shieldCheck',
  },
  {
    id: 'control-costs',
    title: 'Control Costs',
    description: 'Understand usage and estimated savings.',
    icon: 'barChart3',
  },
  {
    id: 'stay-reliable',
    title: 'Stay Reliable',
    description: 'Restore diagnostic visibility during incidents.',
    icon: 'zap',
  },
];

export const PROBLEM_ITEMS = [
  {
    id: 'rising-costs',
    title: 'Rising Operational Costs',
    description: 'Paying to collect, store and process low-value telemetry.',
    icon: 'database',
    tone: 'red',
  },
  {
    id: 'signal-overload',
    title: 'Signal Overload',
    description: 'Critical issues can become buried in unnecessary noise.',
    icon: 'alertTriangle',
    tone: 'amber',
  },
  {
    id: 'reduced-response-speed',
    title: 'Reduced Response Speed',
    description: 'More data to investigate can make incident diagnosis slower.',
    icon: 'clock',
    tone: 'purple',
  },
];

export const MEASURED_LOG_COMPARISON = {
  title: 'Measured Log Optimisation',
  subtitle: 'Three comparable synthetic log-overload experiments.',
  before: {
    badge: 'Before Optimisation',
    total: 647,
    unit: 'Reported log records',
    rows: [
      { label: 'Eligible synthetic noise logs', value: 305, pct: 47.14, tone: 'noise' },
      { label: 'Protected application logs', value: 342, pct: 52.86, tone: 'protected' },
    ],
  },
  after: {
    badge: 'After Optimisation',
    total: 342,
    unit: 'Reported log records',
    rows: [
      { label: 'Eligible synthetic noise logs', value: 0, pct: 0, tone: 'noise' },
      { label: 'Protected application logs', value: 342, pct: 100, tone: 'protected' },
    ],
  },
  highlights: [
    { label: 'Eligible noise-log removal', value: '100%' },
    { label: 'Protected log-count retention', value: '100%' },
    { label: 'Reduction across reported log categories', value: '47.14%' },
  ],
  disclaimer:
    'Measured across three bounded synthetic experiments (seeds 1511–1513). Does not represent total production telemetry reduction. Healthy trace tail sampling and metric cardinality removal are not deployed.',
};
