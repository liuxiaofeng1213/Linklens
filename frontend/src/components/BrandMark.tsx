interface BrandMarkProps {
  className?: string
  size?: number
}

/** Linklens 菱形品牌标：外框描边 + 内实心菱形。 */
export default function BrandMark({ className = 'lc-brand-mark', size }: BrandMarkProps) {
  return (
    <svg
      className={className}
      viewBox="0 0 32 32"
      width={size}
      height={size}
      aria-hidden="true"
    >
      <path
        d="M16 2.5 29.5 16 16 29.5 2.5 16 16 2.5Z"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinejoin="round"
        fill="none"
      />
      <path d="M16 9.5 22.5 16 16 22.5 9.5 16 16 9.5Z" fill="currentColor" />
    </svg>
  )
}
