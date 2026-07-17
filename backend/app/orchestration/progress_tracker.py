from app.orchestration.models import (
    ExecutionGraph,
    NodeStatus,
    TelegramProgressLine,
    TelegramProgressMessage,
)

_STATUS_ICONS: dict[NodeStatus, tuple[str, str]] = {
    NodeStatus.COMPLETED: ("✅", "выполнено"),
    NodeStatus.RUNNING: ("⏳", "выполняется"),
    NodeStatus.WAITING: ("⌛", "ожидает"),
    NodeStatus.READY: ("⌛", "ожидает"),
    NodeStatus.PAUSED: ("⏸", "приостановлено"),
    NodeStatus.FAILED: ("❌", "ошибка"),
    NodeStatus.CANCELLED: ("🚫", "отменено"),
}


class ProgressTracker:
    """Compute progress from completed graph nodes."""

    def calculate_progress(self, graph: ExecutionGraph) -> float:
        if not graph.nodes:
            return 100.0
        completed = sum(1 for node in graph.nodes.values() if node.status == NodeStatus.COMPLETED)
        return round((completed / len(graph.nodes)) * 100, 1)

    def build_telegram_progress(
        self,
        execution_id: str,
        graph: ExecutionGraph,
        *,
        progress: float | None = None,
    ) -> TelegramProgressMessage:
        percent = int(progress if progress is not None else self.calculate_progress(graph))
        lines: list[TelegramProgressLine] = []

        for node_id in graph.execution_order:
            node = graph.nodes[node_id]
            icon, label = _STATUS_ICONS.get(node.status, ("⌛", "ожидает"))
            title = _human_progress_title(node.description, node.capability)
            lines.append(
                TelegramProgressLine(
                    title=title,
                    status_icon=icon,
                    status_label=label,
                )
            )

        return TelegramProgressMessage(
            execution_id=execution_id,
            progress_percent=percent,
            lines=lines,
        )

    def format_telegram_text(self, message: TelegramProgressMessage) -> str:
        parts = [f"{line.title}\n{line.status_icon} {line.status_label}" for line in message.lines]
        return "\n\n".join(parts)


_CAPABILITY_TITLES: dict[str, str] = {
    "document_creation": "Готовлю структуру документа…",
    "document_writing": "Пишу документ…",
    "document_rendering": "Собираю файл…",
    "document_generation": "Готовлю документ…",
    "document_analysis": "Изучаю документ…",
    "brand_style_analysis": "Смотрю фирменный стиль…",
    "research": "Изучаю материалы…",
    "data_analysis": "Разбираю данные…",
    "content_analysis": "Разбираю материалы…",
    "strategy_analysis": "Готовлю стратегию…",
    "presentation_design": "Собираю презентацию…",
    "quality_review": "Проверяю…",
    "revision": "Вношу правки…",
}


def human_progress_title(description: str | None, capability: str | None) -> str:
    """Prefer known capability phrases; never leak capability ids into UX."""
    if capability and capability in _CAPABILITY_TITLES:
        return _CAPABILITY_TITLES[capability]
    if description and description.strip() and not _looks_like_capability_id(description):
        text = description.strip()
        if not text.endswith(("…", "...", ".", "!", "?")):
            text = f"{text}…"
        return text.replace("...", "…")
    return "Работаю над шагом…"


def _looks_like_capability_id(text: str) -> bool:
    cleaned = text.strip()
    return "_" in cleaned or cleaned.lower() in _CAPABILITY_TITLES


def _human_progress_title(description: str | None, capability: str | None) -> str:
    return human_progress_title(description, capability)
