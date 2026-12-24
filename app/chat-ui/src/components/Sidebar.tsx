import { Conversation } from "../types";
import { useLang } from "../LangContext";
import { UI } from "../i18n";
import BrandMark from "./BrandMark";

interface Props {
  open: boolean;
  onClose: () => void;
  conversations: Conversation[];
  activeId: string | null;
  onNewConversation: () => void;
  onSelectConversation: (id: string) => void;
  onDeleteConversation: (id: string) => void;
  onOpenSettings: () => void;
}

function formatDay(ts: number, lang: string): string {
  return new Date(ts).toLocaleDateString(lang === "vi" ? "vi-VN" : "en-US", {
    month: "short",
    day: "numeric",
  });
}

export default function Sidebar({
  open,
  onClose,
  conversations,
  activeId,
  onNewConversation,
  onSelectConversation,
  onDeleteConversation,
  onOpenSettings,
}: Props) {
  const { lang } = useLang();
  const sorted = [...conversations].sort((a, b) => b.updatedAt - a.updatedAt);

  return (
    <aside
      className={[
        "fixed top-11 left-0 h-[calc(100%-2.75rem)] w-72 bg-zinc-950 border-r border-zinc-800 z-40 shadow-2xl",
        "flex flex-col",
        "transform-gpu transition-transform duration-300 ease-out will-change-transform",
        open ? "translate-x-0" : "-translate-x-full",
      ].join(" ")}
    >
      {/* Header */}
      <div className="flex items-center justify-between px-4 h-12 border-b border-zinc-800 flex-shrink-0">
        <div className="flex items-center gap-2.5">
          <BrandMark className="h-7 w-7" />
          <span className="font-display text-[15px] font-semibold text-zinc-100 tracking-tight">
            VietLaw
          </span>
        </div>
        <button
          onClick={onClose}
          className="w-7 h-7 rounded flex items-center justify-center text-zinc-500 hover:text-zinc-200 hover:bg-zinc-800 transition-colors cursor-pointer"
          aria-label="Close sidebar"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" className="w-4 h-4">
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        </button>
      </div>

      {/* New conversation */}
      <div className="p-3 flex-shrink-0">
        <button
          onClick={onNewConversation}
          className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-lg text-sm text-zinc-200 hover:text-zinc-50 bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 hover:border-amber-600/40 transition-colors cursor-pointer"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="w-4 h-4 flex-shrink-0 text-amber-500/90">
            <line x1="12" y1="5" x2="12" y2="19" />
            <line x1="5" y1="12" x2="19" y2="12" />
          </svg>
          {UI.newConversation[lang]}
        </button>
      </div>

      {/* History */}
      <div className="flex-1 overflow-y-auto px-3 pb-2 min-h-0">
        <p className="text-[11px] font-semibold uppercase tracking-widest text-zinc-600 px-2 pt-1 pb-2">
          {UI.history[lang]}
        </p>
        {sorted.length === 0 ? (
          <p className="text-xs text-zinc-600 px-2">{UI.noHistory[lang]}</p>
        ) : (
          <ul className="space-y-0.5">
            {sorted.map((c) => (
              <li key={c.id} className="group relative">
                <button
                  onClick={() => onSelectConversation(c.id)}
                  className={
                    "w-full text-left pl-3 pr-16 py-2 rounded-lg text-sm truncate transition-colors cursor-pointer " +
                    (c.id === activeId
                      ? "bg-zinc-800 text-zinc-100"
                      : "text-zinc-400 hover:text-zinc-200 hover:bg-zinc-900")
                  }
                  title={c.title}
                >
                  {c.title || "…"}
                </button>
                <span className="absolute right-8 top-1/2 -translate-y-1/2 text-[10px] text-zinc-600 group-hover:opacity-0 transition-opacity pointer-events-none">
                  {formatDay(c.updatedAt, lang)}
                </span>
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    onDeleteConversation(c.id);
                  }}
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 w-6 h-6 rounded flex items-center justify-center text-zinc-600 hover:text-red-400 hover:bg-zinc-800 opacity-0 group-hover:opacity-100 transition-opacity cursor-pointer"
                  aria-label={UI.deleteConversation[lang]}
                  title={UI.deleteConversation[lang]}
                >
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="w-3.5 h-3.5">
                    <polyline points="3 6 5 6 21 6" />
                    <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                  </svg>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Settings */}
      <div className="p-3 border-t border-zinc-800 flex-shrink-0">
        <button
          onClick={onOpenSettings}
          className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-lg text-sm text-zinc-400 hover:text-zinc-100 hover:bg-zinc-900 transition-colors cursor-pointer"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="w-4 h-4 flex-shrink-0">
            <circle cx="12" cy="12" r="3" />
            <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
          </svg>
          {UI.settings.title[lang]}
        </button>
      </div>
    </aside>
  );
}
