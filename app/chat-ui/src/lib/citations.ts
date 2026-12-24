import type { Citation } from "../types";

const DEAD_URL_MARKERS = ["tim-van-ban?keyword=", "Keyword="] as const;

/** Soft-404 search URLs must never be clickable (pilot 5/5 confirmed). */
export function citationUrlIsLinkable(url: string | null | undefined): boolean {
  if (!url || typeof url !== "string") return false;
  const cleaned = url.trim();
  if (!cleaned) return false;
  return !DEAD_URL_MARKERS.some((marker) => cleaned.includes(marker));
}

export function buildCitationIndex(citations: Citation[] | undefined): Map<string, Citation> {
  const map = new Map<string, Citation>();
  if (!citations) return map;
  for (const cite of citations) {
    if (!cite?.display_id) continue;
    map.set(cite.display_id, cite);
    // Also index bare CHUNK_n → full id so [CHUNK_7] resolves when answer uses short form.
    const bare = cite.display_id.match(/^(CHUNK_\d+)/);
    if (bare && !map.has(bare[1])) {
      map.set(bare[1], cite);
    }
  }
  return map;
}

export function resolveCitationToken(
  token: string,
  index: Map<string, Citation>
): Citation | undefined {
  const cleaned = token.trim();
  if (!cleaned) return undefined;
  return index.get(cleaned) ?? index.get(cleaned.replace(/^\[|\]$/g, ""));
}
