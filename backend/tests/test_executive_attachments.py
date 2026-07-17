from app.agents.executive.prompt import _format_attachments, build_user_message


def test_format_attachments_includes_vision_and_transcript() -> None:
    text = _format_attachments(
        {
            "attached_images": [{"description": "Логотип клиента"}],
            "attached_transcripts": [{"transcript": "Нужно КП на запуск"}],
        }
    )
    assert "Логотип клиента" in text
    assert "Нужно КП на запуск" in text


def test_build_user_message_puts_attachments_before_raw_context() -> None:
    msg = build_user_message(
        "Сделай КП",
        {
            "attached_documents": [{"title": "brief.pdf", "text": "Бюджет 100к", "truncated": False}],
            "client_id": "x",
        },
    )
    assert "Treat their content as part of" in msg
    assert "Бюджет 100к" in msg
    assert msg.index("[Документ") < msg.index("Available context")
