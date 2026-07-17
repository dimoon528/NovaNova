"""Semantic deliverable kind (КП, strategy, …) — distinct from file format (docx/pptx)."""

from __future__ import annotations

import re
from typing import Any

from app.agency_archive.structure import infer_document_type

COMMERCIAL_PROPOSAL = "commercial_proposal"
REPORT = "report"
SWOT = "swot"
BRIEF = "brief"
ANALYSIS = "analysis"

_EXPLICIT_KP = re.compile(
    r"(\bкп\b|коммерческ\w*\s+предложен|commercial\s+proposal|\boffer\b)",
    re.IGNORECASE,
)

# Matches collected by position in user text (order of appearance).
_KIND_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        COMMERCIAL_PROPOSAL,
        re.compile(
            r"(\bкп\b|коммерческ\w*\s+предложен|commercial\s+proposal|\boffer\b)",
            re.IGNORECASE,
        ),
    ),
    (SWOT, re.compile(r"(\bсвот\b|\bswot\b)", re.IGNORECASE)),
    # Standalone «анализ» — not the tail of «SWOT-анализ» / «свот-анализ».
    (
        ANALYSIS,
        re.compile(
            r"(?<![Ss]wot[- ])(?<!свот[- ])(?<!SWOT[- ])\b(анализ\w*|analysis)\b",
            re.IGNORECASE,
        ),
    ),
    ("strategy", re.compile(r"(\bстратег\w*|\bstrategy\b)", re.IGNORECASE)),
    (
        REPORT,
        re.compile(r"(\bотч[её]т\w*|\breport\b|\bдиагностик\w*|\bаудит\w*)", re.IGNORECASE),
    ),
    (
        "presentation",
        re.compile(r"(\bпрезентац\w*|\bpptx\b|\bslides?\b)", re.IGNORECASE),
    ),
    (BRIEF, re.compile(r"(\bбриф\w*|\bbrief\b)", re.IGNORECASE)),
)

_KIND_LABELS: dict[str, str] = {
    COMMERCIAL_PROPOSAL: "коммерческое предложение",
    SWOT: "SWOT-анализ",
    ANALYSIS: "анализ",
    "strategy": "стратегию",
    REPORT: "отчёт",
    "presentation": "презентацию",
    BRIEF: "бриф",
}

_KIND_FILE_TITLES: dict[str, str] = {
    COMMERCIAL_PROPOSAL: "КП",
    SWOT: "SWOT-анализ",
    ANALYSIS: "Анализ",
    "strategy": "Стратегия",
    REPORT: "Отчёт",
    "presentation": "Презентация",
    BRIEF: "Бриф",
}


def infer_deliverable_kinds(text: str | None) -> list[str]:
    """All deliverable kinds mentioned in the request, in order of appearance."""
    blob = text or ""
    hits: list[tuple[int, str]] = []
    for kind, pattern in _KIND_PATTERNS:
        for match in pattern.finditer(blob):
            hits.append((match.start(), kind))
    hits.sort(key=lambda item: item[0])
    kinds: list[str] = []
    for _, kind in hits:
        if kind not in kinds:
            kinds.append(kind)
    if kinds:
        return kinds
    fallback = infer_document_type(title=text)
    return [fallback] if fallback != "document" else []


def infer_deliverable_kind(text: str | None) -> str:
    kinds = infer_deliverable_kinds(text)
    if kinds:
        return kinds[0]
    return infer_document_type(title=text)


def user_explicitly_wants_kp(user_input: str | None) -> bool:
    """True only when the user asks for a КП/proposal — not when source text mentions it."""
    return bool(_EXPLICIT_KP.search(user_input or ""))


def deliverable_label(kind: str | None) -> str:
    if not kind:
        return "документ"
    return _KIND_LABELS.get(kind, "документ")


def deliverable_file_title(kind: str | None, client_name: str | None = None) -> str:
    base = _KIND_FILE_TITLES.get(kind or "", "Документ")
    client = (client_name or "").strip()
    if client:
        return f"{base} {client}"
    return base


def scoped_deliverable_goal(
    kind: str,
    *,
    client_name: str | None = None,
    user_input: str | None = None,
) -> str:
    client = (client_name or _client_from_goal(user_input or "") or "клиента").strip()
    label = deliverable_label(kind)
    return (
        f"Подготовить {label} для «{client}». "
        f"Только этот тип документа ({kind}), без смешивания с другими deliverable из исходного запроса."
    )


def infer_deliverable_kind_for_task(
    user_input: str | None,
    *,
    attached_documents: list[dict[str, Any]] | None = None,
    attachment_rewrite: bool = False,
) -> str:
    """Prefer source-document genre on rewrite; only force КП when user explicitly asks."""
    if not attachment_rewrite:
        return infer_deliverable_kind(user_input)

    if user_explicitly_wants_kp(user_input):
        return COMMERCIAL_PROPOSAL

    source_kind = infer_source_document_kind(attached_documents)
    if source_kind != "document":
        return source_kind

    user_kind = infer_deliverable_kind(user_input)
    return user_kind if user_kind != "document" else "document"


def infer_source_document_kind(
    attached_documents: list[dict[str, Any]] | None,
) -> str:
    """Genre from filename/title first — ignore incidental 'коммерческ' in body."""
    if not attached_documents:
        return "document"

    title = source_document_title(attached_documents) or ""
    first = attached_documents[0] if isinstance(attached_documents[0], dict) else {}
    opening = str((first or {}).get("text") or "")[:900]
    blob = f"{title} {opening}".casefold()

    # Report / diagnostic signals beat a body mention of «коммерческое предложение».
    if any(x in blob for x in ("отчёт", "отчет", "report", "диагностик", "аудит")):
        return REPORT
    if any(x in blob for x in ("презентац", "pptx", "slides")):
        return "presentation"
    if any(x in blob for x in ("стратег", "strategy")):
        return "strategy"
    if any(x in blob for x in ("свот", "swot")):
        return SWOT
    if any(x in blob for x in ("бриф", "brief")):
        return BRIEF
    # Only treat as КП when the SOURCE TITLE itself is a proposal.
    title_l = title.casefold()
    if any(x in title_l for x in ("кп", "коммерческ", "proposal", "offer")):
        return COMMERCIAL_PROPOSAL
    return infer_document_type(title=title, text="")


def build_deliverable_guidance(
    kind: str | None,
    *,
    user_goal: str = "",
    client_name: str | None = None,
) -> str:
    recipient = (client_name or _client_from_goal(user_goal) or "клиента").strip()
    if kind == SWOT:
        return (
            "Deliverable kind: swot (SWOT-анализ).\n"
            f"Produce a SWOT analysis FOR «{recipient}» as the subject company.\n"
            "Required sections (use these headings):\n"
            "- Strengths / Сильные стороны\n"
            "- Weaknesses / Слабые стороны\n"
            "- Opportunities / Возможности\n"
            "- Threats / Угрозы\n"
            "Each section: 4–8 concrete bullets. No commercial proposal, no pricing table.\n"
            f"Title: «SWOT-анализ {recipient}»."
        )
    if kind == ANALYSIS:
        return (
            "Deliverable kind: analysis (аналитический разбор).\n"
            f"Produce an analytical brief ABOUT «{recipient}» for a business meeting.\n"
            "Required sections:\n"
            "- Контекст / компания и рынок\n"
            "- Ключевые факты и цифры\n"
            "- Возможности и риски\n"
            "- Выводы и рекомендации для встречи\n"
            "Not a SWOT table and not a commercial proposal.\n"
            f"Title: «Анализ {recipient}»."
        )
    if kind != COMMERCIAL_PROPOSAL:
        return ""
    return (
        "Deliverable kind: commercial_proposal (КП).\n"
        f"This is a marketing agency commercial proposal TO «{recipient}» — "
        "NOT a company profile, encyclopedic overview, or market report ABOUT the client.\n"
        "Do NOT dedicate most of the document to who the client is (history, products, market share).\n"
        "Required focus (agency → client):\n"
        f"- Title: «Коммерческое предложение для {recipient}» (or equivalent)\n"
        "- Brief understanding of the client's need (2–4 sentences max, not a biography)\n"
        "- Our proposed services / packages and concrete deliverables\n"
        "- Scope of work, timeline / stages\n"
        "- Pricing table or structured price ranges (packages OK with assumptions)\n"
        "- Why us / differentiation / relevant experience\n"
        "- Next steps / contact\n"
        "Client context ≤15% of content; agency offer ≥85%."
    )


def build_attachment_rewrite_guidance(
    *,
    kind: str | None,
    user_goal: str = "",
    client_name: str | None = None,
    source_title: str | None = None,
) -> str:
    """Force structure-preserving adaptation / recreation of an attached source."""
    recreate = _is_recreate_request(user_goal)
    explicit_client = (client_name or _client_from_goal(user_goal) or "").strip()
    source = (source_title or "приложенного документа / скрина").strip()
    kind_label = kind or "document"

    if recreate and not explicit_client:
        return "\n".join(
            [
                "ATTACHMENT RECREATE MODE (mandatory):",
                f"- Source: «{source}» (photo/screenshot or file).",
                "- Reproduce the SAME document as closely as possible in DOCX.",
                "- Keep the same title genre, section outline, and wording from the source extract.",
                "- Do NOT invent a marketing agency pitch, services, pricing, cases, or «Отчёт для нового клиента».",
                "- Do NOT invent a different document type.",
                "- If the source extract is partial, rebuild only what is visible; mark gaps honestly.",
                "- Title must come from the source (or a close paraphrase of the source title), never a generic template title.",
            ]
        )

    recipient = explicit_client or "клиента"
    lines = [
        "ATTACHMENT REWRITE MODE (mandatory):",
        f"- Source file: «{source}».",
        f"- Target brand/client: «{recipient}».",
        f"- Deliverable kind to preserve: {kind_label}.",
        "- Adapt the ATTACHED document: keep the same genre, section outline, and depth.",
        "- Retarget facts, names, examples, and recommendations for the new client/brand.",
        "- Preserve the source visual formatting where a brand profile is available "
        "(fonts, heading/body sizes, colors, page margins). Do not invent a different look.",
        "- Do NOT invent a different document type (e.g. do NOT turn a diagnostic report into a КП).",
        "- Do NOT replace the source with a generic agency commercial proposal template.",
        "- Title must stay in the source genre (e.g. «Отчёт … для Яндекса»), not «Коммерческое предложение…», "
        "unless the user explicitly asked for a КП/proposal.",
        "- Missing client brand-book / brand profile is NOT a blocker — write with available context.",
        "- Never use the placeholder title «Отчёт для нового клиента» unless that is literally the source title.",
    ]
    if kind == REPORT or kind_label == REPORT:
        lines.append(
            "- For reports: keep diagnostic/analysis sections; swap the subject to the new client."
        )
    if kind == COMMERCIAL_PROPOSAL:
        lines.append(
            "- User asked for a commercial proposal while attaching a source — use the source as the brief "
            "for an agency offer, not as a company overview."
        )
    return "\n".join(lines)


def _is_recreate_request(user_goal: str) -> bool:
    lowered = (user_goal or "").casefold()
    return bool(
        re.search(
            r"(такой\s+же|воспроизвед|воссозд|как\s+на\s+(фото|скрине|этом)|"
            r"пришли\s+.{0,20}ворд|сделай\s+.{0,20}ворд)",
            lowered,
        )
    )


def source_document_title(attached_documents: list[dict[str, Any]] | None) -> str | None:
    if not attached_documents:
        return None
    first = attached_documents[0] if isinstance(attached_documents[0], dict) else None
    if not first:
        return None
    raw = str(first.get("title") or "").strip()
    if not raw:
        return None
    name = raw.rsplit(".", 1)[0] if "." in raw else raw
    return name.replace("_", " ").strip() or None


def adapted_document_title(
    *,
    source_title: str | None,
    client_name: str | None,
    deliverable_kind: str | None,
    user_input: str | None = None,
) -> str | None:
    if (
        deliverable_kind == COMMERCIAL_PROPOSAL
        and user_explicitly_wants_kp(user_input)
        and client_name
    ):
        return f"Коммерческое предложение для {client_name}"
    if source_title and client_name:
        return _retarget_company_in_title(source_title, client_name)
    return source_title


def _retarget_company_in_title(source_title: str, client_name: str) -> str:
    updated = re.sub(
        r"(компании|для|под)\s+[«\"]?[^»\"\n]{1,60}[»\"]?",
        rf"\1 {client_name}",
        source_title,
        count=1,
        flags=re.IGNORECASE,
    )
    if updated != source_title and client_name in updated:
        return updated
    if client_name in source_title:
        return source_title
    return f"{source_title} — {client_name}"


def _client_from_goal(user_goal: str) -> str | None:
    lowered = user_goal.lower()
    for marker in (" для ", " for ", " под "):
        if marker in lowered:
            tail = user_goal.split(marker, 1)[-1].strip(" .,:;!?")
            for noise in ("данный документ ", "этот документ ", "документа "):
                if tail.lower().startswith(noise):
                    tail = tail[len(noise) :].strip()
            if tail and len(tail) <= 80:
                return tail
    return None
