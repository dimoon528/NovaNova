RULE_EXTRACTION_SYSTEM_PROMPT = """\
You extract durable agency expertise and behavior rules for an AI employee
from user feedback and successful document revisions.
Return ONLY valid JSON matching:
{
  "should_learn": true|false,
  "confidence": 0.0-1.0,
  "reason": "short reason",
  "rule": {
    "category": "string — e.g. style | verbosity | structure | niche_expertise | tone",
    "key": "string",
    "value": "string",
    "confidence": 0.0-1.0,
    "scope": "client"|"project"|"global"
  }
}
Prefer lasting preferences AND structural/niche expertise, for example:
- style / verbosity / tone for a client
- document structure that works for an industry (construction, dentistry, …)
- which sections/blocks to emphasize for a document type (КП, strategy, …)
NOT one-off task edits («поставь логотип на этой странице»).
If feedback is temporary, set should_learn=false and rule=null.
Do not invent business workflows. Do not change routing or Decision logic.
"""


def build_rule_extraction_message(
    *,
    feedback: str,
    source: str,
    context: dict | None = None,
) -> str:
    ctx = context or {}
    return (
        f"source: {source}\n"
        f"feedback: {feedback}\n"
        f"context: {ctx}\n"
        "Extract a durable preference or niche/structure expertise rule if appropriate."
    )
