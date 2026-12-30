import asyncio
import logging
from google import genai
from google.genai import types

from config import GEMINI_API_KEY
from core.ai_config import (
    AI_MODEL,
    FORBIDDEN_EMOJIS,
    MAX_HISTORY_MESSAGES,
    get_system_instruction,
    sanitize_output_text,
)
from core.web_search import search_web_sync, should_search

logger = logging.getLogger(__name__)

_client: genai.Client | None = None

_SAFETY_SETTINGS = [
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
        threshold=types.HarmBlockThreshold.BLOCK_NONE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
        threshold=types.HarmBlockThreshold.BLOCK_NONE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
        threshold=types.HarmBlockThreshold.BLOCK_NONE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
        threshold=types.HarmBlockThreshold.BLOCK_NONE,
    ),
]


def _get_client() -> genai.Client:
    global _client
    if _client is None:
        if not GEMINI_API_KEY:
            raise RuntimeError("GEMINI_API_KEY is missing.")
        _client = genai.Client(api_key=GEMINI_API_KEY)
    return _client


def _sanitize_reply(text: str) -> str:
    cleaned = text or ""
    for emoji in FORBIDDEN_EMOJIS:
        cleaned = cleaned.replace(emoji, "")
    cleaned = sanitize_output_text(cleaned)
    lines = [" ".join(line.split()) for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def build_ai_contents(
    history: list,
    current_message: str,
    search_context: str = "",
) -> list[types.Content]:
    valid_messages: list[tuple[str, str]] = []

    for message in history:
        role = message.get("role")
        content = message.get("content")
        if role not in ("user", "assistant"):
            continue
        if not isinstance(content, str) or not content.strip():
            continue
        valid_messages.append((role, content.strip()))

    valid_messages = valid_messages[-MAX_HISTORY_MESSAGES:]

    contents: list[types.Content] = []
    for role, content in valid_messages:
        gemini_role = "user" if role == "user" else "model"
        contents.append(
            types.Content(
                role=gemini_role,
                parts=[types.Part.from_text(text=content)],
            )
        )

    current_clean = current_message.strip()
    enriched_message = current_clean
    if search_context:
        enriched_message = (
            f"{current_clean}\n\n"
            f"[اطلاعات تازه از جست‌وجوی اینترنت — با لحن خودت استفاده کن و مستقیم کپی نکن]:\n"
            f"{search_context}"
        )

    if (
        contents
        and contents[-1].role == "user"
        and contents[-1].parts[0].text == current_clean
    ):
        if search_context:
            contents[-1] = types.Content(
                role="user",
                parts=[types.Part.from_text(text=enriched_message)],
            )
    else:
        contents.append(
            types.Content(
                role="user",
                parts=[types.Part.from_text(text=enriched_message)],
            )
        )

    return contents


def _generate_sync(
    contents: list[types.Content],
    model_name: str,
    system_instruction: str,
) -> str:
    client = _get_client()
    response = client.models.generate_content(
        model=model_name,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction.strip(),
            safety_settings=_SAFETY_SETTINGS,
            temperature=0.85,
        ),
    )
    return _sanitize_reply(response.text or "")


async def generate_response(
    user_message: str,
    user_id: int,
    history: list,
    force_search: bool = False,
    hostility_level: str = "normal",
) -> str:
    search_context = ""
    if force_search or should_search(user_message):
        logger.info("Running dual web search (cloro+Tavily) for user %s", user_id)
        search_context = await asyncio.to_thread(search_web_sync, user_message)

    model_name = (AI_MODEL or "").strip() or "gemini-3.5-flash-lite"
    contents = build_ai_contents(history, user_message, search_context=search_context)
    system_instruction = get_system_instruction(
        user_id=user_id,
        hostility_level=hostility_level,
    )

    try:
        reply = await asyncio.to_thread(
            _generate_sync,
            contents,
            model_name,
            system_instruction,
        )
    except Exception as e:
        if search_context:
            logger.warning("Retrying without search_context after error: %s", e)
            plain_contents = build_ai_contents(history, user_message, search_context="")
            reply = await asyncio.to_thread(
                _generate_sync,
                plain_contents,
                model_name,
                system_instruction,
            )
        else:
            raise

    cleaned_reply = _sanitize_reply(reply)
    return cleaned_reply or "پاسخی از مدل دریافت نشد."
