from pathlib import Path
import json
p=Path(__file__).parent
r=json.loads((p/"FINAL_SOURCE_VERIFICATION.json").read_text())
assert r["phase"]=="passed" and r["python_blocks_compiled"]==15 and r["service_calls_signature_and_scope_checked"]==11
assert r["mapped_episode_fields_checked"] and r["missing_context_refused"] and r["application_imports"]==0 and r["database_or_provider_calls"]==0
d=json.loads((p/"RENDER_REVIEWED.public.json").read_text())
assert d["visual_review"]["phase"]=="passed" and d["geometry"]["nodes"]==8 and d["geometry"]["edges"]==9 and d["blocked_external_origins"]==[] and d["all_owned_browser_server_processes_terminal"]
original=json.loads((p/"ORIGINAL_FINDINGS.public.json").read_text())
assert len(original["issues"])==4
print("Passed original findings, bounded source verification and actual rendered-diagram joins; full documentation remains open.")
