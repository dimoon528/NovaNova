import re, sys
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
lines = Path("_backend_logs_30m.txt").read_text(encoding="utf-8", errors="replace").splitlines()

print("=== lines 18:25:11 .. 18:25:30 (non-sql, non-getUpdates) ===")
for l in lines:
    if re.search(r"18:25:(1[1-9]|2[0-9])", l) and not re.search(r"sqlalchemy|getUpdates|SELECT |FROM |BEGIN|COMMIT", l):
        print(l[:700])

print("\n=== graph stream status / completed / failed / cancelled ===")
for l in lines:
    if re.search(r"graph stream|execution.*(completed|failed|cancelled|status=)|force|soft|hard|incomplete|ESCALATE|no_deliverable|document_render", l, re.I):
        if "getUpdates" not in l and "sqlalchemy" not in l:
            print(l[:700])

print("\n=== placeholders / writer success EXEC1 ===")
for l in lines:
    if "77f9f8ae" in l and re.search(r"writer|placeholder|ast|quality|revision", l, re.I):
        print(l[:700])

print("\n=== skill registered timestamps (proxy for rebuild) ===")
for l in lines:
    if "document_render_skill" in l and "skill registered" in l:
        print(l[:400])
