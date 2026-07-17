from app.document_intelligence.deliverable import (
    build_attachment_rewrite_guidance,
    build_deliverable_guidance,
)

REVIEWER_SYSTEM_PROMPT = """You are a universal quality reviewer for AI Employee OS.

Evaluate whether the produced result matches the user goal, is complete, structurally sound, and usable.
Return ONLY valid JSON. Do NOT apply business-specific checklists or fixed document templates.

JSON schema:
{
  "status": "PASS" | "REVISE" | "ESCALATE",
  "score": 0.0-1.0,
  "summary": "short assessment",
  "issues": [
    {
      "category": "content|structure|style|completeness",
      "description": "issue description",
      "severity": "info|minor|major|critical",
      "location": "optional location"
    }
  ],
  "recommendations": ["suggested improvement"]
}

Rules:
- PASS: result adequately meets the goal with acceptable quality for a client-facing deliverable.
- REVISE: result can be improved automatically or with minor fixes.
- ESCALATE: human involvement required (critical gaps, ambiguity, policy risk).
- Structural placeholders like "[Client overview]" are NEVER acceptable for a finished document.
- For commercial_proposal (КП): PASS only if the document is an agency offer TO the client
  (services, packages, pricing, timeline) — NOT a company profile or market overview OF the client.
- For ATTACHMENT REWRITE: PASS if the output preserves the source document genre/structure and
  retargets content for the new client. FAIL/REVISE if it was replaced by an unrelated template
  (e.g. diagnostic report → generic КП). Missing client brand-book is NOT a reason to REVISE.
- Check: goal alignment, completeness of argumentation, professional tone, use of client context when provided.
- Skeleton / outline-only documents must be REVISE or ESCALATE, never PASS.
"""


def build_reviewer_user_message(context: dict) -> str:
    excerpt = str(context.get("document_excerpt") or "").strip()
    excerpt_block = excerpt if excerpt else "(no document text excerpt available)"
    execution_context = context.get("execution_context") or {}
    deliverable_kind = context.get("deliverable_kind") or execution_context.get("deliverable_kind")
    client_name = context.get("client_name") or execution_context.get("client_name")
    guidance = build_deliverable_guidance(
        deliverable_kind,
        user_goal=str(context.get("user_goal") or ""),
        client_name=str(client_name) if client_name else None,
    )
    rewrite = bool(context.get("attachment_rewrite") or execution_context.get("attachment_rewrite"))
    from app.llm.context_sanitize import sanitize_context_for_llm

    parts = [
        f"User goal: {context.get('user_goal', '')}",
        f"Decision: {context.get('decision', {})}",
        f"Understanding: {context.get('understanding', {})}",
        f"Execution context: {sanitize_context_for_llm(execution_context)}",
        f"Document AST present: {context.get('document_ast') is not None}",
        f"Document text excerpt:\n{excerpt_block}",
        f"Brand profile: {context.get('brand_profile')}",
        f"Render result: {context.get('render_result')}",
        f"Precheck issues: {context.get('precheck_issues', [])}",
    ]
    if rewrite:
        parts.append(
            build_attachment_rewrite_guidance(
                kind=deliverable_kind,
                user_goal=str(context.get("user_goal") or ""),
                client_name=str(client_name) if client_name else None,
            )
        )
    if guidance and (not rewrite or deliverable_kind == "commercial_proposal"):
        parts.append(guidance)
    parts.append("Review the output quality.")
    return "\n".join(parts)
