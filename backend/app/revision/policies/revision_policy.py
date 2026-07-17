MAX_AUTOMATIC_REVISIONS = 1
MAX_USER_REVISIONS = 10


def can_auto_revise(revision_count: int, max_revisions: int = MAX_AUTOMATIC_REVISIONS) -> bool:
    """Graph quality-loop: at most one automatic revise without user input."""
    return revision_count < max_revisions


def should_wait_for_user(revision_count: int, max_revisions: int = MAX_AUTOMATIC_REVISIONS) -> bool:
    return revision_count >= max_revisions


def can_user_revise(revision_count: int, max_revisions: int = MAX_USER_REVISIONS) -> bool:
    """User-driven revise rounds in one task (Telegram free speech / revise UX)."""
    return revision_count < max_revisions


def next_revision_count(current: int) -> int:
    return max(0, current) + 1
