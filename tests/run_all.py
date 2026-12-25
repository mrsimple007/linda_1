"""Every offline test, one command: python tests/run_all.py   (exit 1 if any fails). Run it before every push (no CI).
stt_smoke.py is left out: it needs the local Whisper model and a microphone."""
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
TESTS = ["router_test", "understand_test", "digest_test", "telegram_topics_test", "topics_features_test",
         "telegram_backlog_test", "phd_test", "clients_test", "finance_test", "progress_dates_test", "chess_coach_test",
         "test_safety", "test_server", "health_test", "gateway_test", "inbox_test", "apply_email_test", "index_test", "payments_test", "whats_new_test", "weekly_report_test", "receipts_test", "project_files_test", "lessons_test", "eval_test", "about_test", "selfcheck_test", "friend_test", "quiet_test", "package_test", "job_ad_test", "airoute_test", "repeat_test", "strong_test", "letter_gate_test", "weekly_goals_test", "names_test", "smoke", "smoke_v3"]

failed = []
for name in TESTS:
    t0 = time.time()
    r = subprocess.run([sys.executable, str(HERE / f"{name}.py")], capture_output=True, text=True, timeout=600)
    ok = r.returncode == 0
    print(f"{'✅' if ok else '❌'} {name} ({time.time() - t0:.1f}s)")
    if not ok:
        failed.append(name)
        print("\n".join((r.stdout + r.stderr).strip().splitlines()[-15:]))
print(f"\n{len(TESTS) - len(failed)} of {len(TESTS)} passed" + (f"; failed: {', '.join(failed)}" if failed else ""))
sys.exit(1 if failed else 0)
