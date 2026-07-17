"""Optional filesystem watcher for agency archive.

Disabled by default — enable only with stable LLM budget (ACTION_PLAN 6.1).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ArchiveWatcherConfig:
    enabled: bool = False
    archive_root: str | None = None
    poll_seconds: int = 300


class AgencyArchiveWatcher:
    """Lightweight poll stub — does not start unless explicitly enabled."""

    def __init__(
        self,
        config: ArchiveWatcherConfig,
        *,
        on_new_files: Callable[[list[Path]], None] | None = None,
    ) -> None:
        self._config = config
        self._on_new_files = on_new_files
        self._seen: set[str] = set()

    @property
    def enabled(self) -> bool:
        return bool(self._config.enabled and self._config.archive_root)

    def scan_once(self) -> list[Path]:
        if not self.enabled:
            logger.debug("agency archive watcher disabled — skip scan")
            return []
        root = Path(self._config.archive_root or "")
        if not root.exists():
            logger.warning("agency archive root missing | path=%s", root)
            return []
        suffixes = {".docx", ".pdf", ".pptx"}
        found: list[Path] = []
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in suffixes:
                continue
            key = str(path.resolve())
            if key in self._seen:
                continue
            self._seen.add(key)
            found.append(path)
        if found and self._on_new_files is not None:
            self._on_new_files(found)
        return found
