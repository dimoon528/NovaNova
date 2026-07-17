from app.adapters.telegram.mapper import TelegramMapper


def test_mapper_photo_only_synthesizes_goal() -> None:
    mapper = TelegramMapper()
    request = mapper.map_update(
        {
            "update_id": 1,
            "message": {
                "message_id": 10,
                "date": 1,
                "chat": {"id": 99, "type": "private"},
                "from": {"id": 7, "is_bot": False},
                "photo": [
                    {"file_id": "small", "width": 90, "height": 90},
                    {"file_id": "large", "width": 1280, "height": 720},
                ],
            },
        }
    )
    assert request is not None
    assert request.media[0].file_id == "large"
    assert request.media[0].kind == "photo"
    assert "изображение" in request.user_input.lower()


def test_mapper_voice_only_synthesizes_goal() -> None:
    mapper = TelegramMapper()
    request = mapper.map_update(
        {
            "update_id": 2,
            "message": {
                "message_id": 11,
                "date": 1,
                "chat": {"id": 99, "type": "private"},
                "from": {"id": 7, "is_bot": False},
                "voice": {"file_id": "v1", "duration": 3, "mime_type": "audio/ogg"},
            },
        }
    )
    assert request is not None
    assert request.media[0].kind == "voice"
    from app.adapters.telegram.mapper import VOICE_INPUT_PLACEHOLDER

    assert request.user_input == VOICE_INPUT_PLACEHOLDER


def test_mapper_caption_with_photo() -> None:
    mapper = TelegramMapper()
    request = mapper.map_update(
        {
            "update_id": 3,
            "message": {
                "message_id": 12,
                "date": 1,
                "chat": {"id": 99, "type": "private"},
                "from": {"id": 7, "is_bot": False},
                "caption": "Сделай КП по этому скану",
                "photo": [{"file_id": "p1", "width": 100, "height": 100}],
            },
        }
    )
    assert request is not None
    assert request.user_input == "Сделай КП по этому скану"
    assert len(request.media) == 1


def test_mapper_keeps_accept_callback() -> None:
    mapper = TelegramMapper()
    callback = mapper.map_callback(
        {
            "update_id": 4,
            "callback_query": {
                "id": "cb1",
                "from": {"id": 7, "is_bot": False},
                "data": "tg:accept",
                "message": {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"id": 99, "type": "private"},
                    "from": {"id": 7, "is_bot": False},
                    "text": "ok",
                },
            },
        }
    )
    assert callback is not None
    assert callback.action == "accept"
