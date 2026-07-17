from app.document_intelligence.deliverable import (
    build_attachment_rewrite_guidance,
    build_deliverable_guidance,
    source_document_title,
)

DOCUMENT_CREATION_SYSTEM_PROMPT = """You are a document structure planner for AI Employee OS.

Your task is to design a universal document structure (AST) from user intent.
Return ONLY valid JSON.

Rules:
- Create structure only. Do NOT write final business copy.
- Use short structural placeholders in paragraph content, e.g. "[Proposed services section]".
- When deliverable guidance is provided (e.g. commercial_proposal), follow it for section outline.
- Prefer status "ready" with a full usable AST whenever the goal is clear enough to outline sections
  (e.g. КП / proposal with client type, channel, budget). Soft gaps — audience details, competitors,
  market estimates, typical pricing — are NOT blockers: still return "ready" and list assumptions
  in metadata.assumptions. Do NOT return "incomplete" for soft gaps.
- Return status "incomplete" ONLY for hard blockers (unknown what to sell / who the client is such
  that any outline would be empty or misleading). Put blockers in missing_information.
- When adapting OR recreating an attached source document / screenshot: mirror its section
  outline and genre; do not replace it with a commercial proposal or generic agency report
  template unless the user asked for a КП. Never invent title «Отчёт для нового клиента».
- For commercial_proposal (КП): structure an agency offer TO the client — NOT a company overview
  about the client. Avoid sections like "История компании", "Обзор рынка клиента" as the main body.
- Supported node types: document, section, heading, paragraph, table, table_row, table_cell, image.
- Prefer tables as: node_type "table" with attributes.rows = [["col1","col2"], ...].
  table_row / table_cell children are also accepted.
- document_type must be a generic format: docx, pptx, or pdf.

JSON schema:
{
  "status": "ready" | "incomplete",
  "document_type": "docx" | "pptx" | "pdf",
  "missing_information": ["..."],
  "metadata": {"title": "...", "summary": "...", "assumptions": ["..."]},
  "ast": {
    "node_type": "document",
    "content": "...",
    "attributes": {},
    "children": [
      {
        "node_type": "section",
        "content": "...",
        "attributes": {},
        "children": [
          {"node_type": "heading", "content": "...", "attributes": {}, "children": []},
          {"node_type": "paragraph", "content": "[structural placeholder]", "attributes": {}, "children": []}
        ]
      }
    ]
  }
}
"""


def build_creation_user_message(
    *,
    user_goal: str,
    context: dict,
    brand_profile: dict | None,
    document_type: str | None,
    deliverable_kind: str | None = None,
    client_name: str | None = None,
    requirements: list[str],
    capabilities: list[dict[str, str]],
) -> str:
    kind = deliverable_kind or context.get("deliverable_kind")
    client = client_name or context.get("client_name")
    guidance = build_deliverable_guidance(kind, user_goal=user_goal, client_name=client)
    source = _format_source_attachments(context)
    rewrite = bool(context.get("attachment_rewrite")) or bool(source)
    rewrite_guidance = ""
    if rewrite:
        rewrite_guidance = build_attachment_rewrite_guidance(
            kind=kind,
            user_goal=user_goal,
            client_name=client,
            source_title=source_document_title(context.get("attached_documents")),
        )
    parts = [
        f"User goal: {user_goal}",
        f"Document format hint: {document_type or 'infer from goal (docx/pptx/pdf)'}",
    ]
    if rewrite_guidance:
        parts.append(rewrite_guidance)
    if guidance and not rewrite:
        # KP template only when NOT adapting an attached non-KP source.
        parts.append(guidance)
    elif guidance and kind == "commercial_proposal":
        parts.append(guidance)
    if source:
        parts.append(
            "Source document(s) / screenshot extract — PRIMARY content to reproduce or adapt. "
            "Do not invent a different document:\n" + source
        )
    from app.llm.context_sanitize import sanitize_context_for_llm

    parts.extend(
        [
            f"Requirements: {requirements}",
            f"Execution context: {sanitize_context_for_llm(context)}",
            f"Brand profile: {brand_profile or {}}",
            f"Available capabilities: {capabilities}",
            "Design the document AST structure.",
        ]
    )
    return "\n".join(parts)


def _format_source_attachments(context: dict) -> str:
    blocks: list[str] = []
    docs = list(context.get("attached_documents") or [])
    extensions = context.get("extensions") if isinstance(context.get("extensions"), dict) else {}
    if not docs:
        docs = list(extensions.get("attached_documents") or [])
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        title = doc.get("title") or "document"
        text = (doc.get("text") or "").strip()
        if not text:
            continue
        suffix = " (обрезано)" if doc.get("truncated") else ""
        blocks.append(f"[Источник: {title}]{suffix}\n{text}")
    if not blocks:
        images = list(context.get("attached_images") or [])
        if not images:
            images = list(extensions.get("attached_images") or [])
        for idx, image in enumerate(images, start=1):
            if not isinstance(image, dict):
                continue
            desc = (image.get("description") or "").strip()
            if not desc:
                continue
            title = image.get("filename") or f"скрин {idx}"
            blocks.append(f"[Источник (изображение): {title}]\n{desc}")
    return "\n\n".join(blocks)
