export default function BrandLogo({ compact = false }) {
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: compact ? '0.45rem' : '0.6rem',
        fontWeight: 700,
        letterSpacing: '-0.02em',
        color: 'var(--color-text-primary)',
        fontSize: compact ? '0.875rem' : '1.125rem',
        lineHeight: 1,
        whiteSpace: 'nowrap',
      }}
    >
      <svg
        width={compact ? 22 : 30}
        height={compact ? 22 : 30}
        viewBox="0 0 32 32"
        fill="none"
        aria-hidden="true"
      >
        <rect x="2" y="13" width="3.5" height="9" rx="1.75" fill="#2563EB" />
        <rect x="8" y="8" width="3.5" height="19" rx="1.75" fill="#0EA5E9" />
        <rect x="14" y="4" width="3.5" height="24" rx="1.75" fill="#008C76" />
        <rect x="20" y="9" width="3.5" height="16" rx="1.75" fill="#10B981" />
        <rect x="26" y="13" width="3.5" height="8" rx="1.75" fill="#34D399" />
      </svg>
      <span>SignalSense AI</span>
    </span>
  );
}
