"""Backup/restore helpers for PostgreSQL.

Backup
------
From host (with postgresql-client installed):

  set DATABASE_URL=postgresql+asyncpg://ai_employee:change-me@localhost:5433/ai_employee_os
  python backend/scripts/backup_postgres.py --output backups/local.dump

Inside backend container:

  docker compose exec backend python scripts/backup_postgres.py --output backups/container.dump

Production (recommended nightly cron on the host):

  0 3 * * * cd /path/to/ai-employee-os && \\
    docker compose -f docker-compose.prod.yml --env-file .env.production \\
    exec -T backend python scripts/backup_postgres.py --output backups/nightly-$(date +\\%F).dump

Retention: keep ~7 daily dumps under the `backend_backups` volume; delete older files manually
or with `find backups -name 'nightly-*.dump' -mtime +7 -delete`.

Restore
-------
  python backend/scripts/restore_postgres.py --input backups/local.dump --clean

Production tip: stop writers or take a maintenance window before --clean restore.

Trace_id ops
------------
Every API request gets `X-Trace-Id` (see middleware in `app/main.py`). Logs include
`trace_id=...`. For a live process: `GET /api/v1/traces/{trace_id}` (in-memory; lost on restart).
For durable investigation after restart: grep structured logs by `trace_id`.

Agency archive ingest (Stage 8.9)
---------------------------------
Offline bootstrap of exemplars from on-disk client folders (no watcher / no LLM burn):

  docker compose exec backend python scripts/ingest_agency_archive.py \\
    --archive-root /data/agency_archive \\
    --agency-name "NOVA Agency" \\
    --max-files 200

Requires mounted archive at `AGENCY_ARCHIVE_PATH` (see compose). Run once after deploy when LLM
budget is stable enough for optional migration LLM steps inside `KnowledgeMigrationService`.
Keep `AGENCY_ARCHIVE_WATCH_ENABLED=false` until credits are predictable.
"""
