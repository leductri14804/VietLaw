import { getCurrentWindow } from "@tauri-apps/api/window";
import { useLang } from "../LangContext";
import { UI } from "../i18n";
import { LmStatus } from "../types";

interface Props {
  onToggleSidebar: () => void;
  sidebarOpen: boolean;
  backendStatus: LmStatus;
  lmStatus: LmStatus;
}

const DOT_CLASS: Record<LmStatus, string> = {
  checking: "bg-yellow-400 animate-pulse",
  online: "bg-emerald-400 shadow-[0_0_6px_1px_rgba(52,211,153,0.35)]",
  offline: "bg-red-500",
};

const IS_TAURI = "__TAURI_INTERNALS__" in window;

function WindowControls() {
  if (!IS_TAURI) return null;

  const appWindow = getCurrentWindow();
  return (
    <div className="flex h-full" aria-label="Window controls">
      <button onClick={() => void appWindow.minimize()} className="flex h-full w-12 items-center justify-center text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100" aria-label="Minimize">
        <svg viewBox="0 0 12 12" className="h-3 w-3" aria-hidden="true"><path d="M2 6.5h8" stroke="currentColor" /></svg>
      </button>
      <button onClick={() => void appWindow.toggleMaximize()} className="flex h-full w-12 items-center justify-center text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100" aria-label="Maximize or restore">
        <svg viewBox="0 0 12 12" className="h-3 w-3" aria-hidden="true"><rect x="2" y="2" width="8" height="8" fill="none" stroke="currentColor" /></svg>
      </button>
      <button onClick={() => void appWindow.close()} className="flex h-full w-12 items-center justify-center text-zinc-400 transition-colors hover:bg-red-600 hover:text-white" aria-label="Close">
        <svg viewBox="0 0 12 12" className="h-3 w-3" aria-hidden="true"><path d="m2 2 8 8m0-8-8 8" stroke="currentColor" /></svg>
      </button>
    </div>
  );
}

/** Native title bar, global controls, and passive service status. */
export default function TopBar({ onToggleSidebar, sidebarOpen, backendStatus, lmStatus }: Props) {
  const { lang, setLang } = useLang();
  const appWindow = IS_TAURI ? getCurrentWindow() : null;

  return (
    <>
      <header
        data-tauri-drag-region
        onDoubleClick={(event) => {
          if ((event.target as HTMLElement).closest("button")) return;
          if (appWindow) void appWindow.toggleMaximize();
        }}
        className="relative z-50 flex h-11 flex-shrink-0 items-center border-b border-zinc-800 bg-zinc-950"
      >
        <button
          onClick={onToggleSidebar}
          className="ml-1 flex h-10 w-11 items-center justify-center text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100"
          aria-label={sidebarOpen ? "Close sidebar" : "Open sidebar"}
          aria-expanded={sidebarOpen}
        >
          <svg width="16" height="12" viewBox="0 0 16 12" fill="none" aria-hidden="true">
            <rect width="16" height="2" rx="1" fill="currentColor" />
            <rect y="5" width="16" height="2" rx="1" fill="currentColor" />
            <rect y="10" width="16" height="2" rx="1" fill="currentColor" />
          </svg>
        </button>

        <div data-tauri-drag-region className="flex-1 self-stretch" />

        <div className="mr-4 hidden items-center gap-4 text-xs text-zinc-400 sm:flex" role="status">
          {([
            [UI.backendStatus[backendStatus][lang], backendStatus],
            [UI.lmStatus[lmStatus][lang], lmStatus],
          ] as const).map(([text, state], i) => (
            <span key={i} className="flex items-center gap-1.5">
              <span className={"h-1.5 w-1.5 flex-shrink-0 rounded-full " + DOT_CLASS[state]} aria-hidden="true" />
              {text}
            </span>
          ))}
        </div>

        <div className="mr-2 flex items-center rounded-lg border border-zinc-700/80 bg-zinc-900 p-0.5" role="group" aria-label="Language">
          <button onClick={() => setLang("vi")} className={"rounded-md px-2.5 py-1 text-xs font-semibold transition-colors " + (lang === "vi" ? "bg-zinc-700 text-zinc-100" : "text-zinc-500 hover:text-zinc-200")} aria-pressed={lang === "vi"}>Tiếng Việt</button>
          <button onClick={() => setLang("en")} className={"rounded-md px-2.5 py-1 text-xs font-semibold transition-colors " + (lang === "en" ? "bg-zinc-700 text-zinc-100" : "text-zinc-500 hover:text-zinc-200")} aria-pressed={lang === "en"}>English</button>
        </div>

        <WindowControls />
      </header>
    </>
  );
}
