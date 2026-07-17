import json

import pytest

from app.adapters.telegram.continuation import TelegramArtifactDelivery
from app.schemas.artifact import ArtifactUploadRequest
from tests.llm_fixtures import creation_ast_json


@pytest.mark.asyncio
async def test_materialize_on_delivery_when_render_missing_artifact_id(artifact_service, ids) -> None:
    client_id, project_id = ids
    ast = json.loads(creation_ast_json(title="КП Яндекс"))["ast"]
    state = {
        "status": "waiting_user_revision",
        "document_ast": ast,
        "render_result": {"status": "COMPLETED", "mime_type": "docx", "metadata": {"title": "КП Яндекс"}},
        "execution_context": {"client_id": str(client_id), "project_id": str(project_id)},
        "metadata": {"business_client_id": str(client_id), "project_id": str(project_id)},
        "quality_check": {"passed": False, "notes": "needs brand profile"},
    }
    delivery = TelegramArtifactDelivery(artifact_service, artifact_service._storage)

    artifacts = await delivery.collect_deliverable_artifacts(state)

    assert len(artifacts) == 1
    assert artifacts[0].get("id") is not None
    assert artifacts[0].get("name", "").endswith(".docx")
    payload = await delivery.download(artifacts[0])
    assert payload
    assert len(payload) > 100


@pytest.mark.asyncio
async def test_inline_render_when_store_ids_missing() -> None:
    ast = json.loads(creation_ast_json(title="КП без клиента"))["ast"]
    state = {
        "document_ast": ast,
        "render_result": {"status": "COMPLETED", "metadata": {"title": "КП без клиента"}},
    }
    delivery = TelegramArtifactDelivery(None, None)

    artifacts = await delivery.collect_deliverable_artifacts(state)

    assert len(artifacts) == 1
    assert artifacts[0].get("_inline_bytes")
    assert artifacts[0]["name"].endswith(".docx")
    downloaded = await delivery.download(artifacts[0])
    assert downloaded == artifacts[0]["_inline_bytes"]


@pytest.mark.asyncio
async def test_collect_deliverable_returns_existing_artifact(artifact_service, ids) -> None:
    client_id, project_id = ids
    uploaded = await artifact_service.upload_artifact(
        ArtifactUploadRequest(
            client_id=client_id,
            project_id=project_id,
            name="existing.docx",
            artifact_type="document",
        ),
        b"existing-docx-bytes",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    state = {"render_result": {"artifact_id": str(uploaded.id)}}
    delivery = TelegramArtifactDelivery(artifact_service, artifact_service._storage)

    artifacts = await delivery.collect_deliverable_artifacts(state)

    assert len(artifacts) == 1
    assert artifacts[0]["id"] == str(uploaded.id)
