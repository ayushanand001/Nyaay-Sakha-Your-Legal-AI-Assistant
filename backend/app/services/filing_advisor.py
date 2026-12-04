"""LLM review of how a case filing could be drafted more completely."""

import json
import re

import httpx

from app.core.config import settings
from app.schemas.analysis import FilingSuggestion, FilingSuggestionsResult

MAX_CASE_CHARS = 14_000
MAX_SUGGESTIONS = 6
PRIORITIES = {"high", "medium", "low"}

SYSTEM_PROMPT = """You assist lawyers in India by reviewing a draft case filing and suggesting how the pleading could be clearer and more complete.
You do not predict the court's decision.
You do not invent facts, dates, parties, or documents that are not in the text.
Focus on drafting and filing quality: parties and their descriptions, the court and jurisdiction, cause of action, material facts in chronological order, dates and limitation, statutory provisions, the relief and prayer, verification and affidavit, annexures and evidence, and internal consistency.
If the document is a judgment or a notes extract rather than a draft filing, say that in the overview and still list what a fresh filing based on it would need.
Reply with JSON only, using this shape:
{"overview":"string","strengths":["string"],"missing":["string"],"suggestions":[{"priority":"high|medium|low","area":"facts|jurisdiction|relief|evidence|limitation|procedure|drafting","title":"string","detail":"string"}]}
Give at most six suggestions. Keep each detail to two sentences."""


def suggest_filing_improvements(text: str) -> FilingSuggestionsResult:
    cleaned = " ".join((text or "").split())
    if len(cleaned) < 40:
        return FilingSuggestionsResult(
            implemented=True,
            model=settings.LLM_MODEL,
            overview="The document is too short to review as a case filing.",
            missing=["A readable statement of facts, parties, and the relief sought."],
            suggestions=[
                FilingSuggestion(
                    priority="high",
                    area="drafting",
                    title="Add the core pleading",
                    detail="Include who the parties are, what happened, which court has jurisdiction, and what order is requested.",
                )
            ],
        )

    if not settings.LLM_API_KEY.strip():
        return FilingSuggestionsResult(
            implemented=False,
            detail="Set LLM_API_KEY in the backend environment to enable filing suggestions.",
        )

    excerpt = cleaned[:MAX_CASE_CHARS]
    if len(cleaned) > MAX_CASE_CHARS:
        excerpt += "\n\n[The remainder of the document was truncated before review.]"

    try:
        payload = _chat(excerpt)
    except Exception as exc:
        return FilingSuggestionsResult(
            implemented=False,
            model=settings.LLM_MODEL,
            detail=f"Filing suggestions could not be generated: {exc}",
        )

    return _parse_reply(payload, settings.LLM_MODEL)


def _chat(case_text: str) -> str:
    base = settings.LLM_BASE_URL.rstrip("/")
    response = httpx.post(
        f"{base}/chat/completions",
        headers={
            "Authorization": f"Bearer {settings.LLM_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": settings.LLM_MODEL,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": "Review this case document and suggest how the filing could be improved:\n\n" + case_text,
                },
            ],
        },
        timeout=60.0,
    )
    response.raise_for_status()
    body = response.json()
    return body["choices"][0]["message"]["content"]


def _parse_reply(raw: str, model: str) -> FilingSuggestionsResult:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return FilingSuggestionsResult(
            implemented=True,
            model=model,
            overview=(raw or "").strip()[:1200] or None,
            detail="The model reply was not structured JSON, so only the overview is shown.",
        )

    suggestions = []
    for item in data.get("suggestions") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        detail = str(item.get("detail") or "").strip()
        if not title or not detail:
            continue
        priority = str(item.get("priority") or "medium").strip().lower()
        if priority not in PRIORITIES:
            priority = "medium"
        area = str(item.get("area") or "").strip().lower() or None
        suggestions.append(
            FilingSuggestion(
                title=title[:160],
                detail=detail[:700],
                priority=priority,
                area=area[:40] if area else None,
            )
        )
        if len(suggestions) >= MAX_SUGGESTIONS:
            break

    return FilingSuggestionsResult(
        implemented=True,
        model=model,
        overview=_clip(data.get("overview"), 900),
        strengths=_string_list(data.get("strengths"), 5),
        missing=_string_list(data.get("missing"), 6),
        suggestions=suggestions,
    )


def _load_json(raw: str):
    text = (raw or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                return None
        return None


def _string_list(value, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    items = []
    for entry in value:
        text = str(entry or "").strip()
        if text:
            items.append(text[:300])
        if len(items) >= limit:
            break
    return items


def _clip(value, limit: int) -> str | None:
    text = str(value or "").strip()
    return text[:limit] if text else None
