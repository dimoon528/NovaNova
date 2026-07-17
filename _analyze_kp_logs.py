import re, sys
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
lines = Path("_backend_logs_30m.txt").read_text(encoding="utf-8", errors="replace").splitlines()
print(f"Total: {len(lines)}")
ts = [m.group(1) for l in lines if (m := re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", l))]
if ts:
    print(f"Range: {ts[0]} .. {ts[-1]}")

print("\n=== EXEC2 (49f7bc14 / 4347747f) key lines ===")
for l in lines:
    if "49f7bc14" in l or "4347747f" in l:
        if re.search(r"ast|writer|quality|revision|render|stream|executor|ERROR|complete|deliver|send|node_name=|plan created|executive agent", l, re.I):
            print(l[:750])

print("\n=== EXEC1 (77f9f8ae / b87f5687) after 18:25:11 ===")
for l in lines:
    if ("77f9f8ae" in l or "b87f5687" in l) and "18:25:" in l:
        print(l[:750])

print("\n=== restart / lifecycle ===")
for l in lines:
    if re.search(r"Started server|Shutting|SIGTERM|graceful|Migrations complete|long polling|Running database", l, re.I):
        print(l[:400])

print("\n=== telegram methods with time ===")
for l in lines:
    m = re.search(r"api\.telegram\.org/bot[^/]+/(\w+)", l)
    if m and m.group(1) != "getUpdates":
        tsm = re.search(r"(\d{2}:\d{2}:\d{2})", l)
        print(f"{tsm.group(1) if tsm else '?'} {m.group(1)}")

print("\n=== soft/hard/force/incomplete/render node/escalate/minio/sendDocument ===")
hits = 0
for l in lines:
    if re.search(r"soft.?fail|hard.?fail|force_deliver|incomplete|ESCALATE|no_deliverable|sendDocument|send_document|minio|node_name=document_render|document_render_skill.*(execut|invok|run)", l, re.I):
        print(l[:750]); hits += 1
print(f"hits={hits}")

print("\n=== ERROR/Exception (non-qdrant) ===")
for l in lines:
    if re.search(r"\b(ERROR|Exception|Traceback|CRITICAL)\b", l) and "Qdrant" not in l and "UserWarning" not in l:
        print(l[:750])
