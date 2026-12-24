import { AppConfig, ChatApiResponse, GoogleDiscovery, LmEstimate, LmModel, ModelSelection } from "../types";

/**
 * Backend API client. The base URL is user-configurable (Settings → Connection)
 * and stored in localStorage so the same build can point at a local backend
 * today or a hosted one (e.g. Vercel) later.
 */

const API_BASE_KEY = "lawchat.apiBase";
export const DEFAULT_API_BASE = "http://127.0.0.1:8000";

export function getApiBase(): string {
  try {
    return localStorage.getItem(API_BASE_KEY)?.trim() || DEFAULT_API_BASE;
  } catch {
    return DEFAULT_API_BASE;
  }
}

export function setApiBase(url: string): void {
  try {
    const cleaned = url.trim().replace(/\/+$/, "");
    if (cleaned && cleaned !== DEFAULT_API_BASE) {
      localStorage.setItem(API_BASE_KEY, cleaned);
    } else {
      localStorage.removeItem(API_BASE_KEY);
    }
  } catch {
    /* localStorage unavailable — non-fatal */
  }
}

async function request<T>(
  path: string,
  init?: RequestInit & { timeoutMs?: number }
): Promise<T> {
  const { timeoutMs, ...rest } = init ?? {};
  const controller = new AbortController();
  const timer = timeoutMs ? setTimeout(() => controller.abort(), timeoutMs) : null;
  try {
    const response = await fetch(getApiBase() + path, {
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      signal: controller.signal,
      ...rest,
    });
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      const detail =
        body && typeof body === "object" && "error" in body
          ? String((body as { error: unknown }).error)
          : `HTTP ${response.status}`;
      throw new ApiError(detail, response.status, body);
    }
    return body as T;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(message: string, status: number, body: unknown) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

// ── Chat ──────────────────────────────────────────────────────────────────────

export async function sendChat(
  question: string,
  modelSelection?: ModelSelection,
  conversationId?: string
): Promise<ChatApiResponse> {
  // /chat is synchronous and can take 10–60s; allow a generous window.
  return request<ChatApiResponse>("/chat", {
    method: "POST",
    body: JSON.stringify({
      question,
      model_selection: modelSelection,
      conversation_id: conversationId,
    }),
    // A local model that spills into normal memory can need many minutes.
    timeoutMs: modelSelection?.provider === "lmstudio" ? 1_800_000 : 300_000,
  });
}

export async function resetChat(conversationId?: string): Promise<void> {
  try {
    await request("/reset", {
      method: "POST",
      body: JSON.stringify(conversationId ? { conversation_id: conversationId } : {}),
      timeoutMs: 10_000,
    });
  } catch {
    /* backend offline — history reset will happen on next start */
  }
}

export async function getHealth(): Promise<{
  status: string;
  providers: Record<
    string,
    {
      status: "unknown" | "ok" | "error";
      last_ok_at: string | null;
      last_error_at: string | null;
      last_error: string | null;
    }
  >;
}> {
  return request("/health", { timeoutMs: 3_000 });
}

/** Map passive /health providers → UI dot. Green only when all four are ok. */
export function providerDotFromHealth(health: {
  providers?: Record<string, { status?: string }>;
}): "checking" | "online" | "offline" {
  if (!health.providers) return "online";
  const roles = [
    "groq_classify",
    "openrouter_embed",
    "google_generate",
    "groq_verify",
  ] as const;
  const statuses = roles.map(
    (role) => health.providers?.[role]?.status ?? "unknown"
  );
  if (statuses.some((s) => s === "error")) return "offline";
  if (statuses.every((s) => s === "ok")) return "online";
  return "checking"; // unknown → not green
}

export async function checkBackend(): Promise<boolean> {
  try {
    await getHealth();
    return true;
  } catch {
    return false;
  }
}

// ── Settings ──────────────────────────────────────────────────────────────────

export async function getConfig(): Promise<AppConfig> {
  return request<AppConfig>("/config", { timeoutMs: 10_000 });
}

export async function saveConfig(config: AppConfig): Promise<AppConfig> {
  return request<AppConfig>("/config", {
    method: "PUT",
    body: JSON.stringify(config),
    timeoutMs: 15_000,
  });
}

// ── LM Studio model management (proxied through the backend) ─────────────────

export async function getLmModels(): Promise<LmModel[]> {
  const body = await request<{ models: LmModel[] }>("/lmstudio/models", {
    timeoutMs: 15_000,
  });
  return body.models;
}

export async function getGoogleModels(refresh: boolean): Promise<GoogleDiscovery> {
  return request<GoogleDiscovery>(`/google/models?refresh=${refresh}`, { timeoutMs: 30_000 });
}

export async function estimateLmMemory(
  model: string,
  contextLength: number,
  sizeBytes: number | null
): Promise<LmEstimate> {
  const q = new URLSearchParams({ model, context_length: String(contextLength) });
  if (sizeBytes) q.set("size_bytes", String(sizeBytes));
  return request<LmEstimate>(`/lmstudio/estimate?${q}`, { timeoutMs: 30_000 });
}

export interface LmLoadResult {
  status: "loaded" | "already_loaded" | "confirm_required" | "busy" | "error";
  model?: string;
  loaded_models?: string[];
  error?: string;
}

export async function loadLmModel(
  model: string,
  contextLength: number | undefined,
  confirm: boolean
): Promise<LmLoadResult> {
  try {
    return await request<LmLoadResult>("/lmstudio/load", {
      method: "POST",
      body: JSON.stringify({ model, context_length: contextLength, confirm }),
      timeoutMs: 300_000,
    });
  } catch (err) {
    // 409 carries a structured body (confirm_required / busy) — surface it.
    if (err instanceof ApiError && err.body && typeof err.body === "object") {
      return err.body as LmLoadResult;
    }
    throw err;
  }
}

export async function unloadLmModel(instanceId: string): Promise<LmLoadResult> {
  try {
    return await request<LmLoadResult>("/lmstudio/unload", {
      method: "POST",
      body: JSON.stringify({ instance_id: instanceId }),
      timeoutMs: 60_000,
    });
  } catch (err) {
    if (err instanceof ApiError && err.body && typeof err.body === "object") {
      return err.body as LmLoadResult;
    }
    throw err;
  }
}
