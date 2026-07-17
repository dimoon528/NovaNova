import pytest
import respx
import httpx

from app.adapters.telegram.local_replies import maybe_local_reply
from app.adapters.telegram.chat_intent import (
    extract_weather_city,
    is_attachment_transform_request,
    is_contextual_revision_message,
    is_new_deliverable_task,
    is_new_task,
    is_product_feedback_message,
    is_simple_chat_message,
    should_revise_last_deliverable,
)


@pytest.mark.asyncio
@respx.mock
async def test_news_live_context_for_moscow() -> None:
    from app.adapters.telegram.local_replies import (
        fetch_news_live_context,
        format_news_fallback_reply,
        is_news_question,
        maybe_local_reply,
    )

    rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item><title>В Москве открыли новую станцию метро - РИА Новости</title>
        <link>https://example.com/1</link></item>
      <item><title>Пробки в центре столицы - Коммерсантъ</title>
        <link>https://example.com/2</link></item>
    </channel></rss>"""
    respx.get(url__regex=r"https://news\.google\.com/rss/.*").mock(
        return_value=httpx.Response(200, text=rss)
    )

    assert is_news_question("какие сегодня новости в москве") is True
    assert await maybe_local_reply("какие сегодня новости в москве") is None

    ctx = await fetch_news_live_context("какие сегодня новости в москве")
    assert ctx is not None
    assert "метро" in ctx.casefold() or "пробки" in ctx.casefold()

    fallback = format_news_fallback_reply(context=ctx)
    assert fallback is not None
    assert "•" in fallback


@pytest.mark.asyncio
@respx.mock
async def test_fx_goes_through_live_context_not_canned_local() -> None:
    from app.adapters.telegram.local_replies import (
        fetch_fx_live_context,
        format_fx_fallback_reply,
        is_fx_question,
        maybe_local_reply,
    )

    respx.get("https://www.cbr-xml-daily.ru/daily_json.js").mock(
        return_value=httpx.Response(
            200,
            json={
                "Valute": {
                    "USD": {"Value": 78.32},
                    "EUR": {"Value": 91.5},
                }
            },
        )
    )

    assert await maybe_local_reply("какой сейчас курс доллара") is None
    assert is_fx_question("какой курс евро") is True
    assert is_fx_question("какой курс доллара к евро") is True

    ctx = await fetch_fx_live_context("какой курс евро")
    assert ctx is not None
    assert "EUR/RUB" in ctx
    assert "91.5" in ctx

    euro = format_fx_fallback_reply("какой курс евро", context=ctx)
    assert euro is not None
    assert "евро" in euro.casefold()
    assert "91.5" in euro or "91,5" in euro

    cross = format_fx_fallback_reply("какой курс доллара к евро", context=ctx)
    assert cross is not None
    assert "евро" in cross.casefold()
    assert "доллар" in cross.casefold()


def test_language_constraint_is_revision() -> None:
    msg = "не используй английский язык"
    assert is_contextual_revision_message(msg) is True
    assert should_revise_last_deliverable(msg, has_prior_deliverable=True) is True


def test_swot_for_client_is_new_task_not_revision() -> None:
    assert is_new_deliverable_task("сделай Swot для Сбера") is True
    assert is_contextual_revision_message("сделай Swot для Сбера") is False


def test_visual_capability_question() -> None:
    from app.adapters.telegram.product_capabilities import maybe_capability_reply

    reply = maybe_capability_reply("Ты умеешь анализировать визуальную составляющую документов?")
    assert reply is not None
    assert "не могу" not in reply.lower()
    assert "vision" in reply.lower() or "скрин" in reply.lower() or "фото" in reply.lower()


def test_attachment_not_treated_as_revision() -> None:
    assert (
        should_revise_last_deliverable(
            "Изучи этот документ и сделай краткое резюме.",
            has_prior_deliverable=True,
            has_attachments=True,
        )
        is False
    )
    assert (
        should_revise_last_deliverable(
            "Ты умеешь анализировать визуальную составляющую документов?",
            has_prior_deliverable=True,
        )
        is False
    )


def test_weather_question_is_simple_chat() -> None:
    msg = "какой прогноз погоды сегодня в Димитроваграде"
    assert is_simple_chat_message(msg) is True
    assert is_contextual_revision_message(msg) is False
    city = extract_weather_city(msg)
    assert city is not None
    assert "имитров" in city.casefold() or "Dimitrov" in city


def test_weather_city_normalizes_case() -> None:
    assert extract_weather_city("какая сейчас погода в димитровграде") == "Димитровград"
    assert extract_weather_city("какая сейчас погода в махачкале") == "Махачкала"


@respx.mock
@pytest.mark.asyncio
async def test_weather_local_reply() -> None:
    respx.get(url__regex=r"https://geocoding-api\.open-meteo\.com/.*").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "name": "Димитровград",
                        "latitude": 54.21,
                        "longitude": 49.61,
                        "country_code": "RU",
                        "country": "Россия",
                        "admin1": "Ульяновская Область",
                    }
                ]
            },
        )
    )
    respx.get(url__regex=r"https://api\.open-meteo\.com/.*").mock(
        return_value=httpx.Response(
            200,
            json={
                "current": {
                    "temperature_2m": 13.2,
                    "weather_code": 61,
                    "precipitation": 0.4,
                    "wind_speed_10m": 3.1,
                }
            },
        )
    )
    text = await maybe_local_reply("какой прогноз погоды сегодня в димитровграде")
    assert text is not None
    assert "Димитровград" in text
    assert "дождь" in text
    assert "13" in text


def test_dollar_question_is_simple_chat() -> None:
    assert is_simple_chat_message("какой сейчас курс доллара") is True
    assert is_contextual_revision_message("какой сейчас курс доллара") is False


def test_product_feedback_is_not_revision() -> None:
    msg = "если я спрашиваю что-то легкое, то отвечай текстом в чат"
    assert is_product_feedback_message(msg) is True
    assert is_contextual_revision_message(msg) is False


def test_weather_city_followup_after_prior_question() -> None:
    from app.adapters.telegram.chat_intent import extract_weather_followup_city

    prior = "какая сейчас погода в Волгограде"
    assert extract_weather_followup_city("а в Димитровграде", prior) == "Димитровград"
    assert extract_weather_followup_city("а в Москве", prior) == "Москва"
    assert extract_weather_followup_city("а в Димитровграде", "сделай кп") is None


@respx.mock
@pytest.mark.asyncio
async def test_weather_followup_local_via_flow_phrase() -> None:
    from app.adapters.telegram.chat_intent import extract_weather_followup_city
    from app.adapters.telegram.local_replies import maybe_local_reply

    city = extract_weather_followup_city(
        "а в Димитровграде",
        "какая сейчас погода в Волгограде",
    )
    assert city == "Димитровград"
    respx.get(url__regex=r"https://geocoding-api\.open-meteo\.com/.*").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "name": "Димитровград",
                        "latitude": 54.21,
                        "longitude": 49.61,
                        "country_code": "RU",
                        "country": "Россия",
                        "admin1": "Ульяновская Область",
                    }
                ]
            },
        )
    )
    respx.get(url__regex=r"https://api\.open-meteo\.com/.*").mock(
        return_value=httpx.Response(
            200,
            json={
                "current": {
                    "temperature_2m": 13.0,
                    "weather_code": 61,
                    "precipitation": 0.2,
                    "wind_speed_10m": 2.0,
                }
            },
        )
    )
    text = await maybe_local_reply(f"какая сейчас погода в {city}")
    assert text is not None
    assert "°" in text
    assert "дождь" in text


def test_pdf_adapt_request_is_new_task_not_chat_summary() -> None:
    msg = "переделай под яндекс"
    assert is_new_task(msg) is True
    assert is_attachment_transform_request(msg) is True
    assert should_revise_last_deliverable(msg, has_prior_deliverable=True, has_attachments=True) is False


def test_image_recreate_as_word_is_attachment_transform() -> None:
    msg = "Сделай такой же документ пришли мне вордом"
    assert is_attachment_transform_request(msg) is True
    assert is_new_task(msg) is True
    assert is_simple_chat_message(msg) is False
    assert should_revise_last_deliverable(msg, has_prior_deliverable=True, has_attachments=True) is False


def test_attachment_source_text_uses_image_description() -> None:
    from app.document_intelligence.source_outline import attachment_source_text

    text = attachment_source_text(
        {
            "attached_images": [
                {
                    "description": "Заголовок КП\n1. Услуги\nТекст\n2. Цены\nТаблица",
                    "filename": "scan.jpg",
                }
            ]
        }
    )
    assert "Услуги" in text
    assert "Цены" in text


def test_look_yourself_is_simple_chat() -> None:
    assert is_simple_chat_message("а ты сам посмотри") is True


def test_revision_still_works_for_shorten() -> None:
    assert is_contextual_revision_message("Сделай короче") is True
    assert is_contextual_revision_message("сделай кп короче") is True
    assert is_new_deliverable_task("сделай кп короче") is False


def test_competitor_analysis_is_new_task_not_revision() -> None:
    msg = "Проведи анализ конкурентов Яндекса"
    assert is_new_task(msg) is True
    assert should_revise_last_deliverable(msg, has_prior_deliverable=True) is False
    assert is_contextual_revision_message(msg) is False


def test_meta_chat_not_revision() -> None:
    assert is_simple_chat_message("О чем ты?") is True
    assert is_simple_chat_message("Какой результат?") is True
    assert should_revise_last_deliverable("О чем ты?", has_prior_deliverable=True) is False
    assert should_revise_last_deliverable("просто так", has_prior_deliverable=True) is False


def test_free_text_after_deliverable_does_not_default_to_revision() -> None:
    assert should_revise_last_deliverable("ну ок", has_prior_deliverable=True) is False
    assert should_revise_last_deliverable("спасибо", has_prior_deliverable=True) is False
