import { useEffect, useState } from "react";
import { useLang } from "../LangContext";
import { UI } from "../i18n";

const PHRASE_MS = 3500;

/** Animated scale of justice — the beam sways while pans counter-tilt. */
function ScalesOfJustice() {
  return (
    <svg
      viewBox="0 0 64 64"
      className="w-10 h-10 text-amber-400"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {/* column + base */}
      <line x1="32" y1="12" x2="32" y2="52" className="opacity-80" />
      <path d="M22 56 h20" />
      <path d="M26 52 h12" />
      {/* finial */}
      <circle cx="32" cy="9" r="2.5" fill="currentColor" stroke="none" />

      {/* swaying beam assembly */}
      <g className="scales-beam">
        <line x1="11" y1="14" x2="53" y2="14" />
        {/* left chains + dish */}
        <g className="scales-pan">
          <line x1="11" y1="14" x2="5.5" y2="28" className="opacity-60" strokeWidth="1.4" />
          <line x1="11" y1="14" x2="16.5" y2="28" className="opacity-60" strokeWidth="1.4" />
          <path d="M3.5 28 a7.5 7.5 0 0 0 15 0 Z" fill="currentColor" fillOpacity="0.18" />
        </g>
        {/* right chains + dish */}
        <g className="scales-pan">
          <line x1="53" y1="14" x2="47.5" y2="28" className="opacity-60" strokeWidth="1.4" />
          <line x1="53" y1="14" x2="58.5" y2="28" className="opacity-60" strokeWidth="1.4" />
          <path d="M45.5 28 a7.5 7.5 0 0 0 15 0 Z" fill="currentColor" fillOpacity="0.18" />
        </g>
      </g>
    </svg>
  );
}

/**
 * Loading state for the synchronous /chat call (10–60s, no streaming):
 * animated scales + rotating, plain-language descriptions of the work in
 * progress. The copy must describe observable pipeline work, not a court or
 * lawyer role the product does not perform.
 */
export default function ScalesLoader() {
  const { lang } = useLang();
  const phrases = UI.loadingPhrases[lang];
  const [index, setIndex] = useState(0);

  useEffect(() => {
    const id = setInterval(() => setIndex((i) => (i + 1) % phrases.length), PHRASE_MS);
    return () => clearInterval(id);
  }, [phrases.length]);

  return (
    <div className="flex items-center gap-4 py-2" role="status" aria-live="polite">
      <ScalesOfJustice />
      <div className="flex flex-col gap-1 min-w-0">
        <span
          key={index}
          className="text-sm font-medium text-zinc-300 phrase-fade"
        >
          {phrases[index]}
        </span>
        <span className="flex gap-1 items-center">
          <span className="w-1 h-1 rounded-full bg-amber-500/70 animate-pulse [animation-delay:0ms]" />
          <span className="w-1 h-1 rounded-full bg-amber-500/70 animate-pulse [animation-delay:300ms]" />
          <span className="w-1 h-1 rounded-full bg-amber-500/70 animate-pulse [animation-delay:600ms]" />
        </span>
      </div>
    </div>
  );
}
