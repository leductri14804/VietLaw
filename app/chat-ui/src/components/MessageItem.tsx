import { useMemo, useState } from "react";
import { Citation, Message } from "../types";
import { useLang } from "../LangContext";
import { UI } from "../i18n";
import ScalesLoader from "./ScalesLoader";
import {
  buildCitationIndex,
  citationUrlIsLinkable,
  resolveCitationToken,
} from "../lib/citations";

interface Props {
  message: Message;
}

function hieuLucLabel(state: string): string {
  switch (state) {
    case "EXPIRED_FULL":
      return "HẾT HIỆU LỰC";
    case "SUPERSEDED":
      return "KHÔNG CÒN PHÙ HỢP";
    case "EXPIRED_PARTIAL":
      return "Hết HL một phần";
    case "NOT_YET":
      return "Chưa có HL";
    case "SUSPENDED":
      return "Ngưng HL";
    case "IN_FORCE":
      return "Còn HL";
    default:
      return state;
  }
}

function CitationChip({ citation, token }: { citation: Citation; token: string }) {
  const [open, setOpen] = useState(false);
  const citable = citation.citable === true;
  const rawToken = token.replace(/^\[|\]$/g, "");
  const isChunkToken = /^CHUNK_\d+/i.test(rawToken);
  const label = citation.so_hieu?.trim() || (isChunkToken ? "" : token.trim());
  const linkable = citationUrlIsLinkable(citation.url);
  const hieu = citation.hieu_luc_state?.trim() || "";
  const expiredCritical = hieu === "EXPIRED_FULL" || hieu === "SUPERSEDED";
  const showHieu = Boolean(hieu) && hieu !== "UNKNOWN";
  const hieuText = showHieu ? hieuLucLabel(hieu) : "";

  const chipClass =
    "inline-flex items-center gap-1 px-1.5 rounded text-[11px] leading-[18px] font-medium border transition-colors cursor-pointer max-w-full align-[1px] " +
    (expiredCritical
      ? "bg-red-950/80 border-red-500 text-red-100 hover:bg-red-900 ring-1 ring-red-500/60"
      : citable
        ? "bg-amber-500/10 border-amber-500/40 text-amber-200 hover:bg-amber-500/20"
        : "bg-zinc-800/80 border-zinc-600/60 border-dashed text-zinc-400 hover:bg-zinc-800");

  return (
    <span className="inline max-w-full">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className={chipClass}
        title={
          expiredCritical
            ? `${hieuText} — không còn hiệu lực đầy đủ`
            : citable
              ? (citation.so_hieu?.trim() || "")
              : "tham khảo — không phải căn cứ pháp lý"
        }
        aria-expanded={open}
      >
        <span className="truncate">{citable || expiredCritical ? label : `ⓘ ${label}`}</span>
        {showHieu && (
          <span
            className={
              "shrink-0 text-[9px] font-bold uppercase tracking-wide " +
              (expiredCritical ? "text-red-300" : "text-zinc-400")
            }
          >
            {hieuText}
          </span>
        )}
        {!citable && !expiredCritical && (
          <span className="hidden sm:inline text-[9px] uppercase tracking-wide text-zinc-500">
            tham khảo
          </span>
        )}
      </button>
      {open && (
        <span className="block mt-1.5 mb-2 px-3 py-2 rounded-lg border border-zinc-700 bg-zinc-900/90 text-xs text-zinc-300 space-y-1.5 max-w-md">
          {expiredCritical && (
            <div className="text-red-300 font-semibold tracking-wide">
              {hieuText} — văn bản không còn hiệu lực đầy đủ
            </div>
          )}
          {!citable && !expiredCritical && (
            <div className="text-orange-300/90 font-medium">
              tham khảo — không phải căn cứ pháp lý
            </div>
          )}
          {showHieu && !expiredCritical && (
            <div>
              <span className="text-zinc-500">Hiệu lực: </span>
              <span className="text-zinc-200">{hieuText}</span>
            </div>
          )}
          {citation.so_hieu && (
            <div>
              <span className="text-zinc-500">Số hiệu: </span>
              {linkable ? (
                <a
                  href={citation.url!}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-amber-300 underline underline-offset-2 hover:text-amber-200"
                >
                  {citation.so_hieu}
                </a>
              ) : (
                <span className="text-zinc-200">{citation.so_hieu}</span>
              )}
            </div>
          )}
          {citation.title && (
            <div>
              <span className="text-zinc-500">Tiêu đề: </span>
              <span className="text-zinc-200">{citation.title}</span>
            </div>
          )}
          {citation.authority && (
            <div>
              <span className="text-zinc-500">Cơ quan: </span>
              <span className="text-zinc-200">{citation.authority}</span>
            </div>
          )}
          {citation.date && (
            <div>
              <span className="text-zinc-500">Ngày: </span>
              <span className="text-zinc-200">{citation.date}</span>
            </div>
          )}
          {citation.doc_type && (
            <div>
              <span className="text-zinc-200">{citation.doc_type}</span>
            </div>
          )}
          {linkable && citation.url && !citation.so_hieu && (
            <div>
              <a
                href={citation.url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-amber-300 underline underline-offset-2 hover:text-amber-200 break-all"
              >
                {citation.url}
              </a>
            </div>
          )}
          {!linkable && citation.url && (
            <div className="text-zinc-500 break-all">
              URL (không liên kết — soft-404): {citation.url}
            </div>
          )}
          {citation.text_excerpt && (
            <div className="pt-1 border-t border-zinc-800 text-zinc-400 leading-5 whitespace-pre-wrap">
              {citation.text_excerpt}
            </div>
          )}
        </span>
      )}
    </span>
  );
}

function renderInline(
  text: string,
  citationIndex?: Map<string, Citation>
): React.ReactNode {
  const tokenRe = /(\*\*(.+?)\*\*|\*(.+?)\*|`([^`]+)`|\[CHUNK_[A-Za-z0-9_]+\])/g;
  const parts: React.ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let key = 0;
  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push(<span key={key++}>{text.slice(lastIndex, match.index)}</span>);
    }
    if (match[0].startsWith("[CHUNK_") && citationIndex) {
      const inner = match[0].slice(1, -1);
      const cite = resolveCitationToken(inner, citationIndex);
      if (cite) {
        parts.push(<CitationChip key={key++} citation={cite} token={match[0]} />);
      } else {
        parts.push(<span key={key++}>{match[0]}</span>);
      }
    } else if (match[2] !== undefined) {
      parts.push(<strong key={key++} className="font-semibold text-zinc-100">{match[2]}</strong>);
    } else if (match[3] !== undefined) {
      parts.push(<em key={key++} className="italic text-zinc-300">{match[3]}</em>);
    } else if (match[4] !== undefined) {
      parts.push(
        <code key={key++} className="px-1 py-0.5 rounded bg-zinc-700 text-xs font-mono text-zinc-200">
          {match[4]}
        </code>
      );
    } else {
      parts.push(<span key={key++}>{match[0]}</span>);
    }
    lastIndex = match.index + match[0].length;
  }
  if (lastIndex < text.length) {
    parts.push(<span key={key++}>{text.slice(lastIndex)}</span>);
  }
  return <>{parts}</>;
}

function renderLines(
  text: string,
  keyBase: number,
  citationIndex?: Map<string, Citation>
): React.ReactNode[] {
  const lines = text.split("\n");
  const nodes: React.ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith("### ")) {
      nodes.push(
        <h3 key={keyBase + i} className="font-serif text-base font-semibold text-zinc-100 mt-4 mb-1.5">
          {renderInline(line.slice(4), citationIndex)}
        </h3>
      );
    } else if (line.startsWith("## ")) {
      nodes.push(
        <h2 key={keyBase + i} className="font-serif text-lg font-semibold text-zinc-100 mt-5 mb-1.5">
          {renderInline(line.slice(3), citationIndex)}
        </h2>
      );
    } else if (line.startsWith("# ")) {
      nodes.push(
        <h1 key={keyBase + i} className="font-serif text-xl font-bold text-zinc-100 mt-5 mb-2">
          {renderInline(line.slice(2), citationIndex)}
        </h1>
      );
    } else if (/^[-*] /.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*] /.test(lines[i])) {
        items.push(lines[i].slice(2));
        i++;
      }
      nodes.push(
        <ul key={"ul" + keyBase + i} className="space-y-1 my-2 pl-1">
          {items.map((item, ii) => (
            <li key={ii} className="text-zinc-200 flex gap-2.5">
              <span className="text-amber-500/70 flex-shrink-0 select-none mt-px">§</span>
              <span className="min-w-0">{renderInline(item, citationIndex)}</span>
            </li>
          ))}
        </ul>
      );
      continue;
    } else if (/^\d+\. /.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+\. /.test(lines[i])) {
        items.push(lines[i].replace(/^\d+\. /, ""));
        i++;
      }
      nodes.push(
        <ol
          key={"ol" + keyBase + i}
          className="list-decimal list-outside ml-5 space-y-1 my-2 marker:text-amber-500/70"
        >
          {items.map((item, ii) => (
            <li key={ii} className="text-zinc-200 pl-1">
              {renderInline(item, citationIndex)}
            </li>
          ))}
        </ol>
      );
      continue;
    } else if (/^-{3,}$/.test(line.trim())) {
      nodes.push(<hr key={keyBase + i} className="border-zinc-800 my-3" />);
    } else if (line.trim() === "") {
      nodes.push(<div key={keyBase + i} className="h-2.5" />);
    } else {
      nodes.push(
        <div key={keyBase + i} className="leading-7">
          {renderInline(line, citationIndex)}
        </div>
      );
    }
    i++;
  }
  return nodes;
}

function renderMarkdown(
  text: string,
  citationIndex?: Map<string, Citation>
): React.ReactNode[] {
  const codeBlockRe = /```([\w]*)\n([\s\S]*?)```/g;
  const nodes: React.ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let blockKey = 0;
  while ((match = codeBlockRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(...renderLines(text.slice(lastIndex, match.index), blockKey * 1000, citationIndex));
      blockKey++;
    }
    nodes.push(
      <pre
        key={"code" + blockKey++}
        className="bg-zinc-900 rounded-lg p-3 my-2 overflow-x-auto text-xs font-mono text-zinc-200 border border-zinc-800"
      >
        <code>{match[2]}</code>
      </pre>
    );
    lastIndex = match.index + match[0].length;
  }
  if (lastIndex < text.length) {
    nodes.push(...renderLines(text.slice(lastIndex), blockKey * 1000, citationIndex));
  }
  return nodes;
}

// ── Verdict badge ─────────────────────────────────────────────────────────────

function verdictStyle(verdict: string): { cls: string; labelKey: keyof typeof UI.verdict } | null {
  const v = verdict.toUpperCase();
  if (!v || v === "UNKNOWN" || v === "UNCLASSIFIED") return null;
  if (
    v.includes("KHÔNG TÌM THẤY") ||
    v.includes("NOT_FOUND") ||
    v.includes("NOT FOUND") ||
    v.includes("NOT IN SOURCES")
  ) {
    return { cls: "text-sky-300 border-sky-300/30 bg-sky-300/5", labelKey: "notFound" };
  }
  if (
    v.includes("MỘT PHẦN") ||
    v.includes("PARTIAL") ||
    v.includes("WITH GAPS")
  ) {
    return { cls: "text-yellow-300 border-yellow-300/30 bg-yellow-300/5", labelKey: "partial" };
  }
  if (
    v.includes("KHÔNG TRẢ LỜI") ||
    v.includes("OUTSIDE LEGAL") ||
    v.includes("NOISE_BYPASS") ||
    v.includes("NOISE BYPASS")
  ) {
    return { cls: "text-zinc-300 border-zinc-300/30 bg-zinc-300/5", labelKey: "outsideLegal" };
  }
  if (v.includes("VERIFIED") || v.includes("PASS") || v === "ĐÃ KIỂM CHỨNG") {
    return { cls: "text-emerald-400 border-emerald-400/30 bg-emerald-400/5", labelKey: "verified" };
  }
  if (v.includes("LỖI KỸ THUẬT") || v.includes("ERROR") || v === "LỖI") {
    return { cls: "text-red-400 border-red-400/30 bg-red-400/5", labelKey: "error" };
  }
  // AO2: verifier never ran — not the same as content "Review needed"
  if (
    v.includes("CHƯA THỂ KIỂM CHỨNG") ||
    v.includes("UNVERIFIED") ||
    v.includes("VERIFICATION UNAVAILABLE")
  ) {
    return { cls: "text-rose-300 border-rose-300/30 bg-rose-300/5", labelKey: "unverified" };
  }
  if (
    v.includes("CẦN RÀ SOÁT") ||
    v.includes("CẦN XEM LẠI") ||
    v.includes("REVIEW NEEDED") ||
    v.includes("FLAGGED")
  ) {
    return { cls: "text-orange-400 border-orange-400/30 bg-orange-400/5", labelKey: "flagged" };
  }
  return { cls: "text-orange-400 border-orange-400/30 bg-orange-400/5", labelKey: "flagged" };
}

function stripErrorPrefix(text: string): string {
  return text.replace(/^\[Error\]\s*/i, "").trim() || text;
}

function SystemErrorPanel({ content }: { content: string }) {
  const { lang } = useLang();
  return (
    <div
      className="rounded-lg border border-red-500/45 bg-red-950/50 px-4 py-3 space-y-2"
      role="alert"
    >
      <div className="text-red-300 text-xs font-semibold tracking-wide uppercase">
        {UI.systemError.title[lang]}
      </div>
      <p className="text-red-100/90 text-sm whitespace-pre-wrap break-words leading-6">
        {stripErrorPrefix(content)}
      </p>
      <p className="text-zinc-500 text-xs leading-5">{UI.systemError.hint[lang]}</p>
    </div>
  );
}

function VerdictBadge({ verdict }: { verdict: string }) {
  const { lang } = useLang();
  const style = verdictStyle(verdict);
  if (!style) return null;
  const label = UI.verdict[style.labelKey]?.[lang] ?? verdict;
  return (
    <span
      className={
        "inline-flex items-center gap-1.5 px-2 py-0.5 rounded border text-[10px] font-semibold tracking-wide " +
        style.cls
      }
      title={verdict}
    >
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" className="w-3 h-3">
        {style.labelKey === "verified" ? (
          <polyline points="20 6 9 17 4 12" />
        ) : style.labelKey === "partial" ? (
          <>
            <line x1="12" y1="6" x2="12" y2="13" />
            <circle cx="12" cy="18" r="0.5" fill="currentColor" />
          </>
        ) : style.labelKey === "notFound" ? (
          <>
            <circle cx="11" cy="11" r="7" />
            <line x1="16.5" y1="16.5" x2="21" y2="21" />
          </>
        ) : style.labelKey === "outsideLegal" ? (
          <>
            <circle cx="12" cy="12" r="9" />
            <line x1="5" y1="12" x2="19" y2="12" />
          </>
        ) : (
          <>
            <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
            <line x1="12" y1="9" x2="12" y2="13" />
            <line x1="12" y1="17" x2="12.01" y2="17" />
          </>
        )}
      </svg>
      {label}
    </span>
  );
}

// ── Expandable reasoning trace ────────────────────────────────────────────────

function ReasonLine({ reason }: { reason: NonNullable<Message["reason"]> }) {
  const primary = reason.primary?.message?.trim() || "";
  if (!primary) return null;
  const extras = (reason.items || [])
    .map((item) => (item.message || "").trim())
    .filter((msg) => msg && msg !== primary);
  const [open, setOpen] = useState(false);
  return (
    <div className="mb-2 max-w-xl">
      <p className="text-xs text-zinc-400 leading-5">{primary}</p>
      {extras.length > 0 && (
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="mt-0.5 text-zinc-500 hover:text-zinc-300"
          aria-expanded={open}
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.5"
            className={"w-3 h-3 transition-transform " + (open ? "rotate-90" : "")}
          >
            <polyline points="9 18 15 12 9 6" />
          </svg>
        </button>
      )}
      {open && extras.length > 0 && (
        <div className="mt-1 space-y-1">
          {extras.map((msg, i) => (
            <p key={i} className="text-xs text-zinc-500 leading-5">
              {msg}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

function stripChunkIdsFromTrace(trace: string): string {
  return trace
    .replace(/\[CHUNK_[A-Za-z0-9_]+\]/g, "")
    .replace(/\bCHUNK_[A-Za-z0-9_]+\b/g, "")
    .replace(/[ \t]{2,}/g, " ");
}

function stripCitationTokensFromRefusal(text: string): string {
  return text
    .replace(/\s*(?:,\s*)?\[CHUNK_[A-Za-z0-9_]+\]/g, "")
    .replace(/\s+([.,;:!?])/g, "$1");
}

function ReasoningTrace({ trace }: { trace: string }) {
  const { lang } = useLang();
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-3 rounded-lg border border-zinc-800 bg-zinc-900/40 overflow-hidden">
      <button
        onClick={() => setOpen((o) => !o)}
        className="w-full flex items-center gap-2 px-3 py-2 text-xs text-zinc-400 hover:text-zinc-200 hover:bg-zinc-800/50 transition-colors cursor-pointer"
        aria-expanded={open}
      >
        <svg
          viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"
          strokeLinecap="round" strokeLinejoin="round"
          className={"w-3 h-3 transition-transform duration-200 " + (open ? "rotate-90" : "")}
        >
          <polyline points="9 18 15 12 9 6" />
        </svg>
        <span className="font-medium tracking-wide">{UI.reasoningTrace[lang]}</span>
      </button>
      {open && (
        <pre className="px-4 pb-3 pt-1 text-xs font-mono text-zinc-400 whitespace-pre-wrap break-words leading-5 border-t border-zinc-800/60">
          {stripChunkIdsFromTrace(trace).split("\n").map((line, i) => (
            <div key={i} className={
              line.includes("VERIFIED") && !line.toLowerCase().includes("partial") ? "text-emerald-400" :
              line.toLowerCase().includes("partial") ? "text-yellow-300" :
              line.includes("FLAGGED") || line.includes("FAIL") ? "text-orange-400" : undefined
            }>{line}</div>
          ))}
        </pre>
      )}
    </div>
  );
}

// ── Message bubbles ───────────────────────────────────────────────────────────

function UserMessage({ message }: { message: Message }) {
  return (
    <div className="flex justify-end">
      <div className="max-w-[78%] space-y-1.5">
        {message.attachedFiles && message.attachedFiles.length > 0 && (
          <div className="flex flex-wrap gap-1 justify-end">
            {message.attachedFiles.map((f) => (
              <span key={f} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-zinc-800/80 text-xs text-zinc-400">
                <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="w-3 h-3 flex-shrink-0">
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <polyline points="14 2 14 8 20 8" />
                </svg>
                {f}
              </span>
            ))}
          </div>
        )}
        <div className="px-4 py-2.5 rounded-2xl rounded-tr-sm bg-zinc-800 border border-zinc-700/60 text-zinc-100 text-[15px] leading-7 whitespace-pre-wrap break-words">
          {message.content}
        </div>
      </div>
    </div>
  );
}

function AssistantMessage({ message }: { message: Message }) {
  const pending = message.isStreaming && !message.content;
  const isNoise = message.queryType === "noise";
  const refusalStyle = message.verdict ? verdictStyle(message.verdict) : null;
  const isNotFound = refusalStyle?.labelKey === "notFound";
  const citationIndex = useMemo(
    () => buildCitationIndex(isNotFound ? [] : message.citations),
    [isNotFound, message.citations]
  );
  const visibleContent = isNotFound
    ? stripCitationTokensFromRefusal(message.content)
    : message.content;
  return (
    <div className="flex items-start gap-3.5">
      <div className="flex-shrink-0 w-8 h-8 rounded-lg bg-gradient-to-br from-amber-500/90 to-amber-700 flex items-center justify-center mt-0.5 shadow-md shadow-amber-950/40">
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="w-4 h-4 text-zinc-950">
          <line x1="12" y1="3" x2="12" y2="21" />
          <path d="M5 6h14" />
          <path d="M5 6 2.5 12a3 3 0 0 0 5 0L5 6z" />
          <path d="M19 6l-2.5 6a3 3 0 0 0 5 0L19 6z" />
          <path d="M9 21h6" />
        </svg>
      </div>
      <div className="flex-1 min-w-0 pt-0.5">
        {/* AO1: errors get no verdict badge — badge is for legal outcomes only */}
        {message.verdict && !isNoise && !message.isStreaming && !message.isError && (
          <div className="mb-1.5">
            <VerdictBadge verdict={message.verdict} />
          </div>
        )}
        {message.reason && !isNoise && !message.isStreaming && !message.isError && (
          <ReasonLine reason={message.reason} />
        )}
        {pending ? (
          <ScalesLoader />
        ) : message.isError ? (
            <SystemErrorPanel content={visibleContent} />
          ) : (
            <div className="text-[15px] leading-7 text-zinc-200">
              {renderMarkdown(visibleContent, citationIndex)}
          </div>
        )}
        {message.trace && !message.isStreaming && !message.isError && (
          <ReasoningTrace trace={message.trace} />
        )}
      </div>
    </div>
  );
}

export default function MessageItem({ message }: Props) {
  return message.role === "user" ? <UserMessage message={message} /> : <AssistantMessage message={message} />;
}
