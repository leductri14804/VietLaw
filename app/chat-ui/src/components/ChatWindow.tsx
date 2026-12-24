import { useEffect, useRef, useCallback } from "react";
import { Message } from "../types";
import MessageItem from "./MessageItem";

interface Props {
  messages: Message[];
}

export default function ChatWindow({ messages }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  // Track whether the user has scrolled up — don't hijack their scroll position
  const isNearBottom = useRef(true);

  const checkNearBottom = useCallback(() => {
    const el = containerRef.current;
    if (!el) return;
    isNearBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  }, []);

  // Scroll to bottom when messages change, but only if already near bottom
  useEffect(() => {
    if (isNearBottom.current) {
      bottomRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages]);

  // Also scroll to bottom immediately on first render / new conversation
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "instant" });
    isNearBottom.current = true;
  }, [
    // Reset when conversation resets (first message id changes)
    // eslint-disable-next-line react-hooks/exhaustive-deps
    messages[0]?.id,
  ]);

  return (
    <div
      ref={containerRef}
      onScroll={checkNearBottom}
      className="flex-1 overflow-y-auto"
    >
      <div className="max-w-3xl mx-auto px-4 pt-8 pb-4 space-y-6">
        {messages.map((msg) => (
          <MessageItem key={msg.id} message={msg} />
        ))}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
