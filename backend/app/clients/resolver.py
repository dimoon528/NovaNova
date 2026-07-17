"""Resolve (find or create) the business client a chat task belongs to.

When a user says "сделай КП для Яндекса" or "заведи клиента Acme", the assistant
should attach the work to a real business client in the DB — creating one if it
does not exist yet — so client intelligence, analytics and history work against
that client instead of the anonymous Telegram transport identity.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from uuid import UUID

from app.clients.name_extractor import extract_business_subject
from app.repositories.client_repository import ClientRepository
from app.repositories.project_repository import ProjectRepository
from app.schemas.client import ClientCreate
from app.schemas.project import ProjectCreate

logger = logging.getLogger(__name__)

BUSINESS_CLIENT_METADATA = {"type": "business", "source": "chat"}
DEFAULT_PROJECT_SUFFIX = "— общие задачи"


@dataclass(frozen=True)
class ResolvedBusinessClient:
    client_id: UUID
    name: str
    project_id: UUID | None = None
    created: bool = False
    project_created: bool = False


class BusinessClientResolver:
    def __init__(
        self,
        client_repository: ClientRepository,
        *,
        project_repository: ProjectRepository | None = None,
        llm_gateway=None,
        model: str | None = None,
    ) -> None:
        self._clients = client_repository
        self._projects = project_repository
        self._llm = llm_gateway
        self._model = model

    async def resolve(
        self,
        user_input: str,
        *,
        trace_id: str = "-",
    ) -> ResolvedBusinessClient | None:
        subject = await extract_business_subject(
            user_input,
            llm_gateway=self._llm,
            model=self._model,
            trace_id=trace_id,
        )
        if not subject.is_usable or subject.name is None:
            return None

        client, created = await self._find_or_create_client(subject.name)
        client_id = getattr(client, "id", None)
        if client_id is None:
            return None

        project_id: UUID | None = None
        project_created = False
        if self._projects is not None:
            project_id, project_created = await self._ensure_project(client, user_input=user_input)

        if created:
            logger.info(
                "business client auto-created from chat | trace_id=%s client_id=%s name=%s",
                trace_id,
                client_id,
                subject.name,
            )
        return ResolvedBusinessClient(
            client_id=client_id,
            name=getattr(client, "name", subject.name),
            project_id=project_id,
            created=created,
            project_created=project_created,
        )

    async def _find_or_create_client(self, name: str):
        existing = await self._clients.find_by_name(name)
        if existing is not None:
            return existing, False
        client = await self._clients.create(
            ClientCreate(
                name=name,
                description="Автоматически создан из диалога",
                metadata=dict(BUSINESS_CLIENT_METADATA),
            )
        )
        return client, True

    async def _ensure_project(self, client, *, user_input: str = ""):
        client_id = getattr(client, "id", None)
        if client_id is None:
            return None, False
        project_name = _project_name_for_task(getattr(client, "name", "Клиент"), user_input)
        existing = await self._projects.list_by_client(client_id, limit=20)
        for project in existing:
            if (getattr(project, "name", "") or "").strip().casefold() == project_name.casefold():
                return getattr(project, "id", None), False
        if existing and not _task_suggests_specific_project(user_input):
            return getattr(existing[0], "id", None), False
        project = await self._projects.create(
            ProjectCreate(
                client_id=client_id,
                name=project_name,
                description="Проект из диалога / задачи",
            )
        )
        return getattr(project, "id", None), True


def _task_suggests_specific_project(user_input: str) -> bool:
    lowered = (user_input or "").lower()
    return any(
        token in lowered
        for token in ("кп", "коммерческ", "презентац", "стратег", "отчет", "отчёт", "бриф")
    )


def _project_name_for_task(client_name: str, user_input: str) -> str:
    lowered = (user_input or "").lower()
    if any(x in lowered for x in ("кп", "коммерческ", "proposal")):
        return f"{client_name} — КП"
    if any(x in lowered for x in ("презентац", "pptx")):
        return f"{client_name} — презентация"
    if any(x in lowered for x in ("стратег",)):
        return f"{client_name} — стратегия"
    if any(x in lowered for x in ("отчет", "отчёт", "report")):
        return f"{client_name} — отчёт"
    return f"{client_name} {DEFAULT_PROJECT_SUFFIX}"
