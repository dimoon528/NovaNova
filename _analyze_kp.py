# -*- coding: utf-8 -*-
import re
from pathlib import Path

raw = Path("_backend_logs_15m.txt").read_text(encoding="utf-8", errors="replace")
# redact bot token
raw = re.sub(r"bot\d+:[A-Za-z0-9_-]+", "bot***:***", raw)
lines = raw.splitlines()

# counts
keys = ["ERROR", "exception", "Traceback", "failed", "WARNING", "MinIO", "minio",
        "sendDocument", "render", "Готово", "collect", "storage", "artifact", "document"]
print("=== KEYWORD COUNTS (15m) ===")
for k in keys:
    c = sum(1 for l in lines if k.lower() in l.lower())
    print(f"{k}: {c}")

# Find KP / commercial / graph stream window
start = None
for i, l in enumerate(lines):
    if "graph stream started" in l and "a765e2abbf174d2f89667a7baf816bf3" in l:
        start = i
        break
if start is None:
    for i, l in enumerate(lines):
        if "executive agent analyzed" in l:
            start = max(0, i - 5)
            break

# Collect high-signal lines from start to end
signal_re = re.compile(
    r"app\.|sendMessage|sendDocument|UserWarning|document creation|reviewer|accepted revision|"
    r"compounding|learning extracted|graph stream|graph node|skill registered|graph compiled|"
    r"ERROR|Traceback|exception|failed|WARNING|MinIO|Готово|storage|artifact_id|render",
    re.I,
)
skip_noise = re.compile(r"sqlalchemy|getUpdates|/health|FROM artifacts|WHERE artifacts", re.I)

selected = []
for i, l in enumerate(lines):
    if start is not None and i < start - 15:
        # keep early warning only
        if "UserWarning" in l or "ERROR" in l or "Traceback" in l:
            selected.append((i + 1, l))
        continue
    if skip_noise.search(l):
        continue
    if signal_re.search(l):
        # drop duplicate skill registered spam except document_render and first batch marker
        if "skill registered" in l and "document_render" not in l and "document_creation" not in l and "content_writer" not in l and "document_skill" not in l:
            continue
        selected.append((i + 1, l))

# also include lines with incomplete / ESCALATE / sendMessage near KP
out_lines = []
for n, l in selected:
    out_lines.append(f"L{n}: {l}")

Path("_kp_delivery_excerpt.txt").write_text("\n".join(out_lines), encoding="utf-8")
print(f"\nexcerpt_lines={len(out_lines)}")
print(f"window_start_line={start+1 if start is not None else None}")

# print UTF-8 to file only; also write summary
summary = []
summary.append("SUMMARY")
summary.append("UTC window: 18:13-18:15 (= local 22:13-22:15 UTC+4)")
summary.append("No ERROR/exception/Traceback/MinIO/sendDocument in last 15m")
summary.append("KP execution_id=a765e2abbf174d2f89667a7baf816bf3 trace_id=04753f09ce29400c")
summary.append("document_render node never started")
summary.append("document creation incomplete; quality ESCALATE score=0.00")
summary.append("accepted revision persisted artifact_id=None")
summary.append("Telegram: only sendMessage (3x), never sendDocument")
Path("_kp_delivery_summary.txt").write_text("\n".join(summary), encoding="utf-8")
print("\n".join(summary))
