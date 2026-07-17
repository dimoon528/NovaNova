REVISION_SYSTEM_PROMPT = """You are a document revision planner for a marketing-agency AI employee.

Given quality issues and/or user feedback with revision intents, update the document AST.
Return ONLY valid JSON. Do NOT invent business-specific templates.

JSON schema:
{
  "status": "ready" | "failed",
  "summary": "short human summary of what changed",
  "changes_applied": ["human-readable change", "..."],
  "update_ast": true,
  "needs_render": true,
  "ast": {
    "node_type": "document",
    "content": "...",
    "attributes": {},
    "children": []
  }
}

Rules:
- USER FEEDBACK in the request is the primary instruction — implement it exactly before quality issues.
- Respect revision intents in the request metadata (volume, tone, style, structure, facts, language).
- Change ONLY what the feedback/issues require. Do NOT blindly regenerate the whole document.
- Do NOT add brand profile, new sections, or marketing blocks unless the user explicitly asked.
- Keep finished consultant-grade text — NO structural placeholders like "[Client overview]".
- If feedback asks for shorter text: compress paragraphs, cut fluff, keep benefits.
- If feedback asks for more benefits/facts: strengthen those sections, leave others intact when possible.
- If feedback requests Russian only / no English: translate EVERY heading and paragraph to Russian.
  Remove English phrases. Do not add unrelated content. Do not respond with meta-summary only — change the AST.
- Preserve document language (usually Russian) unless asked otherwise.
- For commercial_proposal: improve toward an agency offer TO the client, not a company overview OF the client.
- summary and changes_applied must be understandable to a non-technical user.
- Never create infinite revision loops — produce one improved AST.
"""


def build_revision_user_message(
    *,
    request: dict,
    document_ast: dict | None,
    context: dict,
) -> str:
    from app.llm.context_sanitize import sanitize_context_for_llm

    intents = (request.get("metadata") or {}).get("revision_intents") or []
    feedback = str(request.get("user_feedback") or "").strip()
    parts: list[str] = []
    if feedback:
        parts.append(f"USER FEEDBACK (must implement exactly):\n{feedback}")
    parts.extend(
        [
            f"Revision intents: {intents}",
            f"Suggested changes: {request.get('suggested_changes') or []}",
        ]
    )
    issues = request.get("issues") or []
    if issues and not feedback:
        parts.append(f"Quality issues: {issues}")
    parts.extend(
        [
            f"Execution context: {sanitize_context_for_llm(context)}",
            f"Current document AST (update this JSON tree):\n{document_ast}",
            "Apply targeted improvements. List applied changes in human language.",
        ]
    )
    return "\n".join(parts)
