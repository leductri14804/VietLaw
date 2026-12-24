import { invoke } from "@tauri-apps/api/core";

/**
 * Check LM Studio health via local HTTP API.
 * Primary check: GET http://localhost:1234/v1/models must return HTTP 200.
 * Fallback: Tauri command check_lm_studio (local TCP probe) when fetch fails.
 *
 * Chat requests no longer go through this module — see lib/api.ts, which
 * talks to the FastAPI backend and returns the full {answer, verdict,
 * query_type, citations} payload.
 */
export async function checkLmStudio(): Promise<boolean> {
  const healthUrls = [
    "http://localhost:1234/v1/models",
    "http://127.0.0.1:1234/v1/models",
  ];

  for (const healthUrl of healthUrls) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 2500);
    try {
      const response = await fetch(healthUrl, {
        method: "GET",
        headers: { Accept: "application/json" },
        cache: "no-store",
        signal: controller.signal,
      });
      if (response.status === 200) {
        clearTimeout(timeout);
        return true;
      }
    } catch {
      // CORS/network false negative — fall through to the TCP probe.
    } finally {
      clearTimeout(timeout);
    }
  }

  try {
    return await invoke<boolean>("check_lm_studio");
  } catch {
    return false;
  }
}
