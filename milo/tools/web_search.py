from ddgs import DDGS
from ddgs.exceptions import DDGSException

from milo.safety import RISK_LOW, approve, redact, tool


@tool(risk=RISK_LOW)
def web_search(query: str, max_results: int = 5) -> str:
    """Search the live web using DuckDuckGo and return formatted results."""
    query = redact(query)[:512]
    max_results = min(10, max(1, max_results))
    approve(f"Send search query to DuckDuckGo? {query!r}")
    try:
        with DDGS(timeout=10) as ddgs:
            results = list(
                ddgs.text(query, max_results=max_results, backend="duckduckgo")
            )

        if not results:
            return f"No web results found for query: '{query}'. The search engine may be temporarily rate-limiting requests."

        formatted = []
        for idx, r in enumerate(results, 1):
            title = r.get("title", "No Title")
            href = r.get("href", "")
            body = r.get("body", "")
            formatted.append(f"{idx}. **{title}**\n   URL: {href}\n   Snippet: {body}")

        return "\n\n".join(formatted)

    except DDGSException:
        return f"Web search temporarily unavailable or rate-limited by provider for query: '{query}'."
