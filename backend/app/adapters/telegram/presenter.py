from typing import Any


def format_progress_header() -> str:
    return "Работаю над задачей…"


def format_telegram_progress(progress: dict[str, Any] | None, *, header: str | None = None) -> str:
    """Show one current activity phrase — like a colleague, not a BPM checklist."""
    fallback = header or format_progress_header()
    if not progress:
        return fallback

    lines = progress.get("lines") or []
    if not lines:
        return fallback

    running = next((line for line in lines if line.get("status_icon") == "⏳"), None)
    if running and running.get("title"):
        return str(running["title"])

    pending = next(
        (line for line in lines if line.get("status_icon") in {"⌛", "⏸"}),
        None,
    )
    if pending and pending.get("title"):
        return str(pending["title"])

    completed = [line for line in lines if line.get("status_icon") == "✅" and line.get("title")]
    if completed:
        return str(completed[-1]["title"])

    return fallback


def format_approval_message(task_plan: dict[str, Any] | None) -> str:
    steps = (task_plan or {}).get("steps") or []
    if not steps:
        return "Предлагаю приступить к задаче.\n\nВыполнить?"

    lines = []
    for index, step in enumerate(steps, start=1):
        title = _human_plan_step_title(step, index)
        lines.append(f"{index}. {title}")
    plan_text = "\n".join(lines)
    return f"Предлагаю такой порядок:\n\n{plan_text}\n\nВыполнить?"


def _human_plan_step_title(step: dict[str, Any], index: int) -> str:
    from app.orchestration.progress_tracker import human_progress_title

    description = step.get("description")
    capability = step.get("capability")
    if description and str(description).strip() and "_" not in str(description):
        return str(description).strip()
    title = human_progress_title(description, capability)
    if title == "Работаю над шагом…":
        return f"Шаг {index}"
    return title.rstrip("…")


def format_completion_message(state: dict[str, Any]) -> str:
    return "Готово.\n\nЕсли нужно что-то изменить — напишите."


def format_no_deliverable_message(state: dict[str, Any]) -> str:
    """Honest copy when the run finished without a file."""
    missing = _collect_missing_information(state)
    notes = ""
    quality = state.get("quality_check") or {}
    if isinstance(quality, dict) and quality.get("notes"):
        notes = str(quality["notes"]).strip()
    lines = [
        "Не удалось собрать файл документа.",
    ]
    if missing:
        lines.append("")
        lines.append("Не хватает:")
        for item in missing[:5]:
            lines.append(f"• {item}")
    elif notes:
        lines.extend(["", notes])
    lines.extend(["", "Уточните задачу или нажмите «Повторить»."])
    return "\n".join(lines)


def _collect_missing_information(state: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for key in ("document_creation_result", "result"):
        block = state.get(key) or {}
        if not isinstance(block, dict):
            continue
        items = block.get("missing_information")
        if isinstance(items, list):
            found.extend(str(x).strip() for x in items if str(x).strip())
        nested = block.get("document_creation_result")
        if isinstance(nested, dict):
            items = nested.get("missing_information")
            if isinstance(items, list):
                found.extend(str(x).strip() for x in items if str(x).strip())
    # de-dupe preserve order
    seen: set[str] = set()
    out: list[str] = []
    for item in found:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def format_delivery_summary(artifacts: list[dict[str, Any]], state: dict[str, Any]) -> str:
    lines = ["✅ Готово", "", "Создано:"]
    for artifact in artifacts:
        name = artifact.get("name") or "файл"
        mime = (artifact.get("mime_type") or "").lower()
        icon = _artifact_icon(mime, name)
        lines.append(f"{icon} {name}")
    revision_block = format_revision_changes(state)
    if revision_block:
        lines.extend(["", revision_block])
    return "\n".join(lines)


def format_revision_changes(state: dict[str, Any]) -> str | None:
    revision = state.get("revision_result") or {}
    if not revision:
        return None
    summary = str(revision.get("summary") or "").strip()
    changes = [str(item).strip() for item in (revision.get("changes_applied") or []) if str(item).strip()]
    version_number = (
        (revision.get("metadata") or {}).get("version_number")
        or ((state.get("render_result") or {}).get("metadata") or {}).get("version_number")
    )
    if not summary and not changes and not version_number:
        return None

    lines: list[str] = []
    if version_number is not None:
        lines.append(f"Версия v{version_number}")
    if summary:
        lines.append(summary)
    if changes:
        lines.append("Что изменилось:")
        for item in changes[:6]:
            lines.append(f"• {item}")
    return "\n".join(lines)


def format_revision_prompt() -> str:
    return (
        "Что нужно изменить?\n\n"
        "Напишите, что исправить:\n"
        "• стиль\n"
        "• объём текста\n"
        "• структуру\n"
        "• содержание"
    )


def format_accept_message() -> str:
    return (
        "Принял эту версию.\n\n"
        "Учту ваши правки в следующих похожих документах."
    )


def format_error_message(reason: str | None = None) -> str:
    from app.adapters.telegram.status_copy import CAPABILITY_UNAVAILABLE

    if reason:
        lowered = reason.lower()
        if (
            "no skill registered" in lowered
            or "not_implemented" in lowered
            or "unknown capability" in lowered
        ):
            return CAPABILITY_UNAVAILABLE
        return f"Не удалось завершить задачу.\n\nПричина: {reason}"
    return "Не удалось завершить задачу."


def format_runtime_error_message(
    *,
    trace_id: str | None = None,
    execution_id: str | None = None,
    reason: str | None = None,
) -> str:
    lines = ["Произошла ошибка при выполнении задачи. Я уже сохранил детали."]
    if trace_id:
        lines.append(f"trace_id: {trace_id}")
    if execution_id:
        lines.append(f"execution_id: {execution_id}")
    if reason:
        lines.append(f"Причина: {reason}")
    return "\n".join(lines)


def extract_failure_reason(state: dict[str, Any]) -> str | None:
    task_execution = state.get("task_execution") or {}
    logs = task_execution.get("logs") or []
    for entry in reversed(logs):
        if entry.get("level") == "error" and entry.get("message"):
            return str(entry["message"])
    execution_state = state.get("execution_state") or {}
    if execution_state.get("failure_reason"):
        return str(execution_state["failure_reason"])
    if state.get("status") == "execution_failed":
        return "Ошибка при выполнении плана"
    return None


def _artifact_icon(mime_type: str, name: str) -> str:
    lowered = name.lower()
    if "pptx" in lowered or "presentation" in mime_type:
        return "📊"
    if "pdf" in lowered or mime_type == "application/pdf":
        return "📕"
    if "png" in lowered or mime_type.startswith("image/"):
        return "🖼"
    return "📄"
