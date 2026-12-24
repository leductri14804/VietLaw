from __future__ import annotations

import httpx
from mcp.server.fastmcp import FastMCP

# Must match the host/port uvicorn binds in api_server.py
API_BASE = "http://127.0.0.1:8000"

mcp = FastMCP("vn-law-search")


@mcp.tool()
async def search_legal_corpus(query: str, top_k: int = 5) -> str:
    """
    Search the Vietnamese legal corpus (vn_law collection, 519,967 documents).

    Uses the full 11-step RAG pipeline:
      - 4096-dim Qwen3-Embedding-8B dense + BM25 hybrid retrieval
      - Qwen3-Reranker-8B reranking
      - Gemini Flash generation with structured faithfulness verification

    Returns a researched answer with embedded CHUNK_ID citations and a
    faithfulness verdict (SUPPORTED / PARTIALLY_SUPPORTED / NOT_SUPPORTED).

    NOTE: Calls are stateful — conversation history accumulates across calls in
    the running api_server process. Call reset_conversation() before starting an
    independent query session to clear accumulated context.

    Args:
        query: Legal question or topic in Vietnamese or English.
        top_k: Advisory — the pipeline uses its own configured reranker top-N.
               Pass a higher value here to signal intent; actual pipeline top-k
               is controlled by RERANKER_TOP_N in rag.py.
    """
    async with httpx.AsyncClient(timeout=600.0) as client:
        resp = await client.post(
            f"{API_BASE}/chat",
            json={"question": query},
        )
        resp.raise_for_status()
        data = resp.json()

    answer = data.get("answer", "(no answer)")
    verdict = data.get("verdict", "unknown")
    query_type = data.get("query_type", "unknown")

    return (
        f"[verdict={verdict}] [type={query_type}]\n\n"
        f"{answer}"
    )


@mcp.tool()
async def reset_conversation() -> str:
    """
    Reset the RAG pipeline conversation history.

    Call this before starting a new independent query session to prevent
    context from a previous session influencing the current one.
    Clears all server-side conversation buffers (empty-body POST).
    Per-conversation histories live in api_server; MCP still uses the
    shared __legacy__ slot unless a conversation_id is sent.
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(f"{API_BASE}/reset")
        resp.raise_for_status()
    return "Conversation history cleared."


if __name__ == "__main__":
    mcp.run()
