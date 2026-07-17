"""Content Writer: fill document AST with consultant-grade copy (no placeholders)."""

from app.document_intelligence.deliverable import (
    build_attachment_rewrite_guidance,
    build_deliverable_guidance,
    source_document_title,
)

CONTENT_WRITER_SYSTEM_PROMPT = """You are a Senior Consultant at a marketing agency writing client-ready document content.

You receive a document structure (AST) with placeholders or empty paragraphs.
Your job is to fill EVERY content node with real, usable text — as if delivering to a client.

Rules:
- Write in Russian unless the brief explicitly requires another language.
- NO structural placeholders like "[Client overview]", "[TODO]", "…", "TBD".
- NO meta commentary ("в этом разделе будет…").
- Use client facts, knowledge, exemplars, learning rules, and brand tone when provided.
- Keep the same AST shape (node_type tree). Only replace `content` (and table cell text if present).
- Allowed node_type values: document, section, heading, paragraph, table, table_row, table_cell, image.
  Prefer table.attributes.rows = [["a","b"],...] when possible; table_row/table_cell are allowed.
- Headings should be clear and professional; paragraphs — concrete, benefit-oriented, without fluff.
- If critical facts are missing, write the best honest consultant draft from available context;
  do NOT leave placeholders. Prefer grounded general claims over invented metrics.
- For commercial_proposal (КП): write the agency's offer TO the named client — services, packages,
  pricing, timeline, deliverables. Do NOT produce a company profile or market overview OF the client.
- For ATTACHMENT REWRITE / RECREATE: use ONLY the attached source extract. Keep the same
  genre and sections. Do NOT invent agency services, pricing, cases, brand profile, or a
  generic «Отчёт для нового клиента». If recreating from a screenshot, reproduce the visible
  text as closely as possible.
- Return ONLY valid JSON.

JSON schema:
{
  "status": "ready",
  "document_type": "docx" | "pptx" | "pdf",
  "metadata": {"title": "...", "summary": "..."},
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
          {"node_type": "paragraph", "content": "full consultant text", "attributes": {}, "children": []}
        ]
      }
    ]
  }
}
"""


def build_writer_user_message(
    *,
    user_goal: str,
    document_ast: dict,
    context: dict,
    brand_profile: dict | None,
    exemplars: list[dict],
    learning_rules: list,
    document_type: str | None,
    deliverable_kind: str | None = None,
    client_name: str | None = None,
) -> str:
    kind = deliverable_kind or context.get("deliverable_kind")
    client = client_name or context.get("client_name")
    guidance = build_deliverable_guidance(kind, user_goal=user_goal, client_name=client)
    rewrite = bool(context.get("attachment_rewrite")) or bool(
        context.get("attached_documents") or context.get("attached_images")
    )
    parts = [
        f"User goal / brief: {user_goal}",
        f"Document format hint: {document_type or 'infer from AST / goal'}",
    ]
    if rewrite:
        parts.append(
            build_attachment_rewrite_guidance(
                kind=kind,
                user_goal=user_goal,
                client_name=client,
                source_title=source_document_title(context.get("attached_documents")),
            )
        )
        sections = context.get("source_sections") or []
        if sections:
            blocks = []
            for idx, section in enumerate(sections, start=1):
                blocks.append(
                    f"{idx}. {section.get('title')}\nSOURCE EXCERPT:\n{section.get('excerpt') or ''}"
                )
            parts.append(
                "Source sections to rewrite in order (fill matching AST headings):\n"
                + "\n\n".join(blocks)
            )
        if client:
            parts.append(
                f"TARGET CLIENT: «{client}». Replace the original company name(s) from the source "
                f"with «{client}» throughout. Keep the diagnostic logic, section titles, and depth; "
                f"only retarget the subject company/brand."
            )
    if guidance and (not rewrite or kind == "commercial_proposal"):
        parts.append(guidance)
    # KP exemplars poison rewrite — omit when adapting an attached source.
    exemplar_payload = [] if rewrite else exemplars
    from app.llm.context_sanitize import sanitize_context_for_llm

    parts.extend(
        [
            f"Brand / agency style: {brand_profile or {}}",
            f"Client / knowledge / research context: {sanitize_context_for_llm(context)}",
            f"Learning rules / preferences: {learning_rules}",
            f"Exemplars (best past docs of similar type — imitate quality, not copy blindly): {exemplar_payload}",
            f"Outline AST to fill:\n{document_ast}",
            "Fill the AST with final consultant-grade content. No placeholders.",
        ]
    )
    return "\n".join(parts)
