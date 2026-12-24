export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  /** True while the response is still being generated */
  isStreaming?: boolean;
  timestamp: number;
  /** True if the command threw an error */
  isError?: boolean;
  /** Filenames of attached documents (UI display only) */
  attachedFiles?: string[];
  /** Pipeline verdict (e.g. "VERIFIED", "FLAGGED") from the /chat response */
  verdict?: string;
  /** Query classification from the /chat response (legal / noise / ...) */
  queryType?: string;
  /** Raw reasoning/verification trace shown in the expandable section */
  trace?: string;
  /** Citation envelopes projected from retrieved_chunks */
  citations?: Citation[];
  /** BG3 reason line — primary.message under the badge; empty message hidden */
  reason?: ChatReason | null;
}

export interface Citation {
  display_id: string;
  so_hieu?: string | null;
  title?: string | null;
  doc_type?: string | null;
  authority?: string | null;
  date?: string | null;
  url?: string | null;
  tier?: number | null;
  pipeline?: string | null;
  /** Load-bearing: false/missing must not look like legal authority */
  citable: boolean;
  text_excerpt?: string | null;
  /** Derived force state; UNKNOWN/null must not imply force */
  hieu_luc_state?: string | null;
}

export interface ReasonEvidence {
  kind: string;
  label: string;
  value: string;
}

export interface ChatReasonItem {
  code: string;
  trigger: string;
  message: string;
  evidence?: ReasonEvidence[];
  severity?: string;
}

export interface ChatReason {
  primary?: ChatReasonItem | null;
  items?: ChatReasonItem[];
}

export interface Conversation {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  messages: Message[];
}

export type LmStatus = "checking" | "online" | "offline";

// ── Settings / runtime config (mirrors app/runtime_config.json) ──────────────

export interface ProviderConfig {
  api_key: string;
  model: string;
}

export interface GoogleConfig {
  api_keys: string[];
  model: string;
}

export interface LmStudioConfig {
  base_url: string;
  model: string;
  context_length: number;
  temperature: number;
  system_prompt: string;
  max_tokens: number;
  top_p: number;
  top_k: number;
  min_p: number;
  repeat_penalty: number;
  reasoning: "auto" | "on" | "off";
}

export type GoogleKeyStatus = "ok" | "invalid" | "limited" | "unreachable";

export type GoogleModelKind =
  | "general" | "image" | "video" | "audio" | "music" | "embedding" | "agent" | "special";

export interface GoogleModel {
  id: string;
  name: string;
  input_tokens: number | null;
  preview: boolean;
  /** Google's own grouping on its models page */
  kind: GoogleModelKind;
  generation: string | null;
  /** null = Google's price page did not say */
  free: boolean | null;
  /** Past its official shutdown date */
  retired: boolean;
}

export interface GoogleDiscovery {
  keys: Array<{ mask: string; status: GoogleKeyStatus }>;
  models: GoogleModel[];
}

/** Memory a local model needs at one context size (nothing is loaded for this). */
export interface LmEstimate {
  weights_bytes: number;
  cache_bytes: number | null;
  buffer_bytes: number;
  total_bytes: number;
  vram_total_bytes: number;
  ram_total_bytes: number;
  fit: "gpu" | "ram" | "too_big";
}

export interface AppConfig {
  providers: {
    groq: ProviderConfig;
    openrouter: ProviderConfig;
    google: GoogleConfig;
  };
  lmstudio: LmStudioConfig;
}

export interface LmModel {
  key: string;
  type: string;
  size_bytes: number | null;
  /** File name, when LM Studio lists the model by file */
  file: string | null;
  can_reason: boolean;
  display_name: string;
  publisher: string | null;
  params: string | null;
  quantization: string | null;
  max_context_length: number | null;
  loaded: boolean;
  instance_id: string | null;
  loaded_context_length: number | null;
}

export interface ChatApiResponse {
  answer: string;
  verdict: string;
  query_type: string;
  citations?: Citation[];
  /** AO1: true when body is a system failure, not a legal answer */
  is_error?: boolean;
  reason?: ChatReason | null;
}

export type ChatProvider = "auto" | "groq" | "openrouter" | "google" | "lmstudio";

export interface ModelSelection {
  provider: ChatProvider;
  model: string;
  label?: string;
}
