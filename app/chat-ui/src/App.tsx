import { useState, useCallback, useEffect, useRef } from "react";
import { Conversation, LmStatus, Message, ModelSelection } from "./types";
import { getHealth, providerDotFromHealth, sendChat, resetChat } from "./lib/api";
import { checkLmStudio } from "./lib/tauri-bridge";
import { loadConversations, saveConversations, conversationTitle } from "./lib/storage";
import { splitAnswerTrace } from "./lib/parse";
import TopBar from "./components/TopBar";
import Sidebar from "./components/Sidebar";
import ChatWindow from "./components/ChatWindow";
import InputArea from "./components/InputArea";
import SettingsModal from "./components/SettingsModal";
import { useLang } from "./LangContext";
import { UI } from "./i18n";

function newId(): string {
  return Date.now().toString(36) + Math.random().toString(36).slice(2);
}

const HEALTH_CHECK_MS = 3000;

/** Drop streaming placeholders left over from an interrupted session. */
function sanitize(conversations: Conversation[]): Conversation[] {
  return conversations.map((c) => ({
    ...c,
    messages: c.messages.filter((m) => !m.isStreaming),
  }));
}

export default function App() {
  const { lang } = useLang();
  const [conversations, setConversations] = useState<Conversation[]>(() =>
    sanitize(loadConversations())
  );
  const [activeId, setActiveId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [lmStatus, setLmStatus] = useState<LmStatus>("checking");
  const [backendStatus, setBackendStatus] = useState<LmStatus>("checking");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const conversationsRef = useRef(conversations);
  conversationsRef.current = conversations;

  // WebView2 can retain a user zoom level between sessions. Reset it on every
  // native launch so 100% is a product invariant, not a remembered preference.
  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window)) return;
    void import("@tauri-apps/api/webview")
      .then(({ getCurrentWebview }) => getCurrentWebview().setZoom(1))
      .catch(() => undefined);
  }, []);

  const active = conversations.find((c) => c.id === activeId) ?? null;

  // Persist history whenever it changes
  useEffect(() => {
    saveConversations(conversations);
  }, [conversations]);

  useEffect(() => {
    const check = async () => {
      try {
        const health = await getHealth();
        setBackendStatus(providerDotFromHealth(health));
      } catch {
        setBackendStatus("offline");
      }
      try {
        const online = await checkLmStudio();
        setLmStatus(online ? "online" : "offline");
      } catch {
        setLmStatus("offline");
      }
    };
    check();
    const id = setInterval(check, HEALTH_CHECK_MS);
    window.addEventListener("vietlaw:settings-applied", check);
    return () => {
      clearInterval(id);
      window.removeEventListener("vietlaw:settings-applied", check);
    };
  }, []);

  const updateMessage = useCallback(
    (convId: string, msgId: string, patch: Partial<Message>) => {
      setConversations((prev) =>
        prev.map((c) =>
          c.id === convId
            ? {
                ...c,
                updatedAt: Date.now(),
                messages: c.messages.map((m) => (m.id === msgId ? { ...m, ...patch } : m)),
              }
            : c
        )
      );
    },
    []
  );

  const handleSend = useCallback(
    async (content: string, attachedFiles?: string[], modelSelection?: ModelSelection) => {
      if (!content.trim() || isLoading) return;

      const userMsg: Message = {
        id: newId(),
        role: "user",
        content: content.trim(),
        timestamp: Date.now(),
        attachedFiles,
      };
      const assistantId = newId();
      const placeholder: Message = {
        id: assistantId,
        role: "assistant",
        content: "",
        isStreaming: true,
        timestamp: Date.now(),
      };

      // Create the conversation lazily on first message
      let convId = activeId;
      if (!convId || !conversationsRef.current.some((c) => c.id === convId)) {
        convId = newId();
        const conv: Conversation = {
          id: convId,
          title: conversationTitle(content),
          createdAt: Date.now(),
          updatedAt: Date.now(),
          messages: [userMsg, placeholder],
        };
        setConversations((prev) => [conv, ...prev]);
        setActiveId(convId);
      } else {
        setConversations((prev) =>
          prev.map((c) =>
            c.id === convId
              ? { ...c, updatedAt: Date.now(), messages: [...c.messages, userMsg, placeholder] }
              : c
          )
        );
      }

      setIsLoading(true);
      try {
        const response = await sendChat(content.trim(), modelSelection, convId);
        const isError =
          response.is_error === true ||
          response.verdict === "error" ||
          response.verdict === "Error" ||
          response.verdict === "Lỗi kỹ thuật";
        const code = response.answer.replace("[Error] ", "").trim();
        const known = code in UI.errorHelp ? UI.errorHelp[code as keyof typeof UI.errorHelp][lang] : null;
        const { body, trace } = isError
          ? { body: known ? `[Error] ${known}` : response.answer, trace: undefined }
          : splitAnswerTrace(response.answer);
        updateMessage(convId, assistantId, {
          content: body,
          trace,
          verdict: isError ? undefined : response.verdict,
          queryType: response.query_type,
          citations: isError ? [] : (response.citations ?? []),
          reason: isError ? undefined : (response.reason ?? undefined),
          isStreaming: false,
          isError,
        });
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        updateMessage(convId, assistantId, {
          content: msg.startsWith("[Error]") ? msg : "[Error] " + msg,
          isStreaming: false,
          isError: true,
          verdict: undefined,
          citations: [],
        });
      } finally {
        setIsLoading(false);
      }
    },
    [isLoading, activeId, updateMessage, lang]
  );

  const handleNewConversation = useCallback(() => {
    if (isLoading) return;
    setActiveId(null);
    setSidebarOpen(false);
    // AM1: do not POST /reset with an empty body — that would wipe every
    // server-side history, including conversations the user may switch back to.
    // A new UUID gets its own empty buffer on first /chat.
  }, [isLoading]);

  const handleSelectConversation = useCallback(
    (id: string) => {
      if (isLoading || id === activeId) {
        setSidebarOpen(false);
        return;
      }
      setActiveId(id);
      setSidebarOpen(false);
      // AM1: per-conversation histories live server-side keyed by this UUID.
      // Clearing on switch was a workaround for the module-level singleton and
      // is what caused resume amnesia. Do not reset here.
    },
    [isLoading, activeId]
  );

  const handleDeleteConversation = useCallback(
    (id: string) => {
      setConversations((prev) => prev.filter((c) => c.id !== id));
      resetChat(id);
      if (id === activeId) {
        setActiveId(null);
      }
    },
    [activeId]
  );

  return (
    <div className="flex flex-col h-screen bg-zinc-900 text-zinc-100 overflow-hidden">
      <TopBar
        onToggleSidebar={() => setSidebarOpen((o) => !o)}
        sidebarOpen={sidebarOpen}
        backendStatus={backendStatus}
        lmStatus={lmStatus}
      />
      <Sidebar
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        conversations={conversations}
        activeId={activeId}
        onNewConversation={handleNewConversation}
        onSelectConversation={handleSelectConversation}
        onDeleteConversation={handleDeleteConversation}
        onOpenSettings={() => {
          setSidebarOpen(false);
          setSettingsOpen(true);
        }}
      />
      {sidebarOpen && (
        <div
          className="fixed inset-x-0 bottom-0 top-11 bg-black/40 z-30 transition-opacity duration-300"
          onClick={() => setSidebarOpen(false)}
        />
      )}
      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} />

      {!active ? (
        <div className="flex flex-1 flex-col justify-center overflow-y-auto py-8">
          <InputArea onSend={handleSend} disabled={isLoading} isWelcome />
        </div>
      ) : (
        <>
          <ChatWindow messages={active.messages} />
          <InputArea onSend={handleSend} disabled={isLoading} />
        </>
      )}
    </div>
  );
}
