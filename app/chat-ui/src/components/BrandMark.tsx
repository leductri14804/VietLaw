interface Props {
  className?: string;
}

export default function BrandMark({ className = "h-7 w-7" }: Props) {
  return (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true">
      <rect width="24" height="24" rx="6" fill="#d97706" />
      <path
        d="M12 5v13M8 19h8M7 8h10M7 8l-3 5m3-5 3 5m7-5-3 5m3-5 3 5"
        fill="none"
        stroke="#18181b"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M3 13h8c-.35 2-1.8 3-4 3s-3.65-1-4-3Zm10 0h8c-.35 2-1.8 3-4 3s-3.65-1-4-3Z" fill="#18181b" />
    </svg>
  );
}
