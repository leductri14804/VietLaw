/**
 * Presentation-layer parsing for pipeline answers.
 * AL1: render ANSWER section only; REASONING/CITATIONS stay in trace for debug.
 * Unmarked answers fall back to whole body (minus PIPELINE VERDICT block).
 */

const SECTION_MARKER_RE = /(?:^|\n)\s*(REASONING:|ANSWER:|CITATIONS:)\s*/im;

const ANSWER_SECTION_RE =
  /ANSWER:\s*(.*?)(?=\n\n(?:CITATIONS:|CONFIDENCE:|GAPS:|PIPELINE VERDICT:)|\Z)/is;

const REASONING_SECTION_RE =
  /REASONING:\s*(.*?)(?=\n\n(?:ANSWER:|CITATIONS:|CONFIDENCE:|GAPS:|PIPELINE VERDICT:)|\Z)/is;

const CITATIONS_SECTION_RE =
  /CITATIONS:\s*(.*?)(?=\n\n(?:CONFIDENCE:|GAPS:|PIPELINE VERDICT:)|\Z)/is;

function splitPipelineVerdict(answer: string): { body: string; trace?: string } {
  const lines = answer.split("\n");
  const start = lines.findIndex((l) => l.trim() === "PIPELINE VERDICT:");
  if (start === -1) return { body: answer };

  let end = start + 1;
  while (end < lines.length && (lines[end].startsWith("  ") || lines[end].trim() === "")) {
    end++;
  }
  const trace = lines.slice(start, end).join("\n").trimEnd();
  const body = [...lines.slice(0, start), ...lines.slice(end)].join("\n").trim();
  return { body, trace: trace || undefined };
}

function extractAnswerSection(answer: string): string | null {
  const match = ANSWER_SECTION_RE.exec(answer);
  if (!match) return null;
  const text = match[1].trim();
  return text || null;
}

/**
 * Split pipeline answer into user-visible body and optional debug trace.
 * Marked answers: body = ANSWER section; trace = REASONING + CITATIONS + verdict.
 * Unmarked: body = full text minus PIPELINE VERDICT (legacy behaviour).
 */
export function splitAnswerTrace(answer: string): { body: string; trace?: string } {
  const raw = answer ?? "";
  if (!raw.trim()) return { body: raw };

  if (!SECTION_MARKER_RE.test(raw)) {
    return splitPipelineVerdict(raw);
  }

  const answerBody = extractAnswerSection(raw);
  if (!answerBody) {
    // Markers present but ANSWER empty/unparseable — never render blank
    return splitPipelineVerdict(raw);
  }

  const traceParts: string[] = [];

  const reasoningMatch = REASONING_SECTION_RE.exec(raw);
  if (reasoningMatch?.[1]?.trim()) {
    traceParts.push(reasoningMatch[1].trim());
  }

  const citationsMatch = CITATIONS_SECTION_RE.exec(raw);
  if (citationsMatch?.[1]?.trim()) {
    const cites = citationsMatch[1].trim();
    if (!/^\[CHUNK_[A-Za-z0-9_,\s\[\]]+\]$/.test(cites.replace(/\s/g, " ").trim())) {
      traceParts.push(cites);
    }
  }

  const { trace: verdictTrace } = splitPipelineVerdict(raw);
  if (verdictTrace) {
    traceParts.push(verdictTrace);
  }

  return {
    body: answerBody,
    trace: traceParts.length > 0 ? traceParts.join("\n\n") : undefined,
  };
}

/** Exported for tests — same boundary as api_server AR1 citation filter. */
export function extractAnswerSectionForDisplay(answer: string): string {
  if (!SECTION_MARKER_RE.test(answer)) return answer;
  return extractAnswerSection(answer) ?? answer;
}
