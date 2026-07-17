"""Exemplar provider loads artifact body text from storage."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.context.providers.exemplar_provider import ExemplarContextProvider


class FakeStorage:
    def __init__(self, payloads: dict[str, bytes]) -> None:
        self._payloads = payloads

    async def download(self, path: str) -> bytes:
        return self._payloads[path]


class FakeFileProcessor:
    def process_bytes(self, data: bytes, filename: str, mime_type: str | None = None):
        from app.file_processing.models import ExtractedContent

        return ExtractedContent(text=f"DOCX body for {filename}")


@pytest.mark.asyncio
async def test_exemplar_reads_artifact_file_from_storage() -> None:
    path = "clients/x/project/y/proposal.docx"
    artifact = SimpleNamespace(
        id=uuid4(),
        name="proposal.docx",
        description="",
        artifact_type="commercial_proposal",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        storage_path=path,
        metadata_={},
    )

    class FakeArtifactRepo:
        async def list_by_project(self, project_id, limit=20):  # noqa: ANN001
            return [artifact]

    provider = ExemplarContextProvider(
        artifact_repository=FakeArtifactRepo(),
        storage=FakeStorage({path: b"fake-docx"}),
        file_processor=FakeFileProcessor(),
    )
    from app.context.models import ContextRequest

    result = await provider.fetch(
        ContextRequest(user_input="Сделай КП", project_id=uuid4())
    )
    exemplars = result["exemplar_context"]
    assert len(exemplars) == 1
    assert "DOCX body for proposal.docx" in exemplars[0]["text"]
