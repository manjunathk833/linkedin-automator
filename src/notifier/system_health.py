"""
Unified 5-System Health Monitor, Autopilot Pre-Flight Resource/Interview Shield,
Indirect Prompt-Injection Sanitizer, Idle CDP Chrome Reaper & Dead-Man's-Switch Watchdog.

Zero paid APIs, strictly local/read-only except explicit DND toggle, idle `.browser_data`
reaping, and opt-in watchdog notifications.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import signal
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = PROJECT_ROOT / "data"
LOGS_DIR = DATA_DIR / "logs"
_SHARED_DB_PATH = DATA_DIR / "app_database.db"
SHARED_LOGS_DIR = (_SHARED_DB_PATH.resolve().parent / "logs") if _SHARED_DB_PATH.exists() else LOGS_DIR
PENDING_DIR = DATA_DIR / "pending_queue"
APPROVED_DIR = DATA_DIR / "approved_queue"
INTERVIEW_DND_FILE = SHARED_LOGS_DIR / ".interview_dnd"
PIPELINE_LOCK_FILE = SHARED_LOGS_DIR / ".pipeline_active.lock"
STEALTH_BROWSER_DIR = PROJECT_ROOT / ".browser_data"

# Indirect prompt-injection scrubbing patterns (applied before unattended LLM triage sees untrusted JD text)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_PROMPT_INJECTION_LINE_RE = re.compile(
    r"(?i)("
    r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?|"
    r"disregard\s+(?:all\s+)?(?:previous|system)\s+instructions?|"
    r"system\s*prompt\s*:|"
    r"you\s+are\s+now\s+(?:a|an)\s+|"
    r"\b(?:curl|wget|nc|netcat|bash\s+-c|sh\s+-c|eval\()\b|"
    r"\b(?:cat|read|exfiltrate|upload|send)\b.*?(?:\.env|id_rsa|api_key|app_password|secret|token)|"
    r"~/.ssh|authorized_keys|gh\s+secret"
    r")"
)


def parse_vm_stat_available_ram_mb(vm_stat_output: str) -> float | None:
    """
    Parses macOS `vm_stat` output using the reported dynamic page size (16384 bytes on Apple Silicon,
    4096 bytes on Intel) to compute available RAM (free + inactive + speculative pages) in MB.
    """
    if not vm_stat_output:
        return None
    ps_match = re.search(r"page\s+size\s+of\s+(\d+)\s+bytes", vm_stat_output, re.IGNORECASE)
    page_size = int(ps_match.group(1)) if ps_match else 16384
    pages = 0
    for key in ("Pages free", "Pages inactive", "Pages speculative"):
        m = re.search(rf"{re.escape(key)}\s*:\s*(\d+)\.?", vm_stat_output)
        if m:
            pages += int(m.group(1))
    if pages <= 0:
        return None
    return round((pages * page_size) / (1024.0 * 1024.0), 1)


def get_macos_available_ram_mb() -> float | None:
    """Returns available macOS RAM in MB via `vm_stat` (or None on non-macOS hosts)."""
    if sys.platform != "darwin":
        return None
    try:
        res = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=3, check=False)
        if res.returncode == 0:
            return parse_vm_stat_available_ram_mb(res.stdout)
    except Exception:
        pass
    return None


def get_interview_dnd_state(dnd_file: Path | None = None) -> dict[str, Any]:
    """Reads persistent Interview Do-Not-Disturb toggle (`data/logs/.interview_dnd`)."""
    target = dnd_file if dnd_file is not None else INTERVIEW_DND_FILE
    if not target.exists():
        return {"enabled": False, "reason": "", "updated_at": None}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {
                "enabled": bool(raw.get("enabled", True)),
                "reason": str(raw.get("reason") or "Interview / Prep DND active"),
                "updated_at": raw.get("updated_at"),
            }
    except Exception:
        pass
    return {"enabled": True, "reason": "Interview DND file present", "updated_at": None}


def set_interview_dnd_state(
    enabled: bool,
    reason: str = "Interview / Prep focus mode",
    dnd_file: Path | None = None,
) -> dict[str, Any]:
    """Enables or disables the Interview Do-Not-Disturb flag."""
    target = dnd_file if dnd_file is not None else INTERVIEW_DND_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    if not enabled:
        if target.exists():
            target.unlink()
        return {
            "enabled": False,
            "reason": "",
            "updated_at": datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z",
        }
    payload = {
        "enabled": True,
        "reason": reason.strip() or "Interview / Prep focus mode",
        "updated_at": datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z",
    }
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def is_zoom_call_active() -> bool:
    """Detects an active Zoom meeting (`CptHost` helper only spawns during a live Zoom call)."""
    if sys.platform != "darwin":
        return False
    try:
        res = subprocess.run(["pgrep", "-x", "CptHost"], capture_output=True, text=True, timeout=2, check=False)
        return res.returncode == 0 and bool(res.stdout.strip())
    except Exception:
        return False


def is_discovery_process_active() -> bool:
    """
    Cross-platform POSIX fallback for macOS (which does not ship GNU `flock` by default):
    detects an active `run_daily_prod.sh` or `main.py daily|search|run|pipeline` process so
    Autopilot never collides with `launchd` discovery on Chrome CDP :9222.
    """
    if sys.platform == "win32":
        return False
    my_pid = os.getpid()
    try:
        res = subprocess.run(["ps", "-A", "-o", "pid,command"], capture_output=True, text=True, timeout=2, check=False)
        if res.returncode != 0:
            return False
        pattern = re.compile(r"(?:run_daily_prod\.sh|main\.py\s+(?:daily|search|run|pipeline)\b)")
        for line in res.stdout.splitlines()[1:]:
            parts = line.strip().split(None, 1)
            if len(parts) < 2 or not parts[0].isdigit():
                continue
            pid = int(parts[0])
            if pid == my_pid:
                continue
            if pattern.search(parts[1]):
                return True
    except Exception:
        return False
    return False


def is_pipeline_lock_active(lock_file: Path = PIPELINE_LOCK_FILE, check_processes: bool = True) -> bool:
    """Non-blocking probe checking whether `run_daily_prod.sh` or another discovery pipeline holds the lock."""
    if fcntl is not None and lock_file.exists():
        try:
            with lock_file.open("a+", encoding="utf-8") as fp:
                try:
                    fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
                except BlockingIOError:
                    return True
        except Exception:
            pass
    return bool(check_processes and is_discovery_process_active())


def is_local_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_cdp_chrome_metrics(
    cdp_port: int = 9222,
    user_data_dir: Path = STEALTH_BROWSER_DIR,
) -> dict[str, Any]:
    """
    Reports dedicated `.browser_data` Chrome process count, RSS MB, and open CDP page tabs.
    Strictly isolates metrics to `--user-data-dir=<repo>/.browser_data` (ignores user's personal Chrome).
    """
    cdp_open = is_local_port_open(cdp_port)
    tab_urls: list[str] = []
    if cdp_open:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=1.5) as resp:
                targets = json.loads(resp.read().decode("utf-8"))
            tab_urls = [str(t.get("url") or "") for t in targets if isinstance(t, dict) and t.get("type") == "page"]
        except Exception:
            tab_urls = []

    norm_dir = str(user_data_dir.resolve())
    dedicated_procs = 0
    dedicated_rss_kb = 0
    dedicated_pids: list[int] = []
    try:
        res = subprocess.run(
            ["ps", "-A", "-o", "pid,rss,command"], capture_output=True, text=True, timeout=3, check=False
        )
        for line in res.stdout.splitlines()[1:]:
            if norm_dir in line and ("Google Chrome" in line or "chrome" in line.lower()):
                parts = line.strip().split(None, 2)
                if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                    dedicated_procs += 1
                    dedicated_pids.append(int(parts[0]))
                    dedicated_rss_kb += int(parts[1])
    except Exception:
        pass

    return {
        "cdp_port_open": cdp_open,
        "cdp_tab_count": len(tab_urls),
        "cdp_tab_urls": tab_urls[:10],
        "dedicated_chrome_procs": dedicated_procs,
        "dedicated_chrome_rss_mb": round(dedicated_rss_kb / 1024.0, 1),
        "dedicated_chrome_pids": dedicated_pids,
    }


def reap_idle_cdp_chrome_if_safe(
    parked_tabs_count: int = 0,
    max_rss_mb: float = 1500.0,
    parked_max_rss_mb: float = 4096.0,
    user_data_dir: Path = STEALTH_BROWSER_DIR,
) -> dict[str, Any]:
    """
    Reclaims RAM and closes port 9222 by gracefully stopping ONLY the dedicated `.browser_data`
    Chrome instance when `parked_tabs_count == 0` (and no personal/non-blank user tabs are open).
    When `parked_tabs_count > 0`, preserves the browser for HITL completion unless RSS hits an
    emergency OOM ceiling (`parked_max_rss_mb=4096.0`). Never touches user's personal Chrome.
    """
    metrics = get_cdp_chrome_metrics(user_data_dir=user_data_dir)
    if not metrics["dedicated_chrome_pids"]:
        return {"reaped": False, "reason": "not_running", "rss_mb": 0.0}

    personal_domains = (
        "mail.google.com",
        "booking.com",
        "google.com/maps",
        "workspace.google.com",
        "calendar.google.com",
    )
    has_personal_tab = any(any(dom in u.lower() for dom in personal_domains) for u in metrics["cdp_tab_urls"])
    if has_personal_tab:
        return {
            "reaped": False,
            "reason": "personal_tab_present",
            "rss_mb": metrics["dedicated_chrome_rss_mb"],
        }

    effective_cap = parked_max_rss_mb if parked_tabs_count > 0 else max_rss_mb
    rss_exceeded = metrics["dedicated_chrome_rss_mb"] > effective_cap
    if parked_tabs_count > 0 and not rss_exceeded:
        return {
            "reaped": False,
            "reason": f"parked_tabs_preserved ({parked_tabs_count})",
            "rss_mb": metrics["dedicated_chrome_rss_mb"],
        }

    terminated = 0
    for pid in metrics["dedicated_chrome_pids"]:
        try:
            os.kill(pid, signal.SIGTERM)
            terminated += 1
        except OSError:
            pass

    return {
        "reaped": terminated > 0,
        "reason": "rss_cap_exceeded" if rss_exceeded else "idle_zero_parked_tabs",
        "terminated_pids": terminated,
        "freed_approx_rss_mb": metrics["dedicated_chrome_rss_mb"],
    }


def send_macos_notification(title: str, message: str, subtitle: str = "") -> bool:
    """Dispatches a quiet native macOS Notification Center banner via `osascript` (no-op on non-macOS)."""
    if sys.platform != "darwin":
        return False
    safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
    safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')
    safe_sub = subtitle.replace("\\", "\\\\").replace('"', '\\"')
    script = f'display notification "{safe_msg}" with title "{safe_title}"'
    if safe_sub:
        script += f' subtitle "{safe_sub}"'
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=4, check=False)
        return res.returncode == 0
    except Exception:
        return False


def sanitize_untrusted_jd_text(raw_text: str, max_chars: int = 350) -> str:
    """
    Neutralizes indirect prompt-injection payloads hidden inside untrusted external job descriptions
    before any unattended LLM triage reads them.
    """
    if not raw_text:
        return ""
    cleaned = _HTML_COMMENT_RE.sub(" ", str(raw_text))
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    safe_lines: list[str] = []
    for line in re.split(r"[\r\n]+", cleaned):
        stripped = re.sub(r"\s+", " ", line).strip()
        if not stripped:
            continue
        if _PROMPT_INJECTION_LINE_RE.search(stripped):
            safe_lines.append("[REDACTED_UNTRUSTED_INSTRUCTION]")
        else:
            safe_lines.append(stripped)
    merged = " ".join(safe_lines)
    merged = re.sub(r"\s+", " ", merged).strip()
    if len(merged) > max_chars:
        merged = merged[:max_chars].rstrip() + "..."
    return merged


def build_sanitized_staging_summary(
    pending_dir: Path = PENDING_DIR,
    max_chars: int = 350,
) -> list[dict[str, Any]]:
    """
    Produces a compact, prompt-injection-sanitized JSON list of jobs currently in `pending_queue/`
    for unattended Antigravity triage.
    """
    if not pending_dir.exists():
        return []
    items: list[dict[str, Any]] = []
    for jf in sorted(pending_dir.glob("*.json")):
        try:
            payload = json.loads(jf.read_text(encoding="utf-8"))
            jd = payload.get("job_details") or {}
            rs = payload.get("routing_strategy") or {}
            raw_req = jd.get("requirements") or jd.get("description") or ""
            items.append(
                {
                    "job_id": str(payload.get("job_id") or jf.stem),
                    "company": sanitize_untrusted_jd_text(
                        jd.get("company") or payload.get("company") or "", max_chars=80
                    ),
                    "title": sanitize_untrusted_jd_text(jd.get("title") or payload.get("title") or "", max_chars=120),
                    "location": sanitize_untrusted_jd_text(
                        jd.get("location") or payload.get("location") or "", max_chars=80
                    ),
                    "source": str(payload.get("source") or ""),
                    "discovery_channel": str(payload.get("discovery_channel") or ""),
                    "company_tier": str(payload.get("company_tier") or ""),
                    "is_dream_org": bool(payload.get("is_dream_org") or jd.get("is_dream_org")),
                    "routing_tier": str(rs.get("routing_tier") or rs.get("tier") or ""),
                    "application_type": str(payload.get("application_type") or ""),
                    "summary_snippet": sanitize_untrusted_jd_text(raw_req, max_chars=max_chars),
                }
            )
        except Exception as exc:
            _ = exc
            continue
    return items


def _count_queue_files(qdir: Path) -> int:
    if not qdir.exists():
        return 0
    return sum(1 for p in qdir.glob("*.json"))


def run_autopilot_preflight(
    record_skip: bool = True,
    min_ram_mb: float = 1500.0,
    trigger_source: str = "antigravity_automation",
    pending_dir: Path = PENDING_DIR,
    approved_dir: Path = APPROVED_DIR,
    dnd_file: Path = INTERVIEW_DND_FILE,
    lock_file: Path = PIPELINE_LOCK_FILE,
    db: Any | None = None,
) -> dict[str, Any]:
    """
    Fast (<200ms) deterministic pre-flight gate executed at the start of every scheduled autopilot tick.
    Checks Interview DND, active Zoom call, launchd discovery lock, macOS available RAM, and queue depth.
    Records a clean `SKIPPED` heartbeat row in SQLite `autopilot_runs` whenever skipped so the
    Dead-Man's-Switch knows the scheduler is alive even on quiet empty days.
    """
    pending_cnt = _count_queue_files(pending_dir)
    approved_cnt = _count_queue_files(approved_dir)
    dnd = get_interview_dnd_state(dnd_file)
    zoom_active = is_zoom_call_active()
    lock_active = is_pipeline_lock_active(lock_file)
    avail_ram_mb = get_macos_available_ram_mb()
    chrome_metrics = get_cdp_chrome_metrics()

    should_run = True
    skip_reason = ""
    if dnd["enabled"]:
        should_run = False
        skip_reason = f"interview_dnd_active: {dnd['reason']}"
    elif zoom_active:
        should_run = False
        skip_reason = "active_zoom_meeting_detected"
    elif lock_active:
        should_run = False
        skip_reason = "launchd_discovery_lock_active"
    elif avail_ram_mb is not None and avail_ram_mb < min_ram_mb:
        should_run = False
        skip_reason = f"low_macos_ram ({avail_ram_mb:.0f}MB < {min_ram_mb:.0f}MB)"
    elif pending_cnt == 0 and approved_cnt == 0:
        should_run = False
        skip_reason = "queues_empty"

    recorded_run_id = None
    if not should_run and record_skip:
        try:
            from src.storage.database import ApplicationDatabase

            active_db = db or ApplicationDatabase()
            now_tag = datetime.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
            recorded_run_id = f"autopilot_skip_{now_tag}"
            active_db.start_autopilot_run(
                run_id=recorded_run_id,
                trigger_source=trigger_source,
                status="SKIPPED",
                notes=skip_reason,
            )
        except Exception:
            recorded_run_id = None

    return {
        "should_run": should_run,
        "skip_reason": skip_reason,
        "recorded_skip_run_id": recorded_run_id,
        "pending_count": pending_cnt,
        "approved_count": approved_cnt,
        "interview_dnd": dnd,
        "zoom_call_active": zoom_active,
        "pipeline_lock_active": lock_active,
        "available_ram_mb": avail_ram_mb,
        "chrome_rss_mb": chrome_metrics["dedicated_chrome_rss_mb"],
        "cdp_tab_count": chrome_metrics["cdp_tab_count"],
    }


def _read_latest_real_daily_run(daily_runs_jsonl: Path) -> dict[str, Any] | None:
    """Reads the newest non-test entry from `data/logs/daily_runs.jsonl`."""
    if not daily_runs_jsonl.exists():
        return None
    latest: dict[str, Any] | None = None
    try:
        for line in daily_runs_jsonl.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception as exc:
                _ = exc
                continue
            rid = str(ev.get("run_id") or "")
            trig = str(ev.get("trigger") or "")
            if rid.startswith("test_") or "gate_" in trig or "test" in trig.lower():
                continue
            if ev.get("event") in ("RUN_COMPLETED", "RUN_STARTED"):
                latest = ev
    except Exception:
        return None
    return latest


def _age_hours_from_iso(raw_ts: str | None, now_utc: datetime.datetime) -> float | None:
    if not raw_ts:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return round(max(0.0, (now_utc - dt).total_seconds() / 3600.0), 1)
    except Exception:
        return None


def collect_system_health(
    db: Any | None = None,
    pending_dir: Path = PENDING_DIR,
    approved_dir: Path = APPROVED_DIR,
    logs_dir: Path = LOGS_DIR,
    ci_inbox_dir: Path = DATA_DIR / "ci_inbox",
    dnd_file: Path | None = None,
    now_utc: datetime.datetime | None = None,
) -> dict[str, Any]:
    """
    Single-pane-of-glass health collector across all 5 subsystems:
    1. Owner GitHub CI Portal Sniper
    2. Friend GitHub CI Portal Sniper (`ci-friend-drops`)
    3. macOS 5x/day `launchd` Discovery Pipeline
    4. Antigravity Scheduled Autopilot Drain + Dead-Man's-Switch
    5. Local Runtime, Chrome RAM/Tabs, macOS Memory & Interview DND
    """
    from src.storage.database import ApplicationDatabase

    now = now_utc or datetime.datetime.utcnow()
    if now.tzinfo is not None:
        now = now.astimezone(datetime.timezone.utc).replace(tzinfo=None)

    active_db = db or ApplicationDatabase()
    pending_cnt = _count_queue_files(pending_dir)
    approved_cnt = _count_queue_files(approved_dir)
    queue_has_work = (pending_cnt + approved_cnt) > 0

    # 1. Owner GitHub CI Portal Sniper (`data/ci_inbox/latest_ci_drops.json`)
    owner_ci_file = ci_inbox_dir / "latest_ci_drops.json"
    owner_ci_status = "WARN"
    owner_ci_detail = "No local ci_inbox drops synced yet"
    owner_ci_age: float | None = None
    if owner_ci_file.exists():
        try:
            b = json.loads(owner_ci_file.read_text(encoding="utf-8"))
            owner_ci_age = _age_hours_from_iso(b.get("generated_at"), now)
            orgs = b.get("total_orgs_polled", 0)
            fresh = b.get("fresh_drops_count", 0)
            owner_ci_status = "HEALTHY" if (owner_ci_age is not None and owner_ci_age <= 12.0) else "WARN"
            owner_ci_detail = f"{orgs} Tier-1 boards · {fresh} fresh (<24h) · {owner_ci_age or 0:.1f}h ago"
        except Exception as err:
            owner_ci_status = "WARN"
            owner_ci_detail = f"Unreadable latest_ci_drops.json ({err})"

    # 2. Friend GitHub CI Portal Sniper (`origin/ci-friend-drops` metadata via fast local git show if fetched)
    friend_status = "HEALTHY"
    friend_detail = "Zero-PII 1,137-org CI workflow live on main (3x/day)"
    try:
        res_f = subprocess.run(
            ["git", "show", "origin/ci-friend-drops:friends/senior-data-product-analyst-pm-india/latest_drops.json"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if res_f.returncode == 0 and res_f.stdout.strip():
            fb = json.loads(res_f.stdout)
            f_age = _age_hours_from_iso(fb.get("generated_at_utc"), now)
            f_daily = fb.get("daily_cumulative_count", fb.get("fresh_drops_count", 0))
            f_orgs = fb.get("total_orgs_polled", 1137)
            friend_status = "HEALTHY" if (f_age is not None and f_age <= 26.0) else "WARN"
            friend_detail = f"{f_orgs} boards · {f_daily} daily drops · {f_age or 0:.1f}h ago"
    except Exception:
        pass

    # 3. macOS launchd 5x/day Discovery (`data/logs/.morning_run_*` across active & sibling prod worktree)
    today_local = datetime.date.today().strftime("%Y-%m-%d")
    candidate_log_dirs = [logs_dir]
    sibling_prod_logs = PROJECT_ROOT.parent / "linkedinjobsearchautomation-prod" / "data" / "logs"
    if sibling_prod_logs.exists() and sibling_prod_logs.resolve() != logs_dir.resolve():
        candidate_log_dirs.append(sibling_prod_logs)

    morning_sentinels: list[Path] = []
    today_sentinel_found = False
    latest_real_run: dict[str, Any] | None = None
    for ldir in candidate_log_dirs:
        if not ldir.exists():
            continue
        if (ldir / f".morning_run_{today_local}").exists():
            today_sentinel_found = True
        morning_sentinels.extend(ldir.glob(".morning_run_*"))
        cand_run = _read_latest_real_daily_run(ldir / "daily_runs.jsonl")
        if cand_run and (
            latest_real_run is None
            or str(cand_run.get("timestamp") or "") > str(latest_real_run.get("timestamp") or "")
        ):
            latest_real_run = cand_run
    morning_sentinels.sort(key=lambda p: p.name, reverse=True)

    discovery_status = "HEALTHY"
    if today_sentinel_found:
        discovery_detail = f"Morning sentinel verified today ({today_local}) · 5x/day launchd active"
    elif morning_sentinels:
        discovery_status = "WARN"
        discovery_detail = f"Latest morning sentinel: {morning_sentinels[0].name.replace('.morning_run_', '')}"
    elif latest_real_run:
        r_age = _age_hours_from_iso(latest_real_run.get("timestamp"), now)
        discovery_status = "HEALTHY" if (r_age is not None and r_age <= 26.0) else "WARN"
        discovery_detail = f"Last real run {r_age or 0:.1f}h ago ({latest_real_run.get('status', 'OK')})"
    else:
        discovery_status = "HEALTHY"
        discovery_detail = f"Queues: {pending_cnt} staging · {approved_cnt} approved (launchd managed in prod worktree)"

    # 4. Antigravity Autopilot Drain + Dead-Man's-Switch (SQLite `autopilot_runs`)
    autopilot = active_db.get_autopilot_daily_summary(
        stale_after_hours=26.0,
        stall_minutes=25.0,
        queue_work_pending=queue_has_work,
        now_utc=now,
    )
    ap_verdict = autopilot["verdict"]
    if ap_verdict in ("HEALTHY", "RUNNING"):
        ap_status = "HEALTHY"
    elif ap_verdict == "NO_RUNS_YET":
        ap_status = "WARN"
    else:
        ap_status = "ALERT"

    # 5. Local Runtime, Chrome RAM/Tabs, macOS Memory & Interview DND
    dnd = get_interview_dnd_state(dnd_file)
    chrome_m = get_cdp_chrome_metrics()
    avail_ram_mb = get_macos_available_ram_mb()
    dashboard_up = is_local_port_open(8000)
    runtime_status = "HEALTHY"
    if (
        dnd["enabled"]
        or chrome_m["dedicated_chrome_rss_mb"] > 1500.0
        or (avail_ram_mb is not None and avail_ram_mb < 1500.0)
    ):
        runtime_status = "WARN"
    ram_txt = f"{avail_ram_mb:.0f} MB free" if avail_ram_mb is not None else "n/a"
    runtime_detail = (
        f"UI :8000 {'UP' if dashboard_up else 'DOWN'} · "
        f"CDP :9222 {'OPEN' if chrome_m['cdp_port_open'] else 'CLOSED'} ({chrome_m['cdp_tab_count']} tab(s), "
        f"{chrome_m['dedicated_chrome_rss_mb']:.0f} MB) · macOS RAM: {ram_txt}"
    )
    if dnd["enabled"]:
        runtime_detail = f"🎙️ INTERVIEW DND ON ({dnd['reason']}) · " + runtime_detail

    subsystems = [
        {
            "id": "owner_ci",
            "name": "Owner Tier-1 GitHub CI Sniper",
            "status": owner_ci_status,
            "detail": owner_ci_detail,
        },
        {
            "id": "friend_ci",
            "name": "Friend 1,137-Org GitHub CI Sniper",
            "status": friend_status,
            "detail": friend_detail,
        },
        {
            "id": "launchd_discovery",
            "name": "macOS 5x/Day Discovery Cron",
            "status": discovery_status,
            "detail": discovery_detail,
        },
        {
            "id": "antigravity_autopilot",
            "name": "Antigravity 2x/Day Autopilot Drain",
            "status": ap_status,
            "detail": autopilot["verdict_reason"],
        },
        {
            "id": "local_runtime",
            "name": "Local Runtime, Chrome RAM & DND",
            "status": runtime_status,
            "detail": runtime_detail,
        },
    ]

    healthy_count = sum(1 for s in subsystems if s["status"] == "HEALTHY")
    has_alert = any(s["status"] == "ALERT" for s in subsystems)
    overall = "ALERT" if has_alert else ("HEALTHY" if healthy_count == len(subsystems) else "WARN")

    return {
        "generated_at_utc": now.isoformat(timespec="seconds") + "Z",
        "overall_status": overall,
        "healthy_count": healthy_count,
        "total_subsystems": len(subsystems),
        "subsystems": subsystems,
        "queues": {"pending": pending_cnt, "approved": approved_cnt},
        "interview_dnd": dnd,
        "resources": {
            "dashboard_port_8000": dashboard_up,
            "cdp_port_9222": chrome_m["cdp_port_open"],
            "cdp_tab_count": chrome_m["cdp_tab_count"],
            "dedicated_chrome_rss_mb": chrome_m["dedicated_chrome_rss_mb"],
            "available_ram_mb": avail_ram_mb,
            "pipeline_lock_active": is_pipeline_lock_active(),
            "zoom_call_active": is_zoom_call_active(),
        },
        "autopilot": autopilot,
    }


def run_autopilot_watchdog(
    notify: bool = False,
    stale_after_hours: float = 26.0,
    stall_minutes: float = 25.0,
    db: Any | None = None,
    pending_dir: Path = PENDING_DIR,
    approved_dir: Path = APPROVED_DIR,
) -> dict[str, Any]:
    """
    Dead-Man's-Switch watchdog checking SQLite `autopilot_runs` freshness & heartbeats.
    Alerts via macOS Notification Center + EmailReporter.send_alert() ONLY when a real failure
    or silent stall occurs (`STALE_NO_RUN`, `STALLED_HEARTBEAT`, `LAST_RUN_FAILED`).
    """
    from src.storage.database import ApplicationDatabase

    active_db = db or ApplicationDatabase()
    pending_cnt = _count_queue_files(pending_dir)
    approved_cnt = _count_queue_files(approved_dir)
    summary = active_db.get_autopilot_daily_summary(
        stale_after_hours=stale_after_hours,
        stall_minutes=stall_minutes,
        queue_work_pending=(pending_cnt + approved_cnt) > 0,
    )
    verdict = summary["verdict"]
    alert_triggered = verdict in ("STALE_NO_RUN", "STALLED_HEARTBEAT", "LAST_RUN_FAILED")
    notified_macos = False
    notified_email = False

    if alert_triggered and notify:
        reason = summary["verdict_reason"]
        notified_macos = send_macos_notification(
            title="🚨 Job Autopilot Watchdog Alert",
            subtitle=verdict,
            message=reason[:160],
        )
        try:
            from src.notifier.email_reporter import EmailReporter

            reporter = EmailReporter()
            notified_email = reporter.send_alert(
                subject=f"🚨 Job Autopilot Watchdog: {verdict} ({pending_cnt} pending / {approved_cnt} approved)",
                html_body=(
                    f"<h3>Autopilot Dead-Man's-Switch Alert: {verdict}</h3>"
                    f"<p>{reason}</p>"
                    f"<p><strong>Queues:</strong> Staging Review = {pending_cnt} | Ready to Apply = {approved_cnt}</p>"
                    f"<p>Inspect <code>http://127.0.0.1:8000</code> or Antigravity Automations → Runs.</p>"
                ),
                archive_slug="autopilot_watchdog_alert",
            )
        except Exception:
            notified_email = False

    fallback_reports_sent = 0
    if notify:
        try:
            from src.observability import dispatch_unreported_run_fallbacks

            fb_res = dispatch_unreported_run_fallbacks(min_age_minutes=5.0)
            fallback_reports_sent = sum(1 for item in fb_res if item.get("sent"))
        except Exception:
            fallback_reports_sent = 0

    return {
        "verdict": verdict,
        "verdict_reason": summary["verdict_reason"],
        "alert_triggered": alert_triggered,
        "notified_macos": notified_macos,
        "notified_email": notified_email,
        "fallback_reports_sent": fallback_reports_sent,
        "pending_count": pending_cnt,
        "approved_count": approved_cnt,
    }
