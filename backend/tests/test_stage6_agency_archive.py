"""Stage 6: agency archive → structures / brand / retrieval for Writer."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.agency_archive.ingest import AgencyArchiveIngestor
from app.agency_archive.structure import extract_structure_template, infer_document_type, infer_niche
from app.agency_archive.watcher import AgencyArchiveWatcher, ArchiveWatcherConfig
from app.brand_style.models import BrandProfile
from app.context.models import ContextRequest
from app.context.providers.agency_brand_provider import AgencyBrandContextProvider
from app.context.providers.exemplar_provider import ExemplarContextProvider
from app.knowledge.manager import KnowledgeManager


def _kp_ast() -> dict:
    return {
        "root": {
            "node_type": "document",
            "content": "КП для стоматологии",
            "children": [
                {"node_type": "heading", "content": "О клинике", "children": []},
                {"node_type": "heading", "content": "Боли пациента", "children": []},
                {"node_type": "heading", "content": "Решение", "children": []},
                {"node_type": "heading", "content": "Кейсы", "children": []},
                {
                    "node_type": "paragraph",
                    "content": "Клиника получает стабильный поток заявок на имплантацию.",
                    "children": [],
                },
            ],
        }
    }


def test_structure_template_from_ast() -> None:
    template = extract_structure_template(
        _kp_ast(),
        document_type="commercial_proposal",
        niche="стоматология",
        source_title="КП стоматология",
    )
    assert template is not None
    assert "Боли пациента" in template.sections
    assert "Кейсы" in template.sections
    assert infer_document_type("Сделай КП") == "commercial_proposal"
    assert infer_niche("стоматологическая клиника") == "стоматология"


@pytest.mark.asyncio
async def test_archive_ingest_seeds_exemplars_and_templates() -> None:
    km = KnowledgeManager()
    agency_id = uuid4()
    task_client_id = uuid4()
    ingestor = AgencyArchiveIngestor(km)

    result = await ingestor.ingest_document(
        client_id=agency_id,
        title="КП для стоматологии — эталон",
        document_ast=_kp_ast(),
        text="КП для стоматологической клиники с кейсами и блоком болей.",
        brand_profile=BrandProfile(
            name="Herald Archive Brand",
            client_id=agency_id,
            colors={"primary": "#111111", "accent": "#C4A35A"},
            typography={"heading_font": "Georgia", "body_font": "Arial"},
            document_rules={"tone": "senior_consultant"},
        ),
        agency_wide=True,
    )
    assert result.processed == 1
    assert result.exemplars == 1
    assert result.templates == 1
    assert result.brands == 1

    # Retrieval for another client still sees agency-wide archive (6.4)
    provider = ExemplarContextProvider(knowledge_manager=km, limit=3)
    fragment = await provider.fetch(
        ContextRequest(
            user_input="Сделай КП для стоматологии",
            client_id=task_client_id,
        )
    )
    exemplars = fragment.get("exemplar_context") or []
    assert exemplars
    assert any(
        "Кейсы" in str(item.get("structure_hint") or [])
        or "стоматолог" in str(item.get("niche") or "").lower()
        or "Кейсы" in str(item.get("text") or "")
        for item in exemplars
    )

    brand_provider = AgencyBrandContextProvider(knowledge_manager=km)
    brand_fragment = await brand_provider.fetch(ContextRequest(user_input="КП", client_id=agency_id))
    assert brand_fragment["brand_profile"]["colors"]["primary"] == "#111111"
    assert brand_fragment["brand_profile"]["typography"]["heading_font"] == "Georgia"


def test_archive_watcher_disabled_by_default() -> None:
    watcher = AgencyArchiveWatcher(ArchiveWatcherConfig(enabled=False, archive_root="/tmp/archive"))
    assert watcher.enabled is False
    assert watcher.scan_once() == []
