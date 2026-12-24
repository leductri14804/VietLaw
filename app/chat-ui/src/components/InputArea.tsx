import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLang } from "../LangContext";
import { UI } from "../i18n";
import { getConfig, getLmModels } from "../lib/api";
import { ChatProvider, ModelSelection } from "../types";
import BrandMark from "./BrandMark";

interface Props {
  onSend: (content: string, attachedFiles?: string[], modelSelection?: ModelSelection) => void;
  disabled: boolean;
  isWelcome?: boolean;
}

const MODEL_SELECTION_KEY = "lawchat.modelSelection";
const PROVIDERS: ChatProvider[] = ["auto", "google", "groq", "openrouter", "lmstudio"];

const PROVIDER_LABELS: Record<ChatProvider, string> = {
  auto: "Auto",
  groq: "Groq",
  openrouter: "OpenRouter",
  google: "Google AI Studio",
  lmstudio: "LM Studio",
};

const FALLBACK_MODELS: Record<ChatProvider, string> = {
  auto: "auto",
  groq: "openai/gpt-oss-120b",
  openrouter: "openai/gpt-oss-20b:free",
  google: "gemini-3.1-flash-lite-preview",
  lmstudio: "loaded",
};

const VIETNAMESE_MARKS = /[\u0300\u0301\u0303\u0309\u0323\u0302\u0306\u031b]/;

function hasVietnameseDiacritic(value: string): boolean {
  if (/[Đđ]/.test(value)) return true;
  return VIETNAMESE_MARKS.test(value.normalize("NFD"));
}

function readStoredProvider(): ChatProvider {
  try {
    const parsed = JSON.parse(localStorage.getItem(MODEL_SELECTION_KEY) ?? "{}") as Partial<ModelSelection>;
    if (parsed.provider && PROVIDERS.includes(parsed.provider)) return parsed.provider;
  } catch {
    /* Ignore bad persisted data and fall back to Auto. */
  }
  return "auto";
}

// ── Who answers ──────────────────────────────────────────────────────────────

function ModelPicker({
  provider,
  models,
  opensDown,
  onSelect,
  onOpen,
}: {
  provider: ChatProvider;
  models: Record<ChatProvider, string>;
  opensDown: boolean;
  onSelect: (provider: ChatProvider) => void;
  onOpen: () => void;
}) {
  const { lang } = useLang();
  const rootRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const dismiss = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const closeOnEscape = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", dismiss);
    window.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("mousedown", dismiss);
      window.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  const detail = (item: ChatProvider): string => {
    if (item === "auto") return UI.chat.autoDetail[lang];
    if (item === "lmstudio" && models.lmstudio === "loaded") return UI.chat.noLocalModel[lang];
    return models[item];
  };

  return (
    <div ref={rootRef} className="relative min-w-0">
      <button
        type="button"
        onClick={() => {
          if (!open) onOpen();
          setOpen((value) => !value);
        }}
        aria-label={UI.chat.whoAnswers[lang]}
        aria-haspopup="listbox"
        aria-expanded={open}
        className="flex h-8 max-w-full cursor-pointer items-center gap-1.5 rounded-lg px-2.5 text-[13px] text-zinc-300 transition-colors hover:bg-zinc-700/60 hover:text-zinc-100"
      >
        <span className="truncate">{PROVIDER_LABELS[provider]}</span>
        <svg viewBox="0 0 16 16" className={"h-3.5 w-3.5 flex-shrink-0 text-zinc-500 transition-transform duration-200 " + (open ? "rotate-180" : "")} fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
          <path d="m4 6 4 4 4-4" />
        </svg>
      </button>

      {open && (
        <div
          role="listbox"
          aria-label={UI.chat.whoAnswers[lang]}
          className={
            "absolute left-0 z-40 w-72 rounded-xl border border-zinc-700 bg-zinc-900 p-1 shadow-2xl " +
            (opensDown ? "top-full mt-2" : "bottom-full mb-2")
          }
        >
          {PROVIDERS.map((item) => (
            <button
              key={item}
              type="button"
              role="option"
              aria-selected={provider === item}
              onClick={() => {
                onSelect(item);
                setOpen(false);
              }}
              className="flex w-full cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-left transition-colors hover:bg-zinc-800"
            >
              <span className="min-w-0 flex-1">
                <span className={"block text-[13px] " + (provider === item ? "text-amber-300" : "text-zinc-200")}>
                  {PROVIDER_LABELS[item]}
                </span>
                <span className="block truncate text-xs text-zinc-500">{detail(item)}</span>
              </span>
              {provider === item && (
                <svg viewBox="0 0 16 16" className="h-3.5 w-3.5 flex-shrink-0 text-amber-400" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="m3 8 3 3 7-7" /></svg>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// ── Box ──────────────────────────────────────────────────────────────────────

export default function InputArea({ onSend, disabled, isWelcome = false }: Props) {
  const { lang } = useLang();
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [text, setText] = useState("");
  const [provider, setProvider] = useState<ChatProvider>(() => readStoredProvider());
  const [models, setModels] = useState<Record<ChatProvider, string>>(FALLBACK_MODELS);

  useEffect(() => {
    let cancelled = false;
    const readModels = () =>
      getConfig()
        .then((config) => {
          if (cancelled) return;
          setModels((old) => ({
            ...old,
            groq: config.providers.groq.model || FALLBACK_MODELS.groq,
            openrouter: config.providers.openrouter.model || FALLBACK_MODELS.openrouter,
            google: config.providers.google.model || FALLBACK_MODELS.google,
          }));
        })
        .catch(() => undefined);
    void readModels();
    // A model picked in Settings counts from the next question on.
    window.addEventListener("vietlaw:settings-applied", readModels);
    return () => {
      cancelled = true;
      window.removeEventListener("vietlaw:settings-applied", readModels);
    };
  }, []);

  /** Which local model is running is only asked when the list opens. */
  const readLocalModel = useCallback(() => {
    getLmModels()
      .then((list) => {
        const running = list.find((m) => m.loaded && m.type !== "embedding");
        setModels((old) => ({ ...old, lmstudio: running?.display_name ?? "loaded" }));
      })
      .catch(() => setModels((old) => ({ ...old, lmstudio: "loaded" })));
  }, []);

  const modelSelection = useMemo<ModelSelection>(
    () => ({ provider, model: provider === "lmstudio" ? "loaded" : models[provider], label: PROVIDER_LABELS[provider] }),
    [provider, models]
  );

  useEffect(() => {
    try {
      localStorage.setItem(MODEL_SELECTION_KEY, JSON.stringify(modelSelection));
    } catch {
      /* localStorage unavailable; keep the in-memory choice. */
    }
  }, [modelSelection]);

  // Ready to type at the start and again when an answer has arrived.
  useEffect(() => {
    if (!disabled) textareaRef.current?.focus({ preventScroll: true });
  }, [disabled]);

  const content = text.trim();
  const canSend = content.length > 0 && !disabled;

  const submit = () => {
    if (!canSend) return;
    onSend(content, undefined, modelSelection);
    setText("");
  };

  return (
    <div className={isWelcome ? "w-full px-6" : "flex-shrink-0 bg-zinc-900 pb-5 pt-2"}>
      <div className={"mx-auto " + (isWelcome ? "max-w-2xl" : "max-w-3xl px-4")}>
        {isWelcome && (
          <div className="mb-6">
            <BrandMark className="mb-5 h-10 w-10" />
            <h1 className="font-display text-[28px] font-semibold leading-9 tracking-tight text-zinc-50">
              {UI.chat.headline[lang]}
            </h1>
            <p className="mt-1.5 text-[15px] leading-6 text-zinc-400">{UI.chat.subline[lang]}</p>
          </div>
        )}

        <div
          onClick={(e) => {
            if (e.target === e.currentTarget) textareaRef.current?.focus();
          }}
          className="rounded-2xl border border-zinc-700 bg-zinc-800/70 p-2 transition-colors duration-150 focus-within:border-amber-500/60"
        >
          <textarea
            ref={textareaRef}
            rows={isWelcome ? 2 : 1}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              // isComposing: Enter that finishes a Vietnamese input method is not "send".
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                submit();
              }
            }}
            aria-label={UI.inputPlaceholder[lang]}
            placeholder={UI.inputPlaceholder[lang]}
            className={
              "block max-h-[220px] w-full resize-none bg-transparent px-2.5 pt-2 text-[15px] leading-6 text-zinc-100 placeholder-zinc-500 focus:outline-none " +
              (isWelcome ? "min-h-[64px]" : "min-h-[36px]")
            }
          />
          <div className="mt-1 flex items-center gap-2">
            <ModelPicker provider={provider} models={models} opensDown={isWelcome} onSelect={setProvider} onOpen={readLocalModel} />
            <span className="ml-auto hidden text-xs text-zinc-500 sm:block">{UI.inputHint[lang]}</span>
            <button
              type="button"
              onClick={submit}
              disabled={!canSend}
              aria-label={UI.chat.send[lang]}
              title={UI.chat.send[lang]}
              className={
                "flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-xl transition-colors duration-150 " +
                (canSend ? "cursor-pointer bg-amber-500 text-zinc-950 hover:bg-amber-400" : "bg-zinc-700/60 text-zinc-500")
              }
            >
              {disabled ? (
                <svg className="h-4 w-4 animate-spin text-zinc-300" fill="none" viewBox="0 0 24 24" aria-hidden="true">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                </svg>
              ) : (
                <svg viewBox="0 0 16 16" className="h-[18px] w-[18px]" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M8 13V3M3.8 7.2 8 3l4.2 4.2" />
                </svg>
              )}
            </button>
          </div>
        </div>

        {content && !hasVietnameseDiacritic(content) && (
          <p className="mt-2 px-1 text-xs leading-5 text-zinc-400" role="status">
            {UI.unaccentedQueryNotice[lang]}
          </p>
        )}

        {isWelcome && (
          <ul className="mt-5">
            {UI.chat.examples[lang].map((example) => (
              <li key={example}>
                <button
                  type="button"
                  onClick={() => {
                    setText(example);
                    textareaRef.current?.focus();
                  }}
                  className="group flex w-full cursor-pointer gap-3 rounded-lg px-2.5 py-2 text-left text-sm leading-6 text-zinc-400 transition-colors hover:bg-zinc-800/70 hover:text-zinc-100"
                >
                  <span className="select-none text-amber-500/70 group-hover:text-amber-400" aria-hidden="true">§</span>
                  {example}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
