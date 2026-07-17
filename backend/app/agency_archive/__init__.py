"""Agency archive package — ingest past docs into Knowledge for stronger Writer context."""

from app.agency_archive.ingest import AgencyArchiveIngestor
from app.agency_archive.models import ArchiveIngestResult, StructureTemplate
from app.agency_archive.structure import extract_structure_template, infer_document_type, infer_niche
from app.agency_archive.watcher import AgencyArchiveWatcher, ArchiveWatcherConfig

__all__ = [
    "AgencyArchiveIngestor",
    "AgencyArchiveWatcher",
    "ArchiveIngestResult",
    "ArchiveWatcherConfig",
    "StructureTemplate",
    "extract_structure_template",
    "infer_document_type",
    "infer_niche",
]
