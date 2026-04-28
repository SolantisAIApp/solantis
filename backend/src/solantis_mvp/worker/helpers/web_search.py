from tavily import TavilyClient  # type: ignore[import-untyped]

from solantis_mvp.worker.config import settings

_client: TavilyClient | None = None


def _get_client() -> TavilyClient:
    global _client
    if _client is None:
        if settings.tavily_api_key is None:
            raise RuntimeError(
                'TAVILY_API_KEY is not set — required for web search'
            )
        _client = TavilyClient(api_key=settings.tavily_api_key)
    return _client


def tavily_search(query: str, max_results: int = 3) -> list[dict]:
    """Single web search via Tavily.

    Returns a list of {title, snippet, url} dicts (one per result).
    """
    response = _get_client().search(query=query, max_results=max_results)
    return [
        {
            'title': result.get('title'),
            'snippet': result.get('content'),
            'url': result.get('url'),
        }
        for result in response.get('results', [])
    ]
