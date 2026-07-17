"""Detect casual chat vs new tasks vs revision in Telegram.

FSM must NOT route by default. Explicit revision cues only;
everything else goes to Executive / chat / new run.
"""

from __future__ import annotations

import re

from app.adapters.telegram.product_capabilities import is_capability_question

# Explicit edit cues only — never bare «сделай» / «проведи».
_REVISION_HINTS = re.compile(
    r"(измени|добавь|убери|короче|длиннее|переделай|исправь|подробн|детальн|"
    r"стиль|структур|раздел|объ[её]м|таблиц|названи)",
    re.IGNORECASE,
)

_STYLE_REVISION = re.compile(
    r"(не\s+используй|не\s+пиши|без\s+англ|"
    r"на\s+русск|по-русски|"
    r"английск|"
    r"только\s+русск|"
    r"переведи|"
    r"замени)",
    re.IGNORECASE,
)

_DELIVERABLE_MARKERS = (
    "кп",
    "коммерческ",
    "презентац",
    "отчет",
    "отчёт",
    "стратег",
    "бриф",
    "proposal",
    "offer",
    "swot",
    "roadmap",
    "бенчмарк",
)

_TASK_TOPIC_MARKERS = (
    "анализ",
    "исследован",
    "конкурент",
    "сравн",
    "обзор",
    "исследован",
    "research",
    "benchmark",
    "позиционир",
    "медиаплан",
    "контент-план",
    "контент план",
)

_NEW_TASK_VERBS = re.compile(
    r"^(сделай|подготовь|составь|напиши|собери|сформируй|разработай|"
    r"проведи|запусти|начни|построй|создай|выполн)\s+",
    re.IGNORECASE,
)

_NEW_TASK_FOR_CLIENT = re.compile(r"\s+для\s+\S", re.IGNORECASE)

_PRODUCT_FEEDBACK = re.compile(
    r"(отвечай\s+текстом|в\s+чат|не\s+делай\s+файл|без\s+документ|"
    r"легк(ие|ое|ий)\s+вопрос|прост(ые|ой)\s+вопрос)",
    re.IGNORECASE,
)

_QUESTION_START = re.compile(
    r"^\s*(какой|какая|какое|какие|сколько|когда|где|что|кто|чей|чья|"
    r"почему|зачем|как|можно\s+ли|есть\s+ли|"
    r"о\s+ч[её]м|про\s+что|"
    r"подскажи|скажи|расскажи|"
    r"what|how|when|where|who|why|which)\b",
    re.IGNORECASE,
)

_META_CHAT = re.compile(
    r"^\s*(о\s+ч[её]м\s+ты|ты\s+о\s+ч[её]м|какой\s+результат|"
    r"что\s+ты\s+(имел|имела|имел\s+в\s+виду)|"
    r"о\s+ч[её]м\s+речь|что\s+происходит|"
    r"ты\s+здесь|привет)\b",
    re.IGNORECASE,
)

_CONVERSATIONAL_TOPIC = re.compile(
    r"(погод|прогноз|температур|осадк|ветер|"
    r"который\s+час|сколько\s+времени|какое\s+время|какой\s+день|какое\s+число|"
    r"курс|доллар|евро|биткоин|"
    r"новост|"
    r"ты\s+кто|кто\s+ты|"
    r"как\s+дела|спасибо|пожалуйста)",
    re.IGNORECASE,
)

_NEWS_QUESTION = re.compile(
    r"("
    r"новост|"
    r"что\s+нового|"
    r"что\s+(сегодня\s+)?происходит|"
    r"свеж(ие|их)\s+новост|"
    r"\bheadlines?\b|\bnews\b"
    r")",
    re.IGNORECASE,
)

_FX_QUESTION = re.compile(
    r"("
    r"курс\s*(доллара|евро|usd|eur|\$|бакса|валют)|"
    r"(доллар|евро|usd|eur|\$).{0,32}(курс|руб|стоит|к\s+(доллар|евро|usd|eur))|"
    r"(доллар|евро|usd|eur).{0,24}к\s+(доллар|евро|usd|eur)|"
    r"сколько\s+.{0,24}(доллар|евро)|"
    r"usd\s*/?\s*(rub|eur)|eur\s*/?\s*(rub|usd)"
    r")",
    re.IGNORECASE,
)

_WEATHER_QUESTION = re.compile(r"(погод|прогноз|температур|осадк)", re.IGNORECASE)

_ATTACHMENT_TRANSFORM = re.compile(
    r"("
    r"переделай|адаптируй|перепиши|переработай|переведи|"
    r"сделай\s+(из|на\s+основе|по\s+образцу|такой\s+же)|"
    r"такой\s+же|"
    r"по\s+(этому|приложенн|образцу)|"
    r"как\s+(на|в)\s+(этом|эт(ой|ом)|фото|скрине)|"
    r"воспроизвед|воссозд|"
    r"(пришли|отправь|сделай|подготовь).{0,40}(ворд|docx|word)|"
    r"\b(ворд(ом|е)?|docx)\b|"
    r"\s+под\s+\S|\s+для\s+\S"
    r")",
    re.IGNORECASE,
)

_LOOK_UP_FOLLOWUP = re.compile(
    r"(сам\s+посмотри|посмотри\s+сам|найди\s+сам|проверь\s+сам|поищи)",
    re.IGNORECASE,
)

_CITY_IN = re.compile(r"\s+в\s+([А-Яа-яA-Za-z\-\s]{2,40}?)(?:\s*$|[?.!,])", re.IGNORECASE)

# «а в Димитровграде» after a weather question — elliptical city follow-up
_WEATHER_CITY_FOLLOWUP = re.compile(
    r"^\s*а\s+(?:что\s+)?(?:с\s+погодой\s+)?в\s+([А-Яа-яA-Za-z\-\s]{2,40}?)\s*[?.!]?\s*$",
    re.IGNORECASE,
)


def is_new_deliverable_task(text: str) -> bool:
    """Backward-compatible alias: document deliverable requests."""
    return is_new_task(text) and (
        any(m in text.casefold() for m in _DELIVERABLE_MARKERS)
        or bool(_NEW_TASK_FOR_CLIENT.search(text))
    )


def is_new_task(text: str) -> bool:
    """Fresh work request — must start a new Executive run, not revise."""
    normalized = text.strip()
    if len(normalized) < 4:
        return False
    lowered = normalized.casefold()
    if re.search(r"заведи\s+клиент", lowered):
        return True
    # «переделай под Яндекс» / «адаптируй для Сбера» — новая адаптация, не правка стиля
    if re.search(r"(переделай|адаптируй|перепиши|переработай).{0,40}(под|для)\s+\S", lowered):
        return True
    # «сделай такой же документ вордом» / recreate from attachment
    if re.search(
        r"(такой\s+же|по\s+(этому|образцу)|воспроизвед|воссозд).{0,48}"
        r"(документ|файл|ворд|docx|pdf|презентац)",
        lowered,
    ):
        return True
    if re.search(
        r"(сделай|подготовь|пришли|отправь).{0,40}(ворд|docx|word)",
        lowered,
    ):
        return True
    # «сделай короче» / «сделай кп короче» — правка текущего, не новая задача
    if _looks_like_revision_of_current(lowered) and not _NEW_TASK_FOR_CLIENT.search(normalized):
        return False
    if _NEW_TASK_VERBS.search(normalized) and _NEW_TASK_FOR_CLIENT.search(normalized):
        return True
    if _NEW_TASK_VERBS.search(normalized) and any(m in lowered for m in _DELIVERABLE_MARKERS):
        return True
    if _NEW_TASK_VERBS.search(normalized) and any(m in lowered for m in _TASK_TOPIC_MARKERS):
        return True
    if any(m in lowered for m in _DELIVERABLE_MARKERS) and (
        " для " in lowered or lowered.startswith("кп ")
    ):
        return True
    # «анализ конкурентов Яндекса» without leading verb
    if any(m in lowered for m in _TASK_TOPIC_MARKERS) and len(normalized) >= 12:
        return True
    return False


def is_attachment_transform_request(text: str) -> bool:
    """User sent a file and asks to rewrite/adapt it into a deliverable."""
    normalized = (text or "").strip()
    if len(normalized) < 3:
        return False
    if is_new_task(normalized):
        return True
    return bool(_ATTACHMENT_TRANSFORM.search(normalized))


def is_product_feedback_message(text: str) -> bool:
    return bool(_PRODUCT_FEEDBACK.search(text or ""))


def is_simple_chat_message(text: str) -> bool:
    """Casual dialog / FAQ — reply in chat, never start document pipeline."""
    normalized = (text or "").strip()
    if len(normalized) < 3:
        return False
    if is_new_task(normalized):
        return False
    lowered = normalized.casefold()
    if any(marker in lowered for marker in _DELIVERABLE_MARKERS):
        return False
    if is_capability_question(normalized):
        return True
    if _META_CHAT.search(normalized):
        return True
    if _LOOK_UP_FOLLOWUP.search(normalized):
        return True
    if _FX_QUESTION.search(normalized) or _CONVERSATIONAL_TOPIC.search(lowered):
        return True
    if _QUESTION_START.search(normalized):
        return True
    if "?" in normalized and not _looks_like_revision_of_current(lowered):
        return True
    return False


def is_contextual_revision_message(text: str) -> bool:
    """True only when the message explicitly asks to edit the last deliverable."""
    normalized = text.strip()
    if len(normalized) < 4:
        return False
    if is_new_task(normalized):
        return False
    if is_simple_chat_message(normalized):
        return False
    if is_product_feedback_message(normalized):
        return False
    if is_capability_question(normalized):
        return False
    if _STYLE_REVISION.search(normalized):
        return True
    return bool(_REVISION_HINTS.search(normalized))


def should_revise_last_deliverable(
    text: str,
    *,
    has_prior_deliverable: bool,
    has_attachments: bool = False,
) -> bool:
    """Opt-in revision only — never default free-text to edit previous file."""
    if not has_prior_deliverable:
        return False
    if has_attachments:
        # Attachment + «переделай под …» is a new adaptation task, not last-file edit.
        return False
    return is_contextual_revision_message(text)


def _normalize_weather_city(city: str) -> str | None:
    city = (city or "").strip()
    if not city:
        return None
    lowered = city.casefold()
    known = {
        "димитровграде": "Димитровград",
        "димитровград": "Димитровград",
        "волгограде": "Волгоград",
        "волгоград": "Волгоград",
        "москве": "Москва",
        "москва": "Москва",
        "санкт-Петербурге": "Санкт-Петербург",
        "петербурге": "Санкт-Петербург",
        "спб": "Санкт-Петербург",
        "махачкале": "Махачкала",
        "махачкала": "Махачкала",
        "махачкал": "Махачкала",
        "казани": "Казань",
        "казань": "Казань",
        "сочи": "Сочи",
        "екатеринбурге": "Екатеринбург",
        "екатеринбург": "Екатеринбург",
        "новосибирске": "Новосибирск",
        "новосибирск": "Новосибирск",
        "краснодаре": "Краснодар",
        "краснодар": "Краснодар",
        "самара": "Самара",
        "самаре": "Самара",
        "ульяновске": "Ульяновск",
        "ульяновск": "Ульяновск",
    }
    if lowered in known:
        return known[lowered]
    # Common Russian locative → nominative patterns (do NOT bare-strip one letter).
    if lowered.endswith("граде") and len(city) > 6:
        return city[:-1]  # ...град
    if lowered.endswith("ске") and len(city) > 5:
        return city[:-1]  # ...ск
    if lowered.endswith("але") and len(city) > 5:
        return city[:-1] + "а"  # Махачкале → Махачкала
    if lowered.endswith("ове") and len(city) > 5:
        return city[:-1]  # ...ов
    if lowered.endswith("ине") and len(city) > 5:
        return city[:-1]  # ...ин
    if lowered.endswith("ые") and len(city) > 5:
        return city[:-1] + "ы"  # rare
    # Keep original form for geocoder (handles «махачкале» better than «махачкал»).
    return city


def extract_weather_city(text: str) -> str | None:
    if not _WEATHER_QUESTION.search(text or ""):
        return None
    match = _CITY_IN.search(text)
    if not match:
        return None
    return _normalize_weather_city(match.group(1))


def prior_was_weather_turn(previous_user_input: str | None) -> bool:
    """True when the previous user message was a weather question or city follow-up."""
    if not previous_user_input:
        return False
    if extract_weather_city(previous_user_input) is not None:
        return True
    return bool(_WEATHER_CITY_FOLLOWUP.match(previous_user_input.strip()))


def extract_weather_followup_city(
    text: str,
    previous_user_input: str | None,
) -> str | None:
    """Resolve «а в Димитровграде» when the prior turn was about weather."""
    if not prior_was_weather_turn(previous_user_input):
        return None
    match = _WEATHER_CITY_FOLLOWUP.match((text or "").strip())
    if not match:
        return None
    return _normalize_weather_city(match.group(1))


def _looks_like_revision_of_current(lowered: str) -> bool:
    modifiers = (
        "короче",
        "длиннее",
        "другой",
        "заново",
        "переделай",
        "исправь",
        "измени",
        "убери",
        "добавь",
        "подробн",
        "детальн",
    )
    return any(mod in lowered for mod in modifiers)
