import { useEffect, useRef, useState } from "react";
import { AppConfig } from "../types";
import {
  getApiBase,
  setApiBase,
  getConfig,
  saveConfig,
  checkBackend,
} from "../lib/api";
import { useLang } from "../LangContext";
import { UI } from "../i18n";
import GoogleCard from "./settings/GoogleCard";
import LmStudioTab from "./settings/LmStudioTab";
import { Field, inputCls, KeyInput } from "./settings/ui";

interface Props {
  open: boolean;
  onClose: () => void;
}

type Tab = "providers" | "lmstudio" | "connection";
type SaveState = "idle" | "saving" | "saved" | "failed";
/** Functional setter so async callbacks never clobber concurrent edits */
type SetConfig = React.Dispatch<React.SetStateAction<AppConfig | null>>;

function settingsSnapshot(config: AppConfig, apiBase: string): string {
  return `${apiBase}\n${JSON.stringify(config)}`;
}

function ProviderCard({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 space-y-3">
      <h3 className="font-display text-sm font-semibold text-amber-400/90 tracking-tight">{title}</h3>
      {children}
    </section>
  );
}

function ProvidersTab({
  config,
  setConfig,
}: {
  config: AppConfig;
  setConfig: SetConfig;
}) {
  const { lang } = useLang();
  const S = UI.settings;
  const p = config.providers;

  const update = (patch: Partial<AppConfig["providers"]>) =>
    setConfig((c) => (c ? { ...c, providers: { ...c.providers, ...patch } } : c));

  return (
    <div className="space-y-4">
      <p className="text-xs text-zinc-500">{S.keepKeyHint[lang]}</p>

      <ProviderCard title="Groq">
        <Field label={S.apiKey[lang]}>
          <KeyInput
            label="Groq API key"
            value={p.groq.api_key}
            onChange={(v) => update({ groq: { ...p.groq, api_key: v } })}
            placeholder="gsk_..."
          />
        </Field>
        <Field label={S.model[lang]}>
          <input
            className={inputCls}
            value={p.groq.model}
            onChange={(e) => update({ groq: { ...p.groq, model: e.target.value } })}
            placeholder="openai/gpt-oss-120b"
            spellCheck={false}
          />
        </Field>
      </ProviderCard>

      <ProviderCard title="OpenRouter">
        <Field label={S.apiKey[lang]}>
          <KeyInput
            label="OpenRouter API key"
            value={p.openrouter.api_key}
            onChange={(v) => update({ openrouter: { ...p.openrouter, api_key: v } })}
            placeholder="sk-or-..."
          />
        </Field>
        <Field label={S.model[lang]}>
          <input
            className={inputCls}
            value={p.openrouter.model}
            onChange={(e) => update({ openrouter: { ...p.openrouter, model: e.target.value } })}
            placeholder={S.openrouterPlaceholder[lang]}
            spellCheck={false}
          />
        </Field>
      </ProviderCard>

      <GoogleCard google={p.google} onChange={(patch) => update({ google: { ...p.google, ...patch } })} />
    </div>
  );
}

// ── Connection tab ────────────────────────────────────────────────────────────

function ConnectionTab({
  config,
  setConfig,
  apiBase,
  setApiBaseState,
}: {
  config: AppConfig;
  setConfig: SetConfig;
  apiBase: string;
  setApiBaseState: (v: string) => void;
}) {
  const { lang } = useLang();
  const S = UI.settings;
  const [online, setOnline] = useState<boolean | null>(null);

  useEffect(() => {
    let cancelled = false;
    checkBackend().then((ok) => !cancelled && setOnline(ok));
    return () => {
      cancelled = true;
    };
  }, [apiBase]);

  return (
    <div className="space-y-4">
      <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 space-y-3">
        <Field label={S.backendUrl[lang]}>
          <input
            className={inputCls + " font-mono"}
            value={apiBase}
            onChange={(e) => setApiBaseState(e.target.value)}
            placeholder="http://127.0.0.1:8000"
            spellCheck={false}
          />
        </Field>
        <p className="text-xs text-zinc-500">{S.backendUrlHint[lang]}</p>
        <div className="flex items-center gap-2 text-xs">
          <span
            className={
              "w-2 h-2 rounded-full " +
              (online === null ? "bg-yellow-400 animate-pulse" : online ? "bg-emerald-400" : "bg-red-500")
            }
          />
          <span className="text-zinc-400">
            {online === false ? S.backendOffline[lang] : S.backendOnline[lang]}
          </span>
        </div>
      </section>

      <section className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 space-y-3">
        <Field label={S.lmBaseUrl[lang]}>
          <input
            className={inputCls + " font-mono"}
            value={config.lmstudio.base_url}
            onChange={(e) => {
              const base_url = e.target.value;
              setConfig((c) =>
                c ? { ...c, lmstudio: { ...c.lmstudio, base_url } } : c
              );
            }}
            placeholder="http://localhost:1234"
            spellCheck={false}
          />
        </Field>
      </section>
    </div>
  );
}

// ── Modal shell ───────────────────────────────────────────────────────────────

export default function SettingsModal({ open, onClose }: Props) {
  const { lang } = useLang();
  const S = UI.settings;
  const [tab, setTab] = useState<Tab>("providers");
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const [apiBase, setApiBaseState] = useState(getApiBase());
  const readyToSaveRef = useRef(false);
  const lastSavedRef = useRef("");
  const saveGenerationRef = useRef(0);
  const saveTimerRef = useRef<number | null>(null);
  const idleTimerRef = useRef<number | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    const currentApiBase = getApiBase();
    readyToSaveRef.current = false;
    saveGenerationRef.current += 1;
    setSaveState("idle");
    setLoadFailed(false);
    setConfig(null);
    setApiBaseState(currentApiBase);
    getConfig()
      .then((loaded) => {
        if (cancelled) return;
        lastSavedRef.current = settingsSnapshot(loaded, currentApiBase);
        readyToSaveRef.current = true;
        setConfig(loaded);
      })
      .catch(() => !cancelled && setLoadFailed(true));
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  useEffect(() => {
    if (!open || !config || !readyToSaveRef.current) return;
    const snapshot = settingsSnapshot(config, apiBase);
    if (snapshot === lastSavedRef.current) return;

    if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current);
    if (idleTimerRef.current !== null) window.clearTimeout(idleTimerRef.current);
    setSaveState("saving");
    const generation = ++saveGenerationRef.current;
    const pendingConfig = config;
    const pendingApiBase = apiBase;

    saveTimerRef.current = window.setTimeout(async () => {
      saveTimerRef.current = null;
      setApiBase(pendingApiBase);
      window.dispatchEvent(new Event("vietlaw:settings-applied"));
      try {
        const saved = await saveConfig(pendingConfig);
        if (generation !== saveGenerationRef.current) return;
        lastSavedRef.current = settingsSnapshot(saved, pendingApiBase);
        setConfig(saved);
        setSaveState("saved");
        window.dispatchEvent(new Event("vietlaw:settings-applied"));
        idleTimerRef.current = window.setTimeout(() => setSaveState("idle"), 1600);
      } catch {
        if (generation === saveGenerationRef.current) setSaveState("failed");
      }
    }, 300);
  }, [open, config, apiBase]);

  useEffect(
    () => () => {
      if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current);
      if (idleTimerRef.current !== null) window.clearTimeout(idleTimerRef.current);
    },
    []
  );

  if (!open) return null;

  const TABS: Array<{ id: Tab; label: string }> = [
    { id: "providers", label: S.tabs.providers[lang] },
    { id: "lmstudio", label: S.tabs.lmstudio[lang] },
    { id: "connection", label: S.tabs.connection[lang] },
  ];

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 backdrop-blur-sm p-4 sm:p-8"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl h-[calc(100vh-2rem)] sm:h-[calc(100vh-4rem)] max-h-[760px] flex flex-col rounded-2xl bg-zinc-900 border border-zinc-700/80 shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={S.title[lang]}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-5 h-14 border-b border-zinc-800 flex-shrink-0">
          <div className="flex items-center gap-2.5">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="w-5 h-5 text-amber-400">
              <circle cx="12" cy="12" r="3" />
              <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
            </svg>
            <h2 className="font-display text-base font-semibold text-zinc-100 tracking-tight">
              {S.title[lang]}
            </h2>
          </div>
          <div className="flex items-center gap-2" aria-live="polite">
            {saveState === "saving" && (
              <span className="flex items-center gap-1.5 text-xs text-zinc-400">
                <svg className="h-3.5 w-3.5 animate-spin text-amber-400" fill="none" viewBox="0 0 24 24" aria-hidden="true">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-80" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                </svg>
                {S.saving[lang]}
              </span>
            )}
            {saveState === "saved" && (
              <span className="flex items-center gap-1.5 text-xs text-emerald-400">
                <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="m3 8 3 3 7-7" /></svg>
                {S.saved[lang]}
              </span>
            )}
            {saveState === "failed" && <span className="text-xs text-red-400">{S.saveFailed[lang]}</span>}
            <button
              onClick={onClose}
              className="w-8 h-8 rounded-lg flex items-center justify-center text-zinc-500 hover:text-zinc-200 hover:bg-zinc-800 transition-colors cursor-pointer"
              aria-label={S.close[lang]}
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" className="w-4 h-4">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>
        </div>

        {/* Tabs */}
        <div className="flex gap-1 px-5 pt-3 border-b border-zinc-800 flex-shrink-0">
          {TABS.map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className={
                "px-3.5 py-2 text-sm rounded-t-lg border-b-2 transition-colors cursor-pointer " +
                (tab === t.id
                  ? "text-amber-400 border-amber-500 font-medium"
                  : "text-zinc-500 border-transparent hover:text-zinc-300")
              }
            >
              {t.label}
            </button>
          ))}
        </div>

        {/* Body */}
        <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden px-5 py-4">
          {loadFailed && (
            <div className="rounded-lg border border-red-900/50 bg-red-950/20 px-3 py-2.5 text-sm text-red-400">
              {S.backendOffline[lang]} — {apiBase}
            </div>
          )}
          {!config && !loadFailed && (
            <div className="flex justify-center py-10">
              <svg className="w-6 h-6 text-zinc-600 animate-spin" fill="none" viewBox="0 0 24 24">
                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
              </svg>
            </div>
          )}
          {config && tab === "providers" && <ProvidersTab config={config} setConfig={setConfig} />}
          {config && tab === "lmstudio" && <LmStudioTab config={config} setConfig={setConfig} />}
          {config && tab === "connection" && (
            <ConnectionTab
              config={config}
              setConfig={setConfig}
              apiBase={apiBase}
              setApiBaseState={setApiBaseState}
            />
          )}
        </div>

      </div>
    </div>
  );
}
