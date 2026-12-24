import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { getGoogleModels } from "../../lib/api";
import { useLang } from "../../LangContext";
import { UI } from "../../i18n";
import { GoogleConfig, GoogleDiscovery, GoogleKeyStatus, GoogleModel, GoogleModelKind } from "../../types";
import { cardCls, Chevron, EyeButton, Field, inputCls, quietBtn, Tip, titleCls } from "./ui";

const MAX_KEYS = 4;
const ROW_H = 44;
const STEP = ROW_H + 8; // row height + gap

const S = UI.settings;

// ── Keys: drag up and down, first one is the primary ─────────────────────────

function KeyRow({
  value,
  index,
  status,
  dragging,
  onRemove,
  onMove,
}: {
  value: string;
  index: number;
  status?: GoogleKeyStatus;
  dragging: boolean;
  onRemove: () => void;
  onMove: (delta: number) => void;
}) {
  const { lang } = useLang();
  const [asking, setAsking] = useState(false);
  const bad = status === "invalid";
  return (
    <div
      className={
        "flex h-full select-none items-center gap-2.5 rounded-lg border px-2.5 transition-colors " +
        (dragging
          ? "cursor-grabbing border-amber-500/70 bg-zinc-800 shadow-2xl"
          : "cursor-grab border-zinc-700 bg-zinc-900 hover:border-zinc-500")
      }
    >
      <button
        type="button"
        aria-label={S.dragKey[lang]}
        onKeyDown={(e) => {
          if (e.key === "ArrowUp" || e.key === "ArrowDown") {
            e.preventDefault();
            onMove(e.key === "ArrowUp" ? -1 : 1);
          }
        }}
        data-grip
        className="cursor-[inherit] rounded text-zinc-500 focus-visible:outline focus-visible:outline-1 focus-visible:outline-amber-500"
      >
        <svg viewBox="0 0 16 16" className="h-4 w-4" fill="currentColor" aria-hidden="true">
          {[4, 8, 12].flatMap((y) => [6, 10].map((x) => <circle key={`${x}-${y}`} cx={x} cy={y} r="1.2" />))}
        </svg>
      </button>

      {index === 0 ? (
        <Tip text={S.primaryKeyTip[lang]}>
          <span className="cursor-help rounded-md bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-300">
            {S.primaryKey[lang]}
          </span>
        </Tip>
      ) : (
        <span className="rounded-md bg-zinc-800 px-2 py-0.5 text-[11px] font-medium text-zinc-400">
          {S.backupKey[lang]} {index}
        </span>
      )}

      <span className="min-w-0 flex-1 truncate font-mono text-sm text-zinc-200">
        {value.includes("•") ? "•••• " + value.slice(-4) : "••••"}
      </span>

      {status && !asking && (
        <span
          className={
            "flex items-center gap-1.5 text-xs " +
            (status === "ok" ? "text-emerald-400" : bad ? "text-red-400" : "text-yellow-400")
          }
        >
          <span
            className={
              "h-1.5 w-1.5 rounded-full " +
              (status === "ok" ? "bg-emerald-400" : bad ? "bg-red-500" : "bg-yellow-400")
            }
            aria-hidden="true"
          />
          {S.keyStatus[status][lang]}
        </span>
      )}

      {asking ? (
        <span className="flex items-center gap-1 text-xs">
          <button type="button" onClick={onRemove} className="rounded px-2 py-1 font-medium text-red-300 hover:bg-red-500/20">
            {S.removeKey[lang]}
          </button>
          <button type="button" onClick={() => setAsking(false)} className="rounded px-2 py-1 text-zinc-300 hover:bg-zinc-700">
            {S.cancel[lang]}
          </button>
        </span>
      ) : (
        <button
          type="button"
          onClick={() => setAsking(true)}
          aria-label={S.removeKey[lang]}
          title={S.removeKey[lang]}
          className="flex h-7 w-7 cursor-pointer items-center justify-center rounded text-zinc-500 hover:bg-zinc-800 hover:text-red-300"
        >
          <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
            <path d="m4 4 8 8m0-8-8 8" />
          </svg>
        </button>
      )}
    </div>
  );
}

function KeyList({
  keys,
  status,
  onChange,
}: {
  keys: string[];
  status: Record<string, GoogleKeyStatus>;
  onChange: (keys: string[]) => void;
}) {
  // Pointer events on purpose: the desktop window swallows HTML5 drag-and-drop.
  const [drag, setDrag] = useState<{ from: number; to: number; dy: number } | null>(null);
  const startY = useRef(0);

  const move = (from: number, to: number) => {
    if (to < 0 || to >= keys.length || from === to) return;
    const next = [...keys];
    next.splice(to, 0, ...next.splice(from, 1));
    onChange(next);
  };

  return (
    <ul className="space-y-2">
      {keys.map((key, i) => {
        const isDragged = drag?.from === i;
        let shift = 0;
        if (drag && !isDragged) {
          if (i > drag.from && i <= drag.to) shift = -STEP;
          if (i < drag.from && i >= drag.to) shift = STEP;
        }
        return (
          <li
            key={key}
            style={{
              height: ROW_H,
              transform: drag ? `translateY(${isDragged ? drag.dy : shift}px)` : undefined,
              touchAction: "none",
            }}
            className={
              "relative " +
              (isDragged ? "z-30" : "hover:z-20 focus-within:z-20 ") +
              (drag && !isDragged ? "transition-transform duration-150" : "")
            }
            onPointerDown={(e) => {
              const button = (e.target as HTMLElement).closest("button");
              if (e.button !== 0 || (button && !button.hasAttribute("data-grip"))) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              startY.current = e.clientY;
              setDrag({ from: i, to: i, dy: 0 });
            }}
            onPointerMove={(e) => {
              if (!isDragged) return;
              const dy = Math.max(-i * STEP, Math.min((keys.length - 1 - i) * STEP, e.clientY - startY.current));
              setDrag({ from: i, to: i + Math.round(dy / STEP), dy });
            }}
            onPointerUp={() => {
              if (!isDragged) return;
              setDrag(null);
              move(drag.from, drag.to);
            }}
            onPointerCancel={() => setDrag(null)}
          >
            <KeyRow
              value={key}
              index={isDragged ? drag.to : i + Math.sign(shift)}
              status={status[key]}
              dragging={isDragged}
              onRemove={() => onChange(keys.filter((_, n) => n !== i))}
              onMove={(delta) => move(i, i + delta)}
            />
          </li>
        );
      })}
    </ul>
  );
}

/** Survives switching tabs and closing the window. Only ever in memory. */
let unfinishedKey = "";

function AddKey({ keys, onAdd }: { keys: string[]; onAdd: (key: string) => void }) {
  const { lang } = useLang();
  const [open, setOpen] = useState(unfinishedKey !== "");
  const [draft, setDraftState] = useState(unfinishedKey);
  const [show, setShow] = useState(false);
  const setDraft = (text: string) => {
    unfinishedKey = text;
    setDraftState(text);
  };
  const close = () => {
    setDraft("");
    setShow(false);
    setOpen(false);
  };
  const key = draft.trim();
  const twin = keys.some((k) => k === key || (k.includes("•") && key.length > 8 && k.slice(-4) === key.slice(-4)));

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        style={{ height: ROW_H }}
        className="w-full cursor-pointer rounded-lg border border-dashed border-zinc-700 text-sm text-zinc-400 transition-colors hover:border-amber-500/60 hover:text-amber-300"
      >
        + {S.addKey[lang]}
      </button>
    );
  }
  return (
    <div
      onBlur={(e) => {
        // Nothing typed and clicked elsewhere: back to "Add key". Typed text stays.
        if (!key && !e.currentTarget.contains(e.relatedTarget)) close();
      }}
    >
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={close}
          aria-label={S.cancel[lang]}
          title={S.cancel[lang]}
          className="flex h-8 w-8 flex-shrink-0 cursor-pointer items-center justify-center rounded-full border border-zinc-600 bg-zinc-800 text-zinc-200 transition-colors hover:border-red-400/70 hover:text-red-300"
        >
          <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
            <path d="m4 4 8 8m0-8-8 8" />
          </svg>
        </button>
        <div className="relative min-w-0 flex-1">
          <input
            autoFocus={!draft}
            type={show ? "text" : "password"}
            aria-label={S.pasteKey[lang]}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && key && !twin) {
                onAdd(key);
                close();
              }
              if (e.key === "Escape") {
                e.nativeEvent.stopImmediatePropagation();
                close();
              }
            }}
            placeholder={S.pasteKey[lang]}
            autoComplete="off"
            spellCheck={false}
            style={{ height: ROW_H }}
            className={inputCls + " pr-10 font-mono"}
          />
          {draft && (
            <EyeButton show={show} onToggle={() => setShow((v) => !v)} label={show ? S.hideKey[lang] : S.showKey[lang]} />
          )}
        </div>
        <button
          type="button"
          onClick={() => {
            onAdd(key);
            close();
          }}
          disabled={!key || twin}
          style={{ height: ROW_H }}
          className="flex-shrink-0 cursor-pointer rounded-lg bg-amber-600 px-4 text-sm font-medium text-zinc-950 hover:bg-amber-500 disabled:cursor-default disabled:bg-zinc-800 disabled:text-zinc-500"
        >
          {S.add[lang]}
        </button>
      </div>
      {twin && <p className="ml-10 mt-1.5 text-xs text-yellow-400">{S.keyAlready[lang]}</p>}
    </div>
  );
}

// ── Model: pick from Google's own list, nothing to type ──────────────────────

const KINDS: GoogleModelKind[] = ["general", "image", "video", "audio", "music", "embedding", "agent", "special"];
type Price = "all" | "free" | "paid";
const PRICES: Price[] = ["all", "free", "paid"];
const costs = (m: GoogleModel, p: Price) => p === "all" || m.free === (p === "free");

/** "31 flash" finds "Gemini 3.1 Flash": punctuation and word order don't count. */
function matches(model: GoogleModel, query: string): boolean {
  const flat = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, "");
  const hay = flat(model.name + model.id);
  return query.split(/\s+/).every((word) => hay.includes(flat(word)));
}

function ModelPicker({
  value,
  models,
  loading,
  hasKeys,
  failed,
  onChange,
  onRefresh,
}: {
  value: string;
  models: GoogleModel[];
  loading: boolean;
  hasKeys: boolean;
  failed: boolean;
  onChange: (id: string) => void;
  onRefresh: () => void;
}) {
  const { lang } = useLang();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const [kind, setKind] = useState<GoogleModelKind>("general");
  const [price, setPrice] = useState<Price>("all");
  const listRef = useRef<HTMLUListElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const current = models.find((m) => m.id === value);
  const candidates = models.filter((m) => matches(m, query.trim()) && costs(m, price));
  const shown = candidates.filter((m) => m.kind === kind);
  const usable = (m: GoogleModel) => m.kind === "general";

  useEffect(() => setCursor(0), [query, kind, price]);
  useEffect(() => {
    listRef.current?.querySelector(`[data-row="${cursor}"]`)?.scrollIntoView({ block: "nearest" });
  }, [cursor]);

  useEffect(() => {
    if (open) panelRef.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [open, loading]);

  // Esc closes the list first, not the whole settings window.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopImmediatePropagation();
      setOpen(false);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open]);

  const pick = (id: string) => {
    onChange(id);
    setOpen(false);
    setQuery("");
  };

  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        aria-label={S.model[lang]}
        onClick={() => setOpen((o) => !o)}
        className={inputCls + " flex cursor-pointer items-center gap-3 text-left hover:border-zinc-500"}
      >
        <span className="min-w-0 flex-1">
          <span className="block truncate">{current?.name ?? (value || S.pickModel[lang])}</span>
          {current && <span className="block truncate font-mono text-[11px] text-zinc-500">{current.id}</span>}
        </span>
        <Chevron open={open} />
      </button>

      {!open && value && models.length > 0 && !current && (
        <p className="mt-1.5 text-xs text-yellow-400">{S.modelNotOffered[lang]}</p>
      )}

      {open && (
        <div ref={panelRef} className="mt-2 scroll-mb-4 rounded-lg border border-zinc-700 bg-zinc-950/60 p-2">
          {!hasKeys ? (
            <p className="px-2 py-3 text-xs text-zinc-400">{S.needKeyFirst[lang]}</p>
          ) : (
            <>
              <div className="mb-2 flex items-center gap-2">
                <input
                  autoFocus
                  value={query}
                  aria-label={S.searchModel[lang]}
                  placeholder={S.searchModel[lang]}
                  onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "ArrowDown") {
                      e.preventDefault();
                      setCursor((c) => Math.min(c + 1, shown.length - 1));
                    } else if (e.key === "ArrowUp") {
                      e.preventDefault();
                      setCursor((c) => Math.max(c - 1, 0));
                    } else if (e.key === "Enter" && shown[cursor] && usable(shown[cursor])) {
                      pick(shown[cursor].id);
                    }
                  }}
                  spellCheck={false}
                  className={inputCls + " py-1.5"}
                />
                <button type="button" onClick={onRefresh} className={quietBtn}>
                  {S.lmRefresh[lang]}
                </button>
              </div>
              {models.length > 0 && (
                <div className="mb-2 space-y-2">
                  <div role="group" aria-label={S.kindLabel[lang]} className="flex flex-wrap gap-1.5">
                    {KINDS.map((k) => {
                      const n = candidates.filter((m) => m.kind === k).length;
                      return (
                        <button
                          key={k}
                          type="button"
                          aria-pressed={kind === k}
                          onClick={() => setKind(k)}
                          className={
                            "cursor-pointer rounded-md px-2.5 py-1 text-xs transition-colors " +
                            (kind === k
                              ? "bg-zinc-700 text-zinc-50"
                              : "bg-zinc-800/60 hover:text-zinc-100 " + (n ? "text-zinc-300" : "text-zinc-600"))
                          }
                        >
                          {S.modelKind[k][lang]} <span className="tabular-nums text-zinc-500">{n}</span>
                        </button>
                      );
                    })}
                  </div>
                  <div className="flex items-center gap-2 text-xs text-zinc-400">
                    <Tip text={S.priceTip[lang]}>
                      <span className="cursor-help border-b border-dotted border-zinc-600">{S.priceLabel[lang]}</span>
                    </Tip>
                    <div role="group" aria-label={S.priceLabel[lang]} className="flex rounded-md bg-zinc-800/60 p-0.5">
                      {PRICES.map((p) => (
                        <button
                          key={p}
                          type="button"
                          aria-pressed={price === p}
                          onClick={() => setPrice(p)}
                          className={
                            "cursor-pointer rounded px-2 py-0.5 transition-colors " +
                            (price === p ? "bg-zinc-700 text-zinc-50" : "text-zinc-400 hover:text-zinc-100")
                          }
                        >
                          {S.priceName[p][lang]}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              )}
              {loading && <p className="px-2 py-3 text-xs text-zinc-400">{S.askingGoogle[lang]}</p>}
              {!loading && failed && <p className="px-2 py-3 text-xs text-red-400">{S.googleListFailed[lang]}</p>}
              {!loading && !failed && shown.length === 0 && (
                <p className="px-2 py-3 text-xs text-zinc-400">{S.noModelFound[lang]}</p>
              )}
              {!loading && (
                <ul ref={listRef} className="max-h-64 overflow-y-auto pr-1">
                  {shown.map((m, i) => (
                    <Fragment key={m.id}>
                    {shown.some((x) => x.generation) && m.generation !== shown[i - 1]?.generation && (
                      <li className="px-2.5 pb-1 pt-2.5 text-xs font-medium text-zinc-500 first:pt-1">
                        {m.generation === "latest" ? S.alwaysLatest[lang] : (m.generation ?? S.noGeneration[lang])}
                      </li>
                    )}
                    <li data-row={i}>
                      <button
                        type="button"
                        onClick={() => pick(m.id)}
                        onMouseMove={() => setCursor(i)}
                        disabled={!usable(m)}
                        title={usable(m) ? undefined : S.cannotAnswer[lang]}
                        className={
                          "flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left " +
                          (usable(m) ? "cursor-pointer " + (i === cursor ? "bg-zinc-800" : "") : "opacity-60")
                        }
                      >
                        <span className="min-w-0 flex-1">
                          <span className={"block truncate text-sm " + (m.id === value ? "text-amber-300" : "text-zinc-200")}>
                            {m.name}
                          </span>
                          <span className="block truncate font-mono text-[11px] text-zinc-500">{m.id}</span>
                        </span>
                        {m.retired ? (
                          <span className="flex-shrink-0 rounded bg-yellow-500/10 px-1.5 py-0.5 text-[11px] text-yellow-300">
                            {S.retired[lang]}
                          </span>
                        ) : (
                          m.preview && (
                            <span className="flex-shrink-0 rounded bg-zinc-800 px-1.5 py-0.5 text-[11px] text-zinc-400">
                              {S.preview[lang]}
                            </span>
                          )
                        )}
                        {m.free !== null && (
                          <span
                            className={
                              "flex-shrink-0 rounded px-1.5 py-0.5 text-[11px] " +
                              (m.free ? "bg-emerald-500/10 text-emerald-300" : "bg-zinc-800 text-zinc-400")
                            }
                          >
                            {m.free ? S.free[lang] : S.paid[lang]}
                          </span>
                        )}
                        {m.id === value && (
                          <svg viewBox="0 0 16 16" className="h-3.5 w-3.5 flex-shrink-0 text-amber-400" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                            <path d="m3 8 3 3 7-7" />
                          </svg>
                        )}
                      </button>
                    </li>
                    </Fragment>
                  ))}
                </ul>
              )}
              {!loading && shown.some((m) => !usable(m)) && (
                <p className="px-2 pt-2 text-xs text-zinc-500">{S.cannotAnswer[lang]}</p>
              )}
            </>
          )}
        </div>
      )}
      <p className="mt-1.5 text-xs text-zinc-500">{S.googleModelUse[lang]}</p>
    </div>
  );
}

// ── Card ─────────────────────────────────────────────────────────────────────

export default function GoogleCard({
  google,
  onChange,
}: {
  google: GoogleConfig;
  onChange: (patch: Partial<GoogleConfig>) => void;
}) {
  const { lang } = useLang();
  const [found, setFound] = useState<GoogleDiscovery | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const runRef = useRef(0);

  const keys = google.api_keys.filter(Boolean);
  // Ask Google only once every key is stored (= shown masked by the backend).
  const stored = keys.every((k) => k.includes("•"));
  const signature = stored ? [...keys].sort().join("|") : null;

  const discover = useCallback(async (refresh: boolean) => {
    const run = ++runRef.current;
    setLoading(true);
    try {
      const result = await getGoogleModels(refresh);
      if (run !== runRef.current) return;
      setFound(result);
      setFailed(result.models.length === 0);
    } catch {
      if (run === runRef.current) setFailed(true);
    } finally {
      if (run === runRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (signature) {
      // A removed key is still stored for 0.3 s; ask after the save.
      const timer = window.setTimeout(() => void discover(false), 700);
      return () => window.clearTimeout(timer);
    }
    if (signature === "") setFound(null);
  }, [signature, discover]);

  const status: Record<string, GoogleKeyStatus> = {};
  found?.keys.forEach((k) => (status[k.mask] = k.status));

  return (
    <section className={cardCls + " space-y-3"}>
      <div className="flex items-baseline justify-between">
        <h3 className={titleCls}>Google AI Studio</h3>
        <span className="text-xs tabular-nums text-zinc-500">
          {keys.length}/{MAX_KEYS} {S.keysWord[lang]}
        </span>
      </div>
      <p className="-mt-1 text-xs text-zinc-500">{keys.length ? S.googleHint[lang] : S.noKeyYet[lang]}</p>

      <KeyList keys={keys} status={status} onChange={(api_keys) => onChange({ api_keys })} />
      {keys.length < MAX_KEYS && (
        <AddKey keys={keys} onAdd={(key) => onChange({ api_keys: [...keys, key] })} />
      )}

      <Field label={S.model[lang]}>
        <ModelPicker
          value={google.model}
          models={found?.models ?? []}
          loading={loading}
          hasKeys={keys.length > 0}
          failed={failed}
          onChange={(model) => onChange({ model })}
          onRefresh={() => void discover(true)}
        />
      </Field>
    </section>
  );
}
