from app.adapters.telegram.bot import TelegramAdapter, TelegramBot
from app.adapters.telegram.conversation_store import TelegramConversationStore
from app.adapters.telegram.mapper import TelegramMapper
from app.adapters.telegram.media import MediaIngestor
from app.adapters.telegram.sender import HttpTelegramSender, InMemoryTelegramSender, TelegramSender
from app.adapters.telegram.session import TelegramSessionManager
from app.agent_runtime.runtime import AgentRuntime
from app.agents.executive.agent import ExecutiveAgent
from app.clients.resolver import BusinessClientResolver
from app.core.config import Settings
from app.knowledge.manager import KnowledgeManager
from app.llm.gateway import create_llm_gateway
from app.media.transcription import AudioTranscriber
from app.orchestration.orchestrator import Orchestrator
from app.repositories.client_repository import ClientRepository
from app.services.artifact_service import ArtifactService
from app.skills.registry import CapabilityRegistry
from app.storage.storage_interface import StorageInterface
from app.workspace.service import WorkspaceService


def create_telegram_adapter(
    *,
    runtime: AgentRuntime,
    workspace_service: WorkspaceService,
    settings: Settings,
    sender: TelegramSender | None = None,
    artifact_service: ArtifactService | None = None,
    storage: StorageInterface | None = None,
    orchestrator: Orchestrator | None = None,
    conversation_store: TelegramConversationStore | None = None,
    capability_registry: CapabilityRegistry | None = None,
    client_repository: ClientRepository | None = None,
    executive_agent: ExecutiveAgent | None = None,
    business_client_resolver: BusinessClientResolver | None = None,
    knowledge_manager: KnowledgeManager | None = None,
    memory_manager=None,
    learning_manager=None,
    media_ingestor: MediaIngestor | None = None,
) -> TelegramAdapter:
    """Wire Telegram transport to existing runtime/workspace. No new singletons."""
    if sender is None:
        if settings.telegram_bot_token:
            sender = HttpTelegramSender(settings.telegram_bot_token)
        else:
            sender = InMemoryTelegramSender()

    if media_ingestor is None:
        gateway = None
        try:
            gateway = create_llm_gateway(settings)
        except Exception:
            gateway = None
        media_ingestor = MediaIngestor(
            sender,
            gateway=gateway,
            transcriber=AudioTranscriber(settings),
            settings=settings,
        )

    session_manager = TelegramSessionManager(
        workspace_service=workspace_service,
        client_repository=client_repository,
    )
    return TelegramAdapter(
        runtime=runtime,
        session_manager=session_manager,
        sender=sender,
        mapper=TelegramMapper(),
        enabled=settings.telegram_enabled,
        artifact_service=artifact_service,
        storage=storage,
        orchestrator=orchestrator,
        conversation_store=conversation_store,
        capability_registry=capability_registry,
        executive_agent=executive_agent,
        business_client_resolver=business_client_resolver,
        knowledge_manager=knowledge_manager,
        memory_manager=memory_manager,
        learning_manager=learning_manager,
        media_ingestor=media_ingestor,
    )


def create_telegram_bot(
    *,
    runtime: AgentRuntime,
    workspace_service: WorkspaceService,
    settings: Settings,
    sender: TelegramSender | None = None,
    artifact_service: ArtifactService | None = None,
    storage: StorageInterface | None = None,
    orchestrator: Orchestrator | None = None,
    client_repository: ClientRepository | None = None,
    executive_agent: ExecutiveAgent | None = None,
    capability_registry: CapabilityRegistry | None = None,
    business_client_resolver: BusinessClientResolver | None = None,
    knowledge_manager: KnowledgeManager | None = None,
    memory_manager=None,
    learning_manager=None,
    conversation_store=None,
    media_ingestor: MediaIngestor | None = None,
) -> TelegramBot:
    adapter = create_telegram_adapter(
        runtime=runtime,
        workspace_service=workspace_service,
        settings=settings,
        sender=sender,
        artifact_service=artifact_service,
        storage=storage,
        orchestrator=orchestrator,
        client_repository=client_repository,
        executive_agent=executive_agent,
        capability_registry=capability_registry,
        business_client_resolver=business_client_resolver,
        knowledge_manager=knowledge_manager,
        memory_manager=memory_manager,
        learning_manager=learning_manager,
        conversation_store=conversation_store,
        media_ingestor=media_ingestor,
    )
    return TelegramBot(adapter, token=settings.telegram_bot_token or None)
