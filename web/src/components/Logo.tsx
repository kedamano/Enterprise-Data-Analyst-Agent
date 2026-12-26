export function Logo({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 64 64"
      className={className}
      role="img"
      aria-label="Enterprise Data Analyst Agent"
    >
      <rect width="64" height="64" rx="14" fill="#0f172a" />
      <rect x="16" y="16" width="32" height="32" rx="7" fill="#ffffff" />
      <g
        fill="none"
        stroke="#143a5e"
        strokeWidth="2.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M26 40V33" />
        <path d="M32 40V24" />
        <path d="M38 40V29" />
      </g>
    </svg>
  );
}
