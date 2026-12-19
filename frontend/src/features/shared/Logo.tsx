/** The ClaimPilot mark: a raindrop (the rainfall index) holding a pilot's compass needle. Same art as /favicon.svg. */
export default function Logo({ size = 36, className = "" }: { size?: number; className?: string }) {
  return (
    <svg viewBox="0 0 64 64" width={size} height={size} className={className} role="img" aria-label="ClaimPilot logo">
      <path d="M32 4C22 18 12 28 12 39a20 20 0 0 0 40 0C52 28 42 18 32 4z" fill="#5A8A72" />
      <circle cx="32" cy="39" r="13" fill="#262A3B" />
      <path d="M32 28l4.5 11L32 50l-4.5-11z" fill="#E3EEE6" />
      <path d="M32 28l4.5 11h-9z" fill="#E0A43A" />
      <circle cx="32" cy="39" r="2" fill="#262A3B" />
    </svg>
  );
}
