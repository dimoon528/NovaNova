"""Cheap local replies / live fact fetchers for Telegram chat.

Greetings and weather stay deterministic. FX and news are fetched as facts
for the chat LLM — not as canned one-liners.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote_plus

import httpx

from app.adapters.telegram.chat_intent import (
    _FX_QUESTION,
    _NEWS_QUESTION,
    extract_weather_city,
)

logger = logging.getLogger(__name__)

_GREETING_RE = re.compile(
    r"^\s*(привет|здравствуй|здравствуйте|хай|hello|hi|hey|добрый\s+(день|вечер|утро)|доброе\s+утро)[\s!.]*$",
    re.IGNORECASE,
)

# WMO weather interpretation codes → short Russian labels
_WMO_RU: dict[int, str] = {
    0: "ясно",
    1: "преимущественно ясно",
    2: "переменная облачность",
    3: "пасмурно",
    45: "туман",
    48: "изморозь",
    51: "морось",
    53: "морось",
    55: "сильная морось",
    61: "небольшой дождь",
    63: "дождь",
    65: "сильный дождь",
    66: "ледяной дождь",
    67: "сильный ледяной дождь",
    71: "небольшой снег",
    73: "снег",
    75: "сильный снег",
    77: "снежные зёрна",
    80: "ливень",
    81: "ливень",
    82: "сильный ливень",
    85: "снежный ливень",
    86: "сильный снежный ливень",
    95: "гроза",
    96: "гроза с градом",
    99: "гроза с сильным градом",
}


async def maybe_local_reply(user_input: str) -> str | None:
    """Deterministic short-circuit only for greetings and weather.

    FX questions intentionally return None — they go through the chat LLM
    with live CBR facts injected (see fetch_fx_live_context).
    """
    text = (user_input or "").strip()
    if not text:
        return None
    if _GREETING_RE.match(text):
        return "Привет! Чем могу помочь?"
    city = extract_weather_city(text)
    if city is not None:
        return await _fetch_weather_reply(city)
    return None


def is_fx_question(user_input: str) -> bool:
    return bool(_FX_QUESTION.search(user_input or ""))


def is_news_question(user_input: str) -> bool:
    return bool(_NEWS_QUESTION.search(user_input or ""))


async def fetch_live_chat_context(user_input: str) -> str | None:
    """Aggregate live facts (FX, news, …) for the chat LLM."""
    parts: list[str] = []
    fx = await fetch_fx_live_context(user_input)
    if fx:
        parts.append(fx)
    news = await fetch_news_live_context(user_input)
    if news:
        parts.append(news)
    return "\n\n".join(parts) if parts else None


async def fetch_fx_live_context(user_input: str) -> str | None:
    """CBR rates as facts for the chat model. None if not an FX question / fetch failed."""
    if not is_fx_question(user_input):
        return None
    rates = await _fetch_cbr_rates()
    if rates is None:
        return None
    return _format_fx_context(rates)


async def fetch_news_live_context(user_input: str) -> str | None:
    """Recent headlines for news questions. None if not news / fetch failed."""
    if not is_news_question(user_input):
        return None
    query = _news_search_query(user_input)
    headlines = await _fetch_google_news_headlines(query, limit=8)
    if not headlines:
        return None
    lines = [
        f"Live news headlines for query «{query}» (fetched just now):",
    ]
    for idx, item in enumerate(headlines, start=1):
        title = item.get("title") or ""
        source = item.get("source") or ""
        link = item.get("link") or ""
        suffix = f" — {source}" if source else ""
        link_part = f" | {link}" if link else ""
        lines.append(f"{idx}. {title}{suffix}{link_part}")
    lines.append(
        "Summarize the most relevant 3–6 items for the user in natural Russian. "
        "Do not invent events that are not in this list. Mention sources briefly."
    )
    return "\n".join(lines)


def format_fx_fallback_reply(user_input: str, *, context: str | None = None) -> str | None:
    """Last-resort FX answer when LLM gateway is unavailable."""
    if not is_fx_question(user_input):
        return None
    rates = _parse_context_rates(context) if context else None
    if rates is None:
        return (
            "Не удалось быстро получить курсы ЦБ. "
            "Проверьте на cbr.ru или в приложении банка."
        )
    return _format_fx_answer(user_input, rates)


def format_news_fallback_reply(*, context: str | None) -> str | None:
    """Last-resort news digest when LLM gateway is unavailable."""
    if not context or "Live news headlines" not in context:
        return None
    lines: list[str] = []
    for raw in context.splitlines():
        match = re.match(r"^\d+\.\s+(.+)$", raw.strip())
        if match:
            lines.append(f"• {match.group(1).split(' | ')[0].strip()}")
        if len(lines) >= 5:
            break
    if not lines:
        return None
    return "Свежие заголовки:\n" + "\n".join(lines)


def _news_search_query(user_input: str) -> str:
    text = (user_input or "").strip()
    # «новости в Москве» / «в москве» → Москва
    in_place = re.search(
        r"\b(?:в|по)\s+([А-Яа-яA-Za-z\-]+(?:\s+[А-Яа-яA-Za-z\-]+)?)\s*[?.!]?\s*$",
        text,
        re.IGNORECASE,
    )
    if in_place:
        place = in_place.group(1).strip(" .,!?")
        if place and place.casefold() not in {"сегодня", "мире", "стране", "россии"}:
            return place
    cleaned = re.sub(
        r"(какие|какая|какой|сегодня|сейчас|пожалуйста|подскажи|расскажи)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ?.!,")
    return cleaned or "Россия"


async def _fetch_google_news_headlines(query: str, *, limit: int = 8) -> list[dict[str, str]]:
    url = (
        "https://news.google.com/rss/search?"
        f"q={quote_plus(query)}&hl=ru&gl=RU&ceid=RU:ru"
    )
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            response = await client.get(url, headers={"User-Agent": "NOVA-chat/1.0"})
            response.raise_for_status()
            return _parse_rss_items(response.text, limit=limit)
    except Exception as exc:
        logger.warning("news RSS fetch failed | query=%s error=%s", query, exc)
        return []


def _parse_rss_items(xml_text: str, *, limit: int) -> list[dict[str, str]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    items: list[dict[str, str]] = []
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if not title:
            continue
        source = ""
        if " - " in title:
            title, source = title.rsplit(" - ", 1)
            title, source = title.strip(), source.strip()
        source_el = item.find("source")
        if source_el is not None and (source_el.text or "").strip():
            source = (source_el.text or "").strip()
        items.append({"title": title, "link": link, "source": source})
        if len(items) >= limit:
            break
    return items


async def _fetch_cbr_rates() -> dict[str, float] | None:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get("https://www.cbr-xml-daily.ru/daily_json.js")
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
            valute = payload.get("Valute") or {}
            usd = float(valute["USD"]["Value"])
            eur = float(valute["EUR"]["Value"])
            return {"usd_rub": usd, "eur_rub": eur, "usd_eur": usd / eur, "eur_usd": eur / usd}
    except Exception as exc:
        logger.warning("local FX fetch failed: %s", exc)
        return None


def _format_fx_context(rates: dict[str, float]) -> str:
    return (
        "Live FX facts (official CBR rates for today, source cbr-xml-daily.ru):\n"
        f"- USD/RUB: {rates['usd_rub']:.4f}\n"
        f"- EUR/RUB: {rates['eur_rub']:.4f}\n"
        f"- USD/EUR (cross = USD/RUB ÷ EUR/RUB): {rates['usd_eur']:.4f}\n"
        f"- EUR/USD (cross): {rates['eur_usd']:.4f}\n"
        "Use these numbers. Answer the user's exact pair/question in natural Russian."
    )


def _format_fx_answer(user_input: str, rates: dict[str, float]) -> str:
    q = (user_input or "").casefold()
    wants_usd = bool(re.search(r"доллар|usd|\$|бакс", q))
    wants_eur = bool(re.search(r"евро|eur", q))
    cross = wants_usd and wants_eur
    if cross or re.search(r"к\s+(доллар|евро|usd|eur)", q):
        return (
            f"По ЦБ РФ: доллар {rates['usd_rub']:.2f} ₽, евро {rates['eur_rub']:.2f} ₽; "
            f"кросс доллар/евро ≈ {rates['usd_eur']:.4f}."
        )
    if wants_eur and not wants_usd:
        return f"Курс евро ЦБ РФ сейчас: {rates['eur_rub']:.2f} ₽."
    if wants_usd:
        return f"Курс доллара ЦБ РФ сейчас: {rates['usd_rub']:.2f} ₽."
    return (
        f"По ЦБ РФ сейчас: доллар {rates['usd_rub']:.2f} ₽, евро {rates['eur_rub']:.2f} ₽."
    )


def _parse_context_rates(context: str) -> dict[str, float] | None:
    usd = re.search(r"USD/RUB:\s*([0-9.]+)", context or "")
    eur = re.search(r"EUR/RUB:\s*([0-9.]+)", context or "")
    if not usd or not eur:
        return None
    usd_v = float(usd.group(1))
    eur_v = float(eur.group(1))
    return {
        "usd_rub": usd_v,
        "eur_rub": eur_v,
        "usd_eur": usd_v / eur_v,
        "eur_usd": eur_v / usd_v,
    }


async def _fetch_weather_reply(city: str) -> str:
    """Current weather via Open-Meteo (prefer Russia when the name is ambiguous)."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            place = await _geocode_city(client, city)
            if place is None:
                return (
                    f"Не удалось найти город «{city}». "
                    "Уточните название или проверьте на gismeteo.ru / Яндекс.Погода."
                )
            lat = place["latitude"]
            lon = place["longitude"]
            name = place.get("name") or city
            region = place.get("admin1") or ""
            country = place.get("country") or ""

            weather = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,weather_code,precipitation,relative_humidity_2m,wind_speed_10m",
                    "timezone": "auto",
                    "wind_speed_unit": "ms",
                },
            )
            weather.raise_for_status()
            current = (weather.json() or {}).get("current") or {}
            temp = current.get("temperature_2m")
            code = int(current.get("weather_code") or 0)
            precip = current.get("precipitation")
            wind = current.get("wind_speed_10m")
            condition = _WMO_RU.get(code, "переменная погода")

            where = name
            if region and country == "Россия":
                where = f"{name} ({region})"
            elif country and country != "Россия":
                where = f"{name}, {country}"

            parts = [f"Сейчас в {where}: {condition}"]
            if temp is not None:
                parts.append(f"{float(temp):+.0f}°C")
            details: list[str] = []
            if precip is not None and float(precip) > 0:
                details.append(f"осадки {float(precip):.1f} мм")
            if wind is not None:
                details.append(f"ветер {float(wind):.0f} м/с")
            line = ", ".join(parts)
            if details:
                line = f"{line} ({', '.join(details)})"
            return line + "."
    except Exception as exc:
        logger.warning("local weather fetch failed | city=%s error=%s", city, exc)
    return (
        f"Не удалось быстро получить погоду для «{city}». "
        "Проверьте на gismeteo.ru или Яндекс.Погода."
    )


async def _geocode_city(client: httpx.AsyncClient, city: str) -> dict[str, Any] | None:
    queries = _geocode_queries(city)
    for query in queries:
        response = await client.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": query, "count": 5, "language": "ru"},
        )
        if response.status_code >= 400:
            continue
        results = list((response.json() or {}).get("results") or [])
        if not results:
            continue
        # Prefer Russia when several cities share the name (e.g. Dimitrovgrad).
        for item in results:
            if str(item.get("country_code") or "").upper() == "RU":
                return item
        return results[0]
    return None


def _geocode_queries(city: str) -> list[str]:
    """Try original phrase, known aliases, and light nominative forms."""
    raw = (city or "").strip()
    if not raw:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for candidate in (raw, raw.title(), raw.capitalize()):
        key = candidate.casefold()
        if key not in seen:
            seen.add(key)
            out.append(candidate)
    return out
