#!/usr/bin/env bash
# ==============================================================================
# scripts/run_daily_prod.sh
# Production Execution Script for macOS launchd Scheduled Morning Run.
# Executes inside the dedicated 'linkedinjobsearchautomation-prod' worktree on 'main'.
# ==============================================================================

set -euo pipefail

# 1. Determine directories
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

# Target execution directory: sibling production worktree or fallback to repo dir
PROD_WORKTREE_DIR="$(cd "${REPO_DIR}/.." && pwd)/linkedinjobsearchautomation-prod"
TARGET_DIR="${REPO_DIR}"
if [[ -d "${PROD_WORKTREE_DIR}" ]]; then
    TARGET_DIR="${PROD_WORKTREE_DIR}"
fi

cd "${TARGET_DIR}"

LOG_DIR="${TARGET_DIR}/data/logs"
mkdir -p "${LOG_DIR}"
RUN_LOG="${LOG_DIR}/launchd_stdout.log"
ERR_LOG="${LOG_DIR}/launchd_stderr.log"

echo "================================================================" >> "${RUN_LOG}"
echo "[$(date -u +"%Y-%m-%dT%H:%M:%SZ")] Launching Scheduled Daily Pipeline" >> "${RUN_LOG}"
echo "Execution Directory: ${TARGET_DIR}" >> "${RUN_LOG}"

# 2. Check and wait for network connectivity (up to 90s) if machine just woke up
echo "Checking network connectivity..." >> "${RUN_LOG}"
NET_READY=false
for i in {1..18}; do
    if curl -s -m 5 https://github.com >/dev/null 2>&1 || ping -c 1 8.8.8.8 >/dev/null 2>&1; then
        echo "✅ Network connectivity confirmed (attempt ${i}/18)." >> "${RUN_LOG}"
        NET_READY=true
        break
    fi
    echo "Waiting for network connectivity (attempt ${i}/18)..." >> "${RUN_LOG}"
    sleep 5
done

if [[ "${NET_READY}" != "true" ]]; then
    echo "🚨 Error: Network connectivity could not be established within 90s." >> "${RUN_LOG}"
    echo "   Aborting scheduled run to prevent offline failures. launchd will retry." >> "${RUN_LOG}"
    exit 75  # EX_TEMPFAIL
fi

# 3. Synchronize latest production code from origin/main
if [[ -d "${PROD_WORKTREE_DIR}" ]] && [[ "${TARGET_DIR}" == "${PROD_WORKTREE_DIR}" ]] && [[ "${NET_READY}" == "true" ]]; then
    echo "Updating production worktree to latest origin/main..." >> "${RUN_LOG}"
    git checkout -- data/config data/logs data/profile 2>/dev/null || true
    git pull origin main >> "${RUN_LOG}" 2>&1 || true
fi

# 3. Source environment and virtualenv
VENV_PYTHON="${REPO_DIR}/venv/bin/python"
if [[ ! -f "${VENV_PYTHON}" ]]; then
    VENV_PYTHON="python3"
fi

if [[ -f "${TARGET_DIR}/.env" ]]; then
    # Safely export environment variables from .env without failing on unquoted spaces
    while IFS='=' read -r raw_key raw_val || [[ -n "${raw_key}" ]]; do
        key="$(echo "${raw_key}" | xargs)"
        if [[ -z "${key}" ]] || [[ "${key}" == \#* ]]; then
            continue
        fi
        val="${raw_val%\"}"
        val="${val#\"}"
        val="${val%\'}"
        val="${val#\'}"
        export "${key}=${val}"
    done < "${TARGET_DIR}/.env"
fi

# 4. Execute scheduled automation pipeline using a daily morning sentinel:
# - First run of each calendar day (regardless of wake hour, even >=10:00 AM): Full Morning Pipeline + Email Briefing
# - Subsequent runs on the same day: Intraday / Afternoon Fast Sync + LinkedIn Sniper + Naukri Resdex Peak Refresh
CMD_PREFIX=""
if command -v caffeinate >/dev/null 2>&1; then
    CMD_PREFIX="caffeinate -dimsu"
fi
if command -v taskpolicy >/dev/null 2>&1; then
    CMD_PREFIX="${CMD_PREFIX} taskpolicy -b"
fi
if command -v nice >/dev/null 2>&1; then
    CMD_PREFIX="${CMD_PREFIX} nice -n 15"
fi

# Advisory lockfile shared across dev & prod worktrees prevents launchd discovery & Antigravity Autopilot from colliding on CDP 9222
SHARED_LOCK_DIR="${REPO_DIR}/data/logs"
mkdir -p "${SHARED_LOCK_DIR}" 2>/dev/null || SHARED_LOCK_DIR="${LOG_DIR}"

# Master Focus Shield: honor 1-click Interview DND toggle & active Zoom meetings (CptHost) with zero Chrome popups
if [[ -f "${SHARED_LOCK_DIR}/.interview_dnd" ]] || [[ -f "${LOG_DIR}/.interview_dnd" ]]; then
    echo "🎙️ Interview DND active (.interview_dnd present); skipping launchd discovery tick cleanly (zero Chrome popups)." >> "${RUN_LOG}"
    exit 0
fi
if command -v pgrep >/dev/null 2>&1 && pgrep -x CptHost >/dev/null 2>&1; then
    echo "🎥 Active Zoom call detected (CptHost); skipping launchd discovery tick cleanly (zero Chrome popups)." >> "${RUN_LOG}"
    exit 0
fi

LOCK_FILE="${SHARED_LOCK_DIR}/.pipeline_active.lock"
exec 9>"${LOCK_FILE}"
if command -v flock >/dev/null 2>&1; then
    if ! flock -n 9; then
        echo "⏳ Another discovery/autopilot run holds ${LOCK_FILE}; skipping overlapping launchd tick cleanly." >> "${RUN_LOG}"
        exit 0
    fi
fi

TODAY_STR="$(date +%Y-%m-%d)"
MORNING_SENTINEL="${LOG_DIR}/.morning_run_${TODAY_STR}"
# Clean up morning sentinels older than 7 days
find "${LOG_DIR}" -maxdepth 1 -name ".morning_run_*" -mtime +7 -delete 2>/dev/null || true

CURRENT_HOUR="$(date +%H)"
if [[ -f "${MORNING_SENTINEL}" ]]; then
    echo "Executing Intraday Fast Sync, LinkedIn Sniper (<3h & <24h) & Naukri Resdex Refresh (Hour=${CURRENT_HOUR}, sentinel present)..." >> "${RUN_LOG}"
    ${CMD_PREFIX} "${VENV_PYTHON}" main.py sync-ci --fetch-remote >> "${RUN_LOG}" 2>> "${ERR_LOG}" || {
        echo "⚠️ Afternoon CI sync exited with code $?" >> "${RUN_LOG}"
    }
    # If GitHub Actions dropped or delayed a scheduled cron run (>3.5h stale), trigger remote workflow and run local portal-sniper fallback
    if "${VENV_PYTHON}" -c '
import json, datetime, sys
from pathlib import Path
p = Path("data/ci_inbox/latest_ci_drops.json")
if not p.exists():
    sys.exit(0)
try:
    b = json.loads(p.read_text())
    dt = datetime.datetime.fromisoformat(str(b.get("generated_at", "")).removesuffix("Z").replace("+00:00", ""))
    age_h = (datetime.datetime.utcnow() - dt).total_seconds() / 3600.0
    sys.exit(0 if age_h > 3.5 else 1)
except Exception:
    sys.exit(0)
'; then
        echo "⚡ Remote CI bundle is >3.5h old (GitHub cron delayed/skipped) -> Triggering gh workflow & running local portal-sniper delta scan..." >> "${RUN_LOG}"
        if command -v gh >/dev/null 2>&1; then
            gh workflow run daily_portal_sniper.yml >/dev/null 2>&1 || true
        fi
        ${CMD_PREFIX} "${VENV_PYTHON}" main.py portal-sniper --hours 24 >> "${RUN_LOG}" 2>> "${ERR_LOG}" || true
        ${CMD_PREFIX} "${VENV_PYTHON}" main.py sync-ci >> "${RUN_LOG}" 2>> "${ERR_LOG}" || true
    fi
    ${CMD_PREFIX} "${VENV_PYTHON}" main.py search --source sniper >> "${RUN_LOG}" 2>> "${ERR_LOG}" || {
        echo "⚠️ Afternoon LinkedIn Sniper (<24h) pass exited with code $?" >> "${RUN_LOG}"
    }
    ${CMD_PREFIX} "${VENV_PYTHON}" scripts/naukri_pinger.py >> "${RUN_LOG}" 2>> "${ERR_LOG}" || {
        echo "⚠️ Afternoon Naukri refresh exited with code $?" >> "${RUN_LOG}"
    }
else
    echo "Executing Daily Full Morning Pipeline (Hour=${CURRENT_HOUR}, sentinel=${MORNING_SENTINEL}): ${CMD_PREFIX} ${VENV_PYTHON} main.py daily --skip-tests" >> "${RUN_LOG}"
    if ${CMD_PREFIX} "${VENV_PYTHON}" main.py daily --skip-tests >> "${RUN_LOG}" 2>> "${ERR_LOG}"; then
        date -u +"%Y-%m-%dT%H:%M:%SZ" > "${MORNING_SENTINEL}"
        echo "✅ Morning sentinel recorded: ${MORNING_SENTINEL}" >> "${RUN_LOG}"
    else
        echo "⚠️ Daily run exited with error code $? (sentinel not set so next tick retries full morning run)" >> "${RUN_LOG}"
    fi
fi

echo "[$(date -u +"%Y-%m-%dT%H:%M:%SZ")] Daily Pipeline Execution Finished" >> "${RUN_LOG}"

# 4b. Dead-Man's-Switch Watchdog: alert if Antigravity Autopilot is stale (>26h) or stalled while queues have work
"${VENV_PYTHON}" main.py autopilot-watchdog --notify >> "${RUN_LOG}" 2>> "${ERR_LOG}" || true

# 4c. Reap dedicated idle .browser_data Chrome after discovery when zero approved/parked HITL jobs remain
"${VENV_PYTHON}" -c '
from pathlib import Path
from src.notifier.system_health import reap_idle_cdp_chrome_if_safe
approved_cnt = sum(1 for _ in Path("data/approved_queue").glob("*.json")) if Path("data/approved_queue").exists() else 0
if approved_cnt == 0:
    res = reap_idle_cdp_chrome_if_safe(parked_tabs_count=0)
    if res.get("reaped"):
        print(f"🧹 Reaped idle dedicated Chrome after launchd discovery ({res.get(\"freed_approx_rss_mb\", 0)} MB freed).")
' >> "${RUN_LOG}" 2>> "${ERR_LOG}" || true

echo "================================================================" >> "${RUN_LOG}"

# 5. Log maintenance: Truncate logs if exceeding 10,000 lines
for log_file in "${RUN_LOG}" "${ERR_LOG}"; do
    if [[ -f "${log_file}" ]] && [[ $(wc -l < "${log_file}") -gt 10000 ]]; then
        tail -n 5000 "${log_file}" > "${log_file}.tmp" && mv "${log_file}.tmp" "${log_file}"
    fi
done

