from app.llm.context_sanitize import sanitize_context_for_llm


def test_sanitize_omits_image_b64_from_prompt_dump() -> None:
    huge = "A" * 50_000
    payload = {
        "attached_images": [
            {
                "description": "Заголовок документа",
                "image_b64": huge,
                "mime_type": "image/jpeg",
            }
        ],
        "user_input": "сделай такой же вордом",
    }
    cleaned = sanitize_context_for_llm(payload)
    text = str(cleaned)
    assert "Заголовок документа" in text
    assert huge not in text
    assert "image_b64 omitted" in text
    assert len(text) < 5_000
