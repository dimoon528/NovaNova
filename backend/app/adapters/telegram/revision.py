"""Revision routing — re-exports chat_intent helpers for backward compatibility."""

from app.adapters.telegram.chat_intent import (  # noqa: F401
    _FX_QUESTION,
    extract_weather_city,
    extract_weather_followup_city,
    is_attachment_transform_request,
    prior_was_weather_turn,
    is_contextual_revision_message,
    is_new_deliverable_task,
    is_new_task,
    is_product_feedback_message,
    is_simple_chat_message,
    should_revise_last_deliverable,
)
