import { useEffect, useState } from "react";
import { UI } from "../../i18n";
import { useLang } from "../../LangContext";

/** Small building blocks shared by the settings tabs. */

export const inputCls =
  "w-full px-3 py-2 rounded-lg bg-zinc-900 border border-zinc-700 text-sm text-zinc-100 " +
  "placeholder:font-sans placeholder-zinc-500 focus:outline-none focus:border-amber-500/60 transition-colors";

export const cardCls = "rounded-xl border border-zinc-800 bg-zinc-900/40 p-4";
export const titleCls = "font-display text-sm font-semibold text-amber-400/90 tracking-tight";
export const quietBtn =
  "flex-shrink-0 whitespace-nowrap text-xs text-zinc-400 hover:text-zinc-200 px-2 py-1 rounded hover:bg-zinc-800 transition-colors cursor-pointer";

/** Text that explains itself on hover (or keyboard focus). */
export function Tip({
  text,
  children,
  align = "left",
}: {
  text: string;
  children: React.ReactNode;
  align?: "left" | "right";
}) {
  return (
    <span className="group/tip relative inline-flex items-center outline-none" tabIndex={0}>
      {children}
      <span
        role="tooltip"
        className={
          "pointer-events-none absolute top-full z-50 mt-1.5 w-60 rounded-lg border border-zinc-600 bg-zinc-950 " +
          "px-3 py-2 text-xs font-normal normal-case leading-5 tracking-normal text-zinc-200 shadow-2xl " +
          "opacity-0 transition-opacity duration-150 group-hover/tip:opacity-100 group-focus-visible/tip:opacity-100 " +
          (align === "right" ? "right-0" : "left-0")
        }
      >
        {text}
      </span>
    </span>
  );
}

export function Field({
  label,
  tip,
  children,
}: {
  label: string;
  tip?: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <div className="mb-1.5 text-xs font-medium text-zinc-400">
        {tip ? (
          <Tip text={tip}>
            <span className="cursor-help border-b border-dotted border-zinc-600">{label}</span>
          </Tip>
        ) : (
          label
        )}
      </div>
      {children}
    </div>
  );
}

/** Number box: accepts only values inside the limits, falls back when left empty. */
export function NumberBox({
  value,
  min,
  max,
  step = 1,
  label,
  onChange,
  right,
}: {
  value: number;
  min: number;
  max: number;
  step?: number;
  label: string;
  onChange: (v: number) => void;
  right?: React.ReactNode;
}) {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  return (
    <div className="flex items-center rounded-lg border border-zinc-700 bg-zinc-900 transition-colors focus-within:border-amber-500/60">
      <input
        type="number"
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={draft}
        onChange={(e) => {
          setDraft(e.target.value);
          const n = Number(e.target.value);
          if (e.target.value !== "" && n >= min && n <= max) onChange(n);
        }}
        onBlur={() => {
          const n = Number(draft);
          const safe = draft === "" || Number.isNaN(n) ? value : Math.min(max, Math.max(min, n));
          setDraft(String(safe));
          if (safe !== value) onChange(safe);
        }}
        className="min-w-0 flex-1 bg-transparent px-3 py-2 text-sm text-zinc-100 focus:outline-none [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
      />
      {right}
    </div>
  );
}

export function Slider({
  label,
  tip,
  value,
  min,
  max,
  step,
  onChange,
  tipAlign,
}: {
  label: string;
  tip: string;
  tipAlign?: "left" | "right";
  value: number;
  min: number;
  max: number;
  step: number;
  onChange: (v: number) => void;
}) {
  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between text-xs font-medium text-zinc-400">
        <Tip text={tip} align={tipAlign}>
          <span className="cursor-help border-b border-dotted border-zinc-600">{label}</span>
        </Tip>
        <span className="tabular-nums text-zinc-200">{value.toFixed(2)}</span>
      </div>
      <input
        type="range"
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="mt-1.5 w-full cursor-pointer accent-amber-500"
      />
    </div>
  );
}

export function Chevron({ open }: { open: boolean }) {
  return (
    <svg
      viewBox="0 0 16 16"
      className={"h-4 w-4 flex-shrink-0 transition-transform duration-200 " + (open ? "rotate-180" : "")}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="m4 6 4 4 4-4" />
    </svg>
  );
}

/** Show or hide a key while it is being typed. */
export function EyeButton({ show, onToggle, label }: { show: boolean; onToggle: () => void; label: string }) {
  return (
    <button
      type="button"
      onMouseDown={(e) => e.preventDefault()}
      onClick={onToggle}
      aria-label={label}
      aria-pressed={show}
      title={label}
      className="absolute right-1.5 top-1/2 flex h-7 w-7 -translate-y-1/2 cursor-pointer items-center justify-center rounded text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100"
    >
      <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" />
        <circle cx="12" cy="12" r="3" />
        {show && <path d="M4 20 20 4" />}
      </svg>
    </button>
  );
}

/**
 * API key box for providers with a single key. The new key is stored when the
 * box is left (or on Enter), not on every letter: a half-typed key used to be
 * replaced by dots after 0.3 seconds.
 */
export function KeyInput({
  value,
  onChange,
  placeholder,
  label,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  label: string;
}) {
  const { lang } = useLang();
  const [show, setShow] = useState(false);
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  const commit = () => {
    const next = draft.trim();
    if (next === value) return;
    if (next.includes("•")) setDraft(value);
    else onChange(next);
  };
  const typing = draft !== "" && !draft.includes("•");
  return (
    <div className="relative">
    <input
      type={typing && !show ? "password" : "text"}
      aria-label={label}
      value={draft}
      onFocus={(e) => e.target.select()}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => e.key === "Enter" && commit()}
      placeholder={placeholder}
      autoComplete="off"
      spellCheck={false}
      className={inputCls + " pr-10 font-mono"}
    />
    {typing && (
      <EyeButton show={show} onToggle={() => setShow((v) => !v)} label={show ? UI.settings.hideKey[lang] : UI.settings.showKey[lang]} />
    )}
    </div>
  );
}
