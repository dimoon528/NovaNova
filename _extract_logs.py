import re
path = "_backend_logs_15m.txt"
with open(path, "r", encoding="utf-8", errors="replace") as f:
    lines = f.readlines()

skip_sub = [
    "sqlalchemy",
    "getUpdates",
    '"GET /health',
    "INFO sqlalchemy",
]
out = []
for i, l in enumerate(lines):
    low = l.lower()
    if any(s.lower() in low for s in skip_sub):
        continue
    if re.search(r"^\s*ai-employee-backend\s+\|\s+(FROM|WHERE|LIMIT|JOIN|ORDER|SELECT|AND |OR |LEFT |RIGHT |GROUP |HAVING |VALUES |RETURNING |UPDATE |INSERT |DELETE )\b", l):
        # keep INSERT INTO artifacts etc via separate pass; skip bare SQL continuations that are only SELECT noise
        if "INSERT INTO" not in l and "UPDATE " not in l.upper():
            if l.strip().startswith("ai-employee-backend  | FROM ") or l.strip().startswith("ai-employee-backend  | WHERE ") or "SELECT " in l and "artifacts" not in l.lower():
                pass
    # simpler: keep app.* logger lines and errors/warnings and telegram non-getUpdates and document related
    keep = False
    if "| app." in l or "UserWarning" in l or "Traceback" in l or "Error" in l or "ERROR" in l:
        keep = True
    if re.search(r"artifact|document|sendDocument|MinIO|minio|render|Готово|collect|storage|failed|WARNING|exception", l, re.I):
        keep = True
    if "sendMessage" in l or "sendDocument" in l or "sendPhoto" in l:
        keep = True
    if "openrouter" in low or "LLM " in l:
        keep = True
    if "Migrations" in l or "Starting AI" in l or "Telegram long" in l or "Uvicorn" in l or "startup" in l or "Started server" in l:
        keep = True
    if keep and "sqlalchemy" not in low:
        s = l.rstrip()
        if len(s) > 400:
            s = s[:400] + "..."
        out.append(f"L{i+1}: {s}")

with open("_backend_relevant.txt", "w", encoding="utf-8") as f:
    f.write("\n".join(out))
print(f"relevant_count={len(out)}")
print("---")
print("\n".join(out))
