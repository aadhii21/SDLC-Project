"""Atlassian Document Format helpers for Jira descriptions/comments."""


def adf_to_text(adf: dict) -> str:
    """Best-effort plain-text extraction from Atlassian Document Format --
    robust to descriptions edited by hand in the Jira UI."""
    if not adf:
        return ""
    parts = []

    def _walk(node):
        if isinstance(node, dict):
            if node.get("type") == "text" and "text" in node:
                parts.append(node["text"])
            for child in node.get("content", []):
                _walk(child)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(adf)
    return "\n".join(parts)


def text_to_adf(text: str) -> dict:
    """One paragraph per line, so multi-line descriptions keep their structure in Jira."""
    lines = text.strip().split("\n") or [""]
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": line}] if line else []}
            for line in lines
        ],
    }
