import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { estimateLmMemory, getLmModels, loadLmModel, unloadLmModel } from "../../lib/api";
import { useLang } from "../../LangContext";
import { UI } from "../../i18n";
import { AppConfig, LmEstimate, LmModel, LmStudioConfig } from "../../types";
import { cardCls, Chevron, Field, inputCls, NumberBox, quietBtn, Slider, Tip, titleCls } from "./ui";

const S = UI.settings;
const SHOWN = 5;
const SAMPLING_DEFAULTS = {
  temperature: 0.7,
  top_p: 0.95,
  top_k: 40,
  min_p: 0.05,
  repeat_penalty: 1.0,
  max_tokens: 2048,
  reasoning: "auto" as const,
};

const gb = (bytes: number) => `${(bytes / 1024 ** 3).toFixed(1)} GB`;
const kTokens = (n: number) => (n >= 1024 ? `${Math.round(n / 1024)}k` : String(n));

type SetConfig = React.Dispatch<React.SetStateAction<AppConfig | null>>;
type SortBy = "small" | "large" | "name";

/** Running first, then the one used last, then small to large: small ones fit the graphics card. */
function forShortList(models: LmModel[], lastUsed: string): LmModel[] {
  const rank = (m: LmModel) => (m.loaded ? 0 : m.key === lastUsed ? 1 : 2);
  return models
    .filter((m) => m.type !== "embedding")
    .sort((a, b) => rank(a) - rank(b) || (a.size_bytes ?? 0) - (b.size_bytes ?? 0) || a.key.localeCompare(b.key) * -1);
}

// ── Windows on top of the settings window ────────────────────────────────────

/** Esc and a click outside close only this window, not the settings behind it. */
function Overlay({
  children,
  onClose,
  label,
  narrow,
}: {
  children: React.ReactNode;
  onClose: () => void;
  label: string;
  narrow?: boolean;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onClose]);
  return createPortal(
    <div
      className={"fixed inset-0 flex items-center justify-center bg-black/70 p-6 " + (narrow ? "z-[80]" : "z-[70]")}
      onClick={(e) => {
        e.stopPropagation();
        onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={label}
        onClick={(e) => e.stopPropagation()}
        className={
          "flex w-full flex-col overflow-hidden rounded-2xl border border-zinc-700 bg-zinc-900 text-zinc-100 shadow-2xl " +
          (narrow ? "max-w-sm" : "h-[560px] max-h-full max-w-xl")
        }
      >
        {children}
      </div>
    </div>,
    document.body
  );
}

function ConfirmSwitch({
  current,
  next,
  onCancel,
  onConfirm,
}: {
  current: string[];
  next: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const { lang } = useLang();
  return (
    <Overlay onClose={onCancel} label={S.confirmSwitchTitle[lang]} narrow>
      <div className="p-5">
        <h3 className="mb-2 text-sm font-semibold text-zinc-100">{S.confirmSwitchTitle[lang]}</h3>
        <p className="mb-4 text-sm leading-6 text-zinc-400">
          {S.confirmSwitchBody[lang].replace("{current}", current.join(", ")).replace("{next}", next)}
        </p>
        <div className="flex justify-end gap-2">
          <button onClick={onCancel} className="cursor-pointer rounded-lg border border-zinc-700 px-3 py-1.5 text-sm text-zinc-300 hover:bg-zinc-800">
            {S.cancel[lang]}
          </button>
          <button onClick={onConfirm} className="cursor-pointer rounded-lg bg-amber-600 px-3 py-1.5 text-sm font-medium text-zinc-950 hover:bg-amber-500">
            {S.confirmSwitch[lang]}
          </button>
        </div>
      </div>
    </Overlay>
  );
}

function Segments<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: Array<[T, string]>;
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div role="group" aria-label={label} className="flex rounded-lg border border-zinc-700 bg-zinc-900 p-0.5">
      {options.map(([id, text]) => (
        <button
          key={id}
          type="button"
          aria-pressed={value === id}
          onClick={() => onChange(id)}
          className={
            "cursor-pointer rounded-md px-2.5 py-1 text-xs font-medium transition-colors " +
            (value === id ? "bg-zinc-700 text-zinc-100" : "text-zinc-500 hover:text-zinc-200")
          }
        >
          {text}
        </button>
      ))}
    </div>
  );
}

// ── One model ────────────────────────────────────────────────────────────────

interface RowActions {
  selectedKey: string;
  busy: string | null;
  twins: Set<string>;
  onSelect: (m: LmModel) => void;
  onLoad: (m: LmModel) => void;
  onUnload: (m: LmModel) => void;
}

function ModelRow({ m, a }: { m: LmModel; a: RowActions }) {
  const { lang } = useLang();
  const embedding = m.type === "embedding";
  const selected = a.selectedKey === m.key;
  const isBusy = a.busy === m.key;
  return (
    <li
      onClick={() => !embedding && a.onSelect(m)}
      className={
        "flex items-center gap-3 rounded-lg border px-3 py-2 transition-colors " +
        (embedding ? "border-zinc-800/60 opacity-60 " : "cursor-pointer ") +
        (m.loaded
          ? "border-emerald-500/40 bg-emerald-500/5"
          : selected
            ? "border-amber-500/50 bg-amber-500/5"
            : "border-zinc-800 bg-zinc-900/40 " + (embedding ? "" : "hover:border-zinc-600"))
      }
    >
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm text-zinc-200" title={m.key}>
          {m.display_name}
          {a.twins.has(m.display_name) && <span className="ml-2 text-xs text-zinc-500">{m.file ?? m.key}</span>}
        </div>
        <div className="truncate text-[11px] text-zinc-500">
          {[
            m.size_bytes ? gb(m.size_bytes) : null,
            m.params,
            m.quantization,
            m.loaded && m.loaded_context_length
              ? `${S.runsWith[lang]} ${kTokens(m.loaded_context_length)}`
              : m.max_context_length
                ? `${S.upTo[lang]} ${kTokens(m.max_context_length)}`
                : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        </div>
      </div>
      {embedding ? (
        <span className="flex-shrink-0 text-[11px] text-zinc-500">{S.notForChat[lang]}</span>
      ) : m.loaded ? (
        <>
          <span className="flex-shrink-0 text-[11px] font-semibold text-emerald-400">{S.lmLoaded[lang]}</span>
          <button
            onClick={(e) => {
              e.stopPropagation();
              a.onUnload(m);
            }}
            disabled={a.busy !== null}
            className="flex-shrink-0 cursor-pointer rounded-md border border-zinc-700 px-2.5 py-1 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50"
          >
            {isBusy ? S.lmUnloading[lang] : S.lmUnload[lang]}
          </button>
        </>
      ) : (
        <button
          onClick={(e) => {
            e.stopPropagation();
            a.onSelect(m);
            a.onLoad(m);
          }}
          disabled={a.busy !== null}
          className="flex-shrink-0 cursor-pointer rounded-md bg-amber-600/90 px-2.5 py-1 text-xs font-medium text-zinc-950 hover:bg-amber-500 disabled:opacity-50"
        >
          {isBusy ? S.lmLoading[lang] : S.lmLoad[lang]}
        </button>
      )}
    </li>
  );
}

// ── All models ───────────────────────────────────────────────────────────────

function AllModels({ models, actions, onClose }: { models: LmModel[]; actions: RowActions; onClose: () => void }) {
  const { lang } = useLang();
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<SortBy>("small");
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = models
    .filter((m) => words.every((w) => `${m.display_name} ${m.key} ${m.quantization}`.toLowerCase().includes(w)))
    .sort((a, b) => {
      // Embedding models cannot chat, so they always come last.
      const group = Number(a.type === "embedding") - Number(b.type === "embedding");
      if (group) return group;
      if (sort === "name") return a.display_name.localeCompare(b.display_name);
      return ((a.size_bytes ?? 0) - (b.size_bytes ?? 0)) * (sort === "small" ? 1 : -1);
    });
  return (
    <Overlay onClose={onClose} label={S.allModels[lang]}>
      <div className="flex items-center justify-between border-b border-zinc-800 px-5 py-3.5">
        <h2 className="font-display text-base font-semibold">
          {S.allModels[lang]} <span className="text-sm font-normal text-zinc-500">{models.length}</span>
        </h2>
        <button onClick={onClose} className={quietBtn}>
          {S.close[lang]}
        </button>
      </div>
      <div className="flex flex-wrap items-center gap-3 px-5 pt-4">
        <input
          autoFocus
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={S.searchLocal[lang]}
          aria-label={S.searchLocal[lang]}
          className="min-w-40 flex-1 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus:border-amber-500/60 focus:outline-none"
        />
        <Segments
          label={S.sortBy[lang]}
          value={sort}
          options={[
            ["small", S.sortSmall[lang]],
            ["large", S.sortLarge[lang]],
            ["name", S.sortName[lang]],
          ]}
          onChange={setSort}
        />
      </div>
      <ul className="min-h-0 flex-1 space-y-1.5 overflow-y-auto px-5 py-4">
        {shown.map((m) => (
          <ModelRow key={m.key} m={m} a={actions} />
        ))}
        {shown.length === 0 && <li className="py-6 text-center text-sm text-zinc-500">{S.noModelFound[lang]}</li>}
      </ul>
    </Overlay>
  );
}

// ── Run settings: everything that matters when trying out a model ────────────

function RunSettings({
  lm,
  update,
  model,
  busy,
  onReload,
}: {
  lm: LmStudioConfig;
  update: (patch: Partial<LmStudioConfig>) => void;
  model: LmModel | null;
  busy: boolean;
  onReload: () => void;
}) {
  const { lang } = useLang();
  const [more, setMore] = useState(false);
  const [est, setEst] = useState<LmEstimate | null>(null);
  const limit = model?.max_context_length ?? 1048576;
  const modelKey = model?.key;
  const modelSize = model?.size_bytes ?? null;

  useEffect(() => {
    if (!modelKey) {
      setEst(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      estimateLmMemory(modelKey, lm.context_length, modelSize)
        .then((e) => !cancelled && setEst(e))
        .catch(() => !cancelled && setEst(null));
    }, 150);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [modelKey, modelSize, lm.context_length]);

  const fitColor = est?.fit === "gpu" ? "text-emerald-400" : est?.fit === "ram" ? "text-yellow-400" : "text-red-400";
  const parts =
    est &&
    S.memoryParts[lang]
      .replace("{model}", gb(est.weights_bytes))
      .replace("{context}", est.cache_bytes === null ? "?" : gb(est.cache_bytes))
      .replace("{buffer}", gb(est.buffer_bytes));
  const fitText =
    est && S.fit[est.fit][lang].replace("{vram}", gb(est.vram_total_bytes)).replace("{ram}", gb(est.ram_total_bytes));
  const wanted = Math.min(lm.context_length, limit);
  const needsReload = Boolean(model?.loaded && model.loaded_context_length && model.loaded_context_length !== wanted);

  return (
    <section className={cardCls + " space-y-4"}>
      <div className="flex items-center justify-between">
        <h3 className={titleCls}>{S.runSettings[lang]}</h3>
        <button type="button" onClick={() => update(SAMPLING_DEFAULTS)} className={quietBtn}>
          {S.resetSampling[lang]}
        </button>
      </div>
      <p className="!mt-1 text-xs leading-5 text-zinc-500">{S.runSettingsHint[lang]}</p>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-[3fr_2fr]">
        <Field label={S.contextLength[lang]} tip={S.contextTip[lang]}>
          <NumberBox
            label={S.contextLength[lang]}
            value={lm.context_length}
            min={512}
            max={limit}
            step={512}
            onChange={(context_length) => update({ context_length })}
            right={
              est && (
                <span className="flex-shrink-0 border-l border-zinc-700 px-3">
                  <Tip text={parts ?? ""} align="right">
                    <span className={"cursor-help text-sm font-medium tabular-nums " + fitColor}>≈ {gb(est.total_bytes)}</span>
                  </Tip>
                </span>
              )
            }
          />
          <div className="mt-2 flex flex-wrap gap-1">
            {[4096, 8192, 16384, 32768, 65536, 131072, 262144]
              .filter((n) => n <= limit)
              .map((n) => (
                <button
                  key={n}
                  type="button"
                  aria-pressed={lm.context_length === n}
                  onClick={() => update({ context_length: n })}
                  className={
                    "cursor-pointer rounded-md px-2 py-0.5 text-xs tabular-nums transition-colors " +
                    (lm.context_length === n ? "bg-zinc-700 text-zinc-100" : "bg-zinc-800/60 text-zinc-400 hover:text-zinc-100")
                  }
                >
                  {kTokens(n)}
                </button>
              ))}
          </div>
        </Field>
        <Field label={S.maxTokens[lang]} tip={S.maxTokensTip[lang]}>
          <NumberBox
            label={S.maxTokens[lang]}
            value={lm.max_tokens}
            min={64}
            max={65536}
            step={64}
            onChange={(max_tokens) => update({ max_tokens })}
          />
        </Field>
      </div>

      {est && model && (
        <p className="!mt-2 text-xs leading-5 text-zinc-400">
          {S.estimateFor[lang]} <span className="text-zinc-200">{model.display_name}</span>
          {": "}
          <span className={fitColor}>{fitText}</span>
        </p>
      )}
      {needsReload && model && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-200">
          <span>
            {S.reloadNote[lang]
              .replace("{now}", kTokens(model.loaded_context_length ?? 0))
              .replace("{next}", kTokens(wanted))}
          </span>
          <button
            type="button"
            onClick={onReload}
            disabled={busy}
            className="flex-shrink-0 cursor-pointer rounded-md bg-amber-600 px-2.5 py-1 font-medium text-zinc-950 hover:bg-amber-500 disabled:opacity-50"
          >
            {busy ? S.lmLoading[lang] : S.reload[lang]}
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2">
        <Slider label={S.temperature[lang]} tip={S.temperatureTip[lang]} value={lm.temperature} min={0} max={1} step={0.05} onChange={(temperature) => update({ temperature })} />
        <Slider label="Top P" tip={S.topPTip[lang]} value={lm.top_p} min={0.05} max={1} step={0.05} onChange={(top_p) => update({ top_p })} />
      </div>

      {model?.can_reason && (
        <div className="flex items-center justify-between gap-3">
          <Tip text={S.thinkingTip[lang]}>
            <span className="cursor-help border-b border-dotted border-zinc-600 text-xs font-medium text-zinc-400">{S.thinking[lang]}</span>
          </Tip>
          <Segments
            label={S.thinking[lang]}
            value={lm.reasoning}
            options={[
              ["auto", S.auto[lang]],
              ["on", S.on[lang]],
              ["off", S.off[lang]],
            ]}
            onChange={(reasoning) => update({ reasoning })}
          />
        </div>
      )}

      <Field label={S.systemPrompt[lang]} tip={S.systemPromptTip[lang]}>
        <textarea
          rows={3}
          aria-label={S.systemPrompt[lang]}
          className={inputCls + " max-h-60 min-h-[76px] resize-y leading-6"}
          value={lm.system_prompt}
          onChange={(e) => update({ system_prompt: e.target.value })}
        />
      </Field>

      <div>
        <button
          type="button"
          aria-expanded={more}
          onClick={() => setMore((o) => !o)}
          className="flex cursor-pointer items-center gap-1.5 text-xs text-zinc-400 hover:text-zinc-200"
        >
          <Chevron open={more} />
          {S.advanced[lang]}
        </button>
        {more && (
          <div className="mt-3 grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-3">
            <Field label="Top K" tip={S.topKTip[lang]}>
              <NumberBox label="Top K" value={lm.top_k} min={1} max={500} onChange={(top_k) => update({ top_k })} />
            </Field>
            <Slider label="Min P" tip={S.minPTip[lang]} value={lm.min_p} min={0} max={0.5} step={0.01} onChange={(min_p) => update({ min_p })} />
            <Slider tipAlign="right" label={S.repeatPenalty[lang]} tip={S.repeatPenaltyTip[lang]} value={lm.repeat_penalty} min={1} max={1.5} step={0.01} onChange={(repeat_penalty) => update({ repeat_penalty })} />
          </div>
        )}
      </div>
    </section>
  );
}

// ── Tab ──────────────────────────────────────────────────────────────────────

export default function LmStudioTab({ config, setConfig }: { config: AppConfig; setConfig: SetConfig }) {
  const { lang } = useLang();
  const lm = config.lmstudio;

  const [models, setModels] = useState<LmModel[] | null>(null);
  const [listError, setListError] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [opError, setOpError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{ current: string[]; next: string } | null>(null);
  const [listOpen, setListOpen] = useState(true);
  const [showAll, setShowAll] = useState(false);
  const [selectedKey, setSelectedKey] = useState("");

  const update = (patch: Partial<LmStudioConfig>) =>
    setConfig((c) => (c ? { ...c, lmstudio: { ...c.lmstudio, ...patch } } : c));

  const refresh = useCallback(async () => {
    try {
      setModels(await getLmModels());
      setListError(false);
    } catch {
      setModels(null);
      setListError(true);
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const run = async (key: string, work: () => Promise<void>) => {
    setBusy(key);
    setOpError(null);
    try {
      await work();
    } catch (err) {
      setOpError(err instanceof Error ? err.message : String(err));
    } finally {
      await refresh();
      setBusy(null);
    }
  };

  const doLoad = (key: string, confirmed: boolean) =>
    run(key, async () => {
      const max = models?.find((m) => m.key === key)?.max_context_length;
      const context = max ? Math.min(lm.context_length, max) : lm.context_length;
      const result = await loadLmModel(key, context || undefined, confirmed);
      if (result.status === "confirm_required") setConfirm({ current: result.loaded_models ?? [], next: key });
      else if (result.status === "busy") setOpError(S.lmBusy[lang]);
      else if (result.status === "error") setOpError(result.error ?? "Unknown error");
      else update({ model: key });
    });

  const doUnload = (m: LmModel) =>
    run(m.key, async () => {
      if (!m.instance_id) return;
      const result = await unloadLmModel(m.instance_id);
      if (result.status === "busy") setOpError(S.lmBusy[lang]);
      else if (result.status === "error") setOpError(result.error ?? "Unknown error");
    });

  const sorted = forShortList(models ?? [], lm.model);
  const active = sorted.find((m) => m.key === selectedKey) ?? sorted[0] ?? null;
  const names = (models ?? []).map((m) => m.display_name);
  const actions: RowActions = {
    selectedKey: active?.key ?? "",
    busy,
    twins: new Set(names.filter((n, i) => names.indexOf(n) !== i)),
    onSelect: (m) => setSelectedKey(m.key),
    onLoad: (m) => void doLoad(m.key, false),
    onUnload: (m) => void doUnload(m),
  };
  const closeAll = useCallback(() => setShowAll(false), []);
  const closeConfirm = useCallback(() => setConfirm(null), []);

  return (
    <div className="space-y-4">
      {confirm && (
        <ConfirmSwitch
          current={confirm.current}
          next={confirm.next}
          onCancel={closeConfirm}
          onConfirm={() => {
            setConfirm(null);
            void doLoad(confirm.next, true);
          }}
        />
      )}
      {showAll && models && <AllModels models={models} actions={actions} onClose={closeAll} />}

      <RunSettings lm={lm} update={update} model={active} busy={busy !== null} onReload={() => active && void doLoad(active.key, true)} />

      <section className={cardCls}>
        <div className="flex items-center justify-between gap-2">
          <button
            type="button"
            aria-expanded={listOpen}
            onClick={() => setListOpen((o) => !o)}
            className={titleCls + " flex cursor-pointer items-center gap-2 hover:text-amber-300"}
          >
            {S.lmModels[lang]}
            {models && <span className="text-xs font-normal text-zinc-500">{sorted.length}</span>}
            <Chevron open={listOpen} />
          </button>
          <button type="button" onClick={() => void refresh()} className={quietBtn}>
            {S.lmRefresh[lang]}
          </button>
        </div>

        {listError && (
          <p className="mt-3 rounded-lg border border-red-900/50 bg-red-950/20 px-3 py-2.5 text-xs text-red-400">{S.lmUnavailable[lang]}</p>
        )}
        {opError && (
          <p className="mt-3 rounded-lg border border-orange-900/50 bg-orange-950/20 px-3 py-2.5 text-xs text-orange-400">{opError}</p>
        )}

        {listOpen && models && (
          <div className="mt-3">
            <p className="mb-3 text-xs text-zinc-500">{S.lmChatHint[lang]}</p>
            <ul className="space-y-1.5">
              {sorted.slice(0, SHOWN).map((m) => (
                <ModelRow key={m.key} m={m} a={actions} />
              ))}
            </ul>
            {models.length > SHOWN && (
              <button
                type="button"
                onClick={() => setShowAll(true)}
                className="mt-2 w-full cursor-pointer rounded-lg border border-zinc-800 py-2 text-xs font-medium text-zinc-300 transition-colors hover:border-zinc-600 hover:text-zinc-100"
              >
                {S.seeAll[lang].replace("{n}", String(models.length))}
              </button>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
