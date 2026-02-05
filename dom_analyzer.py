"""
DOM Analyzer Sub-agent - analyzes page content and answers questions.
"""
import time
import anthropic
from model_resolver import ModelResolver


class DOMAnalyzer:
    """Sub-agent that analyzes DOM and answers questions about page content."""

    def __init__(self, client: anthropic.Anthropic, resolver: ModelResolver):
        self.client = client
        self.resolver = resolver

    async def analyze(self, page_content: dict, query: str, screenshot_base64: str = None) -> str:
        """
        Analyze page content and answer a specific question.

        Args:
            page_content: Extracted page data (elements, text, etc.)
            query: What to find or analyze on the page
            screenshot_base64: Optional screenshot for visual analysis

        Returns:
            Answer to the query with relevant selectors/information
        """
        # Build context from page content
        context_parts = [
            f"URL: {page_content.get('url', 'unknown')}",
            f"Title: {page_content.get('title', 'unknown')}",
        ]

        # Add headings
        if page_content.get('headings'):
            context_parts.append("\nPage structure (headings):")
            for h in page_content['headings'][:15]:
                context_parts.append(f"  {h['level']}: {h['text']}")

        # Add interactive elements (capped)
        if page_content.get('elements'):
            context_parts.append("\nInteractive elements on page:")
            for el in page_content['elements'][:50]:
                parts = [f"{el['tag']}"]
                if el.get('text'):
                    parts.append(f'"{el["text"][:40]}"')
                if el.get('type'):
                    parts.append(f"type={el['type']}")
                if el.get('placeholder'):
                    parts.append(f'placeholder="{el["placeholder"][:40]}"')
                if el.get('href'):
                    parts.append(f"href={el['href'][:60]}")
                parts.append(f"selector: {el['selector']}")
                context_parts.append(f"  - {' | '.join(parts)}")

        # Add text preview (capped)
        if page_content.get('textPreview'):
            context_parts.append(f"\nPage text preview:\n{page_content['textPreview'][:1500]}")

        context = "\n".join(context_parts)

        # Build message content
        content = []

        # Add screenshot if available
        if screenshot_base64:
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": screenshot_base64
                }
            })

        content.append({
            "type": "text",
            "text": f"""Analyze this web page and answer the question.

PAGE DATA:
{context}

QUESTION: {query}

Instructions:
- If asked about finding an element, provide the exact selector to use
- If asked about page content, summarize what's relevant
- If the element/information is not found, say so clearly
- Be concise and actionable
- When providing selectors, prefer specific ones (id, data-testid, name) over generic ones"""
        })

        # Retry on 429 with backoff
        delays = [5, 10, 30]
        for attempt, delay in enumerate(delays + [None]):
            try:
                response = self.client.messages.create(
                    model=self.resolver.get("haiku"),
                    max_tokens=1000,
                    messages=[{"role": "user", "content": content}]
                )
                return response.content[0].text
            except anthropic.RateLimitError:
                if delay is None:
                    raise
                time.sleep(delay)
