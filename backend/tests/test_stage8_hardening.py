"""Stage 8: durable stores, cost alerts, readiness for Whisper/Vision."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agent_runtime.checkpoint.manager import RedisCheckpointManager
from app.agent_runtime.state.models import create_initial_state
from app.api.health import check_vision, check_whisper
from app.observability.cost_alerts import CostAlertTracker, estimate_cost_usd, reset_cost_alert_tracker_for_tests
from app.orchestration.models import ExecutionGraph, ExecutionRecord, ExecutionState
from app.orchestration.store import RedisExecutionStore
from uuid import uuid4


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.data[key] = value
        if ex is not None:
            self.ttls[key] = ex

    def get(self, key: str) -> str | None:
        return self.data.get(key)

    def delete(self, key: str) -> int:
        return 1 if self.data.pop(key, None) is not None else 0

    def keys(self, pattern: str) -> list[str]:
        prefix = pattern.rstrip("*")
        return [k for k in self.data if k.startswith(prefix)]

    def incrbyfloat(self, key: str, amount: float) -> float:
        self.data[key] = str(float(self.data.get(key, "0")) + amount)
        return float(self.data[key])

    def incr(self, key: str) -> int:
        self.data[key] = str(int(self.data.get(key, "0")) + 1)
        return int(self.data[key])

    def expire(self, key: str, seconds: int) -> None:
        self.ttls[key] = seconds

    def lpush(self, key: str, value: str) -> int:
        self.data.setdefault(key, [])
        if isinstance(self.data[key], str):
            self.data[key] = [self.data[key]]
        self.data[key].insert(0, value)
        return len(self.data[key])

    def ltrim(self, key: str, start: int, end: int) -> None:
        items = self.data.get(key)
        if not isinstance(items, list):
            return
        self.data[key] = items[start : end + 1]

    def lrange(self, key: str, start: int, end: int) -> list[str]:
        items = self.data.get(key)
        if not isinstance(items, list):
            return []
        return items[start : end + 1]

    def delete(self, key: str) -> int:
        return 1 if self.data.pop(key, None) is not None else 0


def test_redis_execution_store_roundtrip() -> None:
    redis = FakeRedis()
    store = RedisExecutionStore(redis)
    graph = ExecutionGraph(plan_id=uuid4(), goal="g")
    state = ExecutionState(execution_id="e1", graph_id=graph.id)
    record = ExecutionRecord(execution_id="e1", trace_id="t1", graph=graph, state=state)
    store.save(record)

    loaded = RedisExecutionStore(FakeRedis()).get("e1")  # empty — miss
    assert loaded is None

    loaded = store.get("e1")
    assert loaded is not None
    assert loaded.execution_id == "e1"
    assert loaded.trace_id == "t1"

    # Simulate "new process" with same Redis
    store2 = RedisExecutionStore(redis)
    assert store2.get("e1") is not None


def test_redis_checkpoint_survives_manager_swap() -> None:
    redis = FakeRedis()
    mgr = RedisCheckpointManager(redis)
    state = create_initial_state(execution_id="x", trace_id="t", user_input="hi")
    mgr.save("x", state)

    mgr2 = RedisCheckpointManager(redis)
    loaded = mgr2.load("x")
    assert loaded is not None
    assert loaded["user_input"] == "hi"
    assert loaded["execution_id"] == "x"


def test_estimate_cost_usd() -> None:
    cost = estimate_cost_usd(model="openai/gpt-4o-mini", prompt_tokens=500_000, completion_tokens=500_000)
    assert cost == pytest.approx(0.30)


def test_cost_alert_fires_once(caplog: pytest.LogCaptureFixture) -> None:
    tracker = CostAlertTracker(cost_alert_usd_per_day=0.01, error_alert_threshold=2)
    reset_cost_alert_tracker_for_tests(tracker)
    with caplog.at_level("ERROR"):
        tracker.record_success(model="openai/gpt-4o-mini", prompt_tokens=100_000, completion_tokens=0)
        tracker.record_success(model="openai/gpt-4o-mini", prompt_tokens=100_000, completion_tokens=0)
    alerts = [r for r in caplog.records if "ALERT" in r.getMessage() and "cost" in r.getMessage().lower()]
    assert len(alerts) == 1
    reset_cost_alert_tracker_for_tests(None)


@pytest.mark.asyncio
async def test_check_whisper_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.api.health.get_settings",
        lambda: SimpleNamespace(transcription_enabled=False, transcription_base_url=""),
    )
    status, detail = await check_whisper()
    assert status == "disabled"


def test_check_vision_degraded_without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.api.health.get_settings",
        lambda: SimpleNamespace(
            vision_enabled=True,
            openrouter_api_key="change-me",
            vision_model="openai/gpt-4o-mini",
        ),
    )
    status, detail = check_vision()
    assert status == "degraded"


@pytest.mark.asyncio
async def test_approval_checkpoint_lost_is_honest() -> None:
    from app.adapters.telegram.conversation_store import TelegramConversationStore, TelegramFlowMode
    from app.adapters.telegram.mapper import TelegramMapper
    from app.adapters.telegram.sender import InMemoryTelegramSender
    from app.adapters.telegram.session import TelegramSessionManager
    from app.workspace.manager import WorkspaceManager
    from app.workspace.repositories.workspace_repository import InMemoryWorkspaceRepository
    from app.workspace.service import WorkspaceService
    from tests.test_telegram_product_ux import SAMPLE_CALLBACK_APPROVE, StreamableFakeRuntime, build_flow

    workspace_service = WorkspaceService(WorkspaceManager(InMemoryWorkspaceRepository()))
    session_manager = TelegramSessionManager(workspace_service=workspace_service)
    sender = InMemoryTelegramSender()
    conversation_store = TelegramConversationStore()
    runtime = StreamableFakeRuntime(final_state={"status": "completed"})
    flow = build_flow(runtime, session_manager, sender, conversation_store)
    convo = conversation_store.get_or_create(777, 555)
    convo.flow_mode = TelegramFlowMode.WAITING_APPROVAL
    convo.last_user_input = "Сделай КП"
    convo.last_execution_id = "missing"
    conversation_store.save(convo)

    callback = TelegramMapper().map_callback(SAMPLE_CALLBACK_APPROVE)
    assert callback is not None
    result = await flow.handle_callback(callback)
    assert result["status"] == "failed"
    assert result["intent"] == "checkpoint_lost"
    assert "не найдено" in result["reply"].lower()


def test_redis_compounding_survives_observer_swap() -> None:
    from app.observability.compounding import RedisCompoundingObserver, reset_compounding_observer_for_tests

    redis = FakeRedis()
    observer = RedisCompoundingObserver(redis)
    observer.record(revision_count=2, document_type="commercial_proposal", niche="стоматология")
    observer2 = RedisCompoundingObserver(redis)
    assert observer2.average_rounds(document_type="commercial_proposal", niche="стоматология") == 2.0
    summary = observer2.summary()
    assert summary["total_events"] >= 1
    reset_compounding_observer_for_tests()
