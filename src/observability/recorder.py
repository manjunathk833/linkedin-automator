"""
Isolated Per-Page Step Evidence Recorder, Deterministic Bad-Fill Auditor,
and Atomic Run Manifest Store (`src/observability/recorder.py`).

Design Guarantees:
- ContextVar-scoped (`observe_job_context`): safe across concurrent asyncio.gather waves.
- Kill switch: `OBSERVABILITY_ENABLED=0` makes every hook an instant no-op.
- Non-blocking & fail-closed: every checkpoint runs inside try/except with a 4s timeout.
- Zero SQLite schema migrations: stores atomic JSON manifests + JPEG step captures under
  the cross-worktree shared logs directory (`data/logs/autopilot_runs/<run_id>/`).
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import shutil
import tempfile
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_MASTER_DATA_PATH = _PROJECT_ROOT / "data" / "profile" / "candidate_master_data.json"
_WHITELIST_PATH = _PROJECT_ROOT / "data" / "profile" / "allowed_tools_whitelist.json"

_ACTIVE_JOB_CTX: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "autopilot_observability_job_ctx", default=None
)

SKIPPED_AUTH_STEP_SLUGS = frozenset(
    {
        "auth_sign_in",
        "auth_create",
        "email_verification",
        "otp_pin",
        "login",
        "sign_in",
        "create_account",
        "forgot_password",
    }
)

SENSITIVE_FIELD_RE = re.compile(
    r"\b(password|passcode|passwd|pwd|otp|pin|secret|token|ssn|security\s*code|verification\s*code|cvv|credit\s*card)\b",
    re.IGNORECASE,
)

TERRITORY_HALLUCINATIONS = (
    "british indian ocean territory",
    "+246",
)

_DOM_EXTRACT_JS = """() => {
    const results = [];
    const seen = new Set();
    const isVisible = (el) => {
        if (!el) return false;
        const style = window.getComputedStyle(el);
        if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
    };
    const getLabel = (el) => {
        const aria = (el.getAttribute('aria-label') || '').trim();
        if (aria) return aria;
        const ariaLbl = el.getAttribute('aria-labelledby');
        if (ariaLbl) {
            const parts = ariaLbl.split(/\\s+/).map(id => {
                const n = document.getElementById(id);
                return n ? (n.innerText || n.textContent || '').trim() : '';
            }).filter(Boolean);
            if (parts.length) return parts.join(' ');
        }
        if (el.id) {
            const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
            if (lbl) return (lbl.innerText || lbl.textContent || '').trim();
        }
        const closestLbl = el.closest('label');
        if (closestLbl) return (closestLbl.innerText || closestLbl.textContent || '').trim();
        const container = el.closest('[data-automation-id*="formField"], .field, .application-question, .form-group, fieldset');
        if (container) {
            const hdr = container.querySelector('label, legend, [data-automation-id="formLabel"]');
            if (hdr) return (hdr.innerText || hdr.textContent || '').trim();
        }
        return (el.getAttribute('placeholder') || el.getAttribute('name') || el.id || '').trim();
    };

    const controls = document.querySelectorAll('input, textarea, select, [role="combobox"], [role="listbox"]');
    for (const el of controls) {
        if (results.length >= 60) break;
        if (!isVisible(el)) continue;
        const tag = el.tagName.toLowerCase();
        const type = (el.getAttribute('type') || (tag === 'select' ? 'select' : (el.getAttribute('role') || tag))).toLowerCase();
        if (type === 'hidden' || type === 'submit' || type === 'button' || type === 'image') continue;
        if ((type === 'radio' || type === 'checkbox') && !el.checked) continue;

        let val = '';
        if (tag === 'select') {
            const opt = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
            val = opt ? (opt.text || opt.value || '').trim() : (el.value || '').trim();
        } else if (type === 'checkbox' || type === 'radio') {
            val = (el.value || 'checked').trim();
        } else if (tag === 'input' || tag === 'textarea') {
            val = (el.value || '').trim();
        } else {
            val = (el.innerText || el.textContent || el.getAttribute('aria-valuetext') || '').trim();
        }

        const label = getLabel(el).replace(/\\s+/g, ' ').slice(0, 140);
        const name = (el.getAttribute('name') || el.getAttribute('data-automation-id') || el.id || '').slice(0, 80);
        const req = Boolean(el.required || el.getAttribute('aria-required') === 'true' || label.includes('*'));
        const dedupKey = `${label}|${name}|${type}|${val.slice(0, 40)}`;
        if (seen.has(dedupKey)) continue;
        seen.add(dedupKey);
        results.push({ label, name, type, value: val.slice(0, 300), required: req });
    }

    // Capture attached resume file names (Workday, Greenhouse, Lever, generic)
    const fileNodes = document.querySelectorAll('[data-automation-id="file-upload-item-name"], .filename, .resume-filename, [class*="file-name" i]');
    for (const fn of fileNodes) {
        if (!isVisible(fn)) continue;
        const txt = (fn.innerText || fn.textContent || '').trim();
        if (txt && /\\.pdf$/i.test(txt)) {
            results.push({ label: 'Attached Resume File', name: 'resume_file', type: 'file', value: txt.slice(0, 200), required: false });
        }
    }
    return results;
}"""


def is_observability_enabled() -> bool:
    """Global kill switch via `OBSERVABILITY_ENABLED` env var (defaults to enabled)."""
    raw = os.environ.get("OBSERVABILITY_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def get_runs_root(runs_root: Path | None = None) -> Path:
    """
    Resolves cross-worktree shared runs root (`data/logs/autopilot_runs`) by following
    the shared `data/app_database.db` symlink so dev and prod worktrees share one store.
    """
    if runs_root is not None:
        root = Path(runs_root)
    else:
        db_candidate = Path("data/app_database.db")
        if db_candidate.exists() or db_candidate.is_symlink():
            shared_logs = db_candidate.resolve().parent / "logs"
        else:
            shared_logs = _PROJECT_ROOT / "data" / "logs"
        root = shared_logs / "autopilot_runs"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sanitize_slug(raw: str, max_len: int = 48) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw or "item").strip()).strip("_").lower()
    return (cleaned or "item")[:max_len]


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def redact_sensitive_field(label: str, name: str, field_type: str, value: str) -> str:
    """Masks passwords, OTP/PIN codes, tokens, and secrets before persisting snapshots."""
    ftype = (field_type or "").strip().lower()
    if ftype == "password":
        return "[REDACTED]"
    combined = f"{label or ''} {name or ''}"
    if SENSITIVE_FIELD_RE.search(combined):
        return "[REDACTED]" if str(value or "").strip() else ""
    return str(value or "")


def _load_json_safe(path: Path) -> dict[str, Any]:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def audit_step_fields_against_ground_truth(
    fields: list[dict[str, Any]],
    company: str = "",
    step_name: str = "",
    is_pre_submit: bool = False,
    master_data: dict[str, Any] | None = None,
    whitelist_data: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Deterministic bad-fill / hallucination detector running on committed DOM read-back
    snapshots before Next/Submit clicks.
    """
    master = master_data if master_data is not None else _load_json_safe(_MASTER_DATA_PATH)
    whitelist = whitelist_data if whitelist_data is not None else _load_json_safe(_WHITELIST_PATH)

    personal = master.get("personal", {}) if isinstance(master.get("personal"), dict) else {}
    legal = master.get("legal_and_compliance", {}) if isinstance(master.get("legal_and_compliance"), dict) else {}

    expected_email = str(personal.get("email", "")).strip().lower()
    expected_phone_digits = re.sub(r"\D", "", str(personal.get("phone", "")))[-10:]
    expected_notice_days = legal.get("notice_period_days", 60)

    blocked_tools: list[str] = []
    for bucket in ("learning_roadmap", "disallowed_hallucinations"):
        raw_list = whitelist.get(bucket, [])
        if isinstance(raw_list, list):
            for t in raw_list:
                tok = str(t or "").strip().lower()
                # Skip ultra-short English word 'go' to prevent false positives in prose; 'golang' stays active.
                if len(tok) >= 3:
                    blocked_tools.append(tok)

    flags: list[dict[str, Any]] = []
    target_company_tokens = [tok for tok in re.findall(r"[a-z0-9]+", (company or "").lower()) if len(tok) >= 3]

    for field in fields:
        label = str(field.get("label", "")).strip()
        name = str(field.get("name", "")).strip()
        ftype = str(field.get("type", "")).strip().lower()
        val = str(field.get("value", "")).strip()
        required = bool(field.get("required", False))
        lbl_low = f"{label} {name}".lower()
        val_low = val.lower()

        if val == "[REDACTED]":
            continue

        # 1. Blank required field right before final Submit
        if is_pre_submit and required and not val and ftype not in ("checkbox", "radio", "file"):
            flags.append(
                {
                    "severity": "HIGH",
                    "code": "BLANK_REQUIRED_PRE_SUBMIT",
                    "step": step_name,
                    "field": label or name or "required_field",
                    "observed": "(empty)",
                    "expected": "Non-empty required value before Submit",
                }
            )
            continue

        if not val:
            continue

        # 2. Territory / State hallucination guard
        if any(bad in val_low for bad in TERRITORY_HALLUCINATIONS) or (
            any(k in lbl_low for k in ("state", "province", "region", "country", "location"))
            and re.fullmatch(r"indiana(?:\s*\(us\))?", val_low)
        ):
            flags.append(
                {
                    "severity": "CRITICAL",
                    "code": "TERRITORY_HALLUCINATION",
                    "step": step_name,
                    "field": label or name,
                    "observed": val,
                    "expected": "India (+91) / Karnataka",
                }
            )

        # 3. Years-of-experience sanity guard (> 15 years)
        if any(k in lbl_low for k in ("years of experience", "total experience", "yoe", "experience in years")):
            nums = re.findall(r"\d+(?:\.\d+)?", val)
            if nums:
                try:
                    yoe_val = float(nums[0])
                    if yoe_val > 15.0:
                        flags.append(
                            {
                                "severity": "CRITICAL",
                                "code": "YOE_SANITY_LEAK",
                                "step": step_name,
                                "field": label or name,
                                "observed": val,
                                "expected": "<= 15 (clean integer, e.g. 7)",
                            }
                        )
                except ValueError:
                    pass

        # 4. Email mismatch guard
        if expected_email and ("email" in lbl_low or ftype == "email") and "@" in val_low and val_low != expected_email:
            flags.append(
                {
                    "severity": "HIGH",
                    "code": "EMAIL_MISMATCH",
                    "step": step_name,
                    "field": label or name,
                    "observed": val,
                    "expected": expected_email,
                }
            )

        # 5. Phone mismatch guard
        if expected_phone_digits and ("phone" in lbl_low or ftype == "tel"):
            obs_digits = re.sub(r"\D", "", val)
            if len(obs_digits) >= 7 and expected_phone_digits not in obs_digits:
                flags.append(
                    {
                        "severity": "HIGH",
                        "code": "PHONE_MISMATCH",
                        "step": step_name,
                        "field": label or name,
                        "observed": val,
                        "expected": f"Contains {expected_phone_digits}",
                    }
                )

        # 6. Notice period mismatch guard
        if "notice period" in lbl_low and expected_notice_days:
            obs_nums = re.findall(r"\b(\d{1,3})\b", val_low)
            if obs_nums and int(obs_nums[0]) != int(expected_notice_days):
                # Allow "2 months" == 60 days
                is_two_months = "month" in val_low and int(obs_nums[0]) == 2 and int(expected_notice_days) == 60
                if not is_two_months:
                    flags.append(
                        {
                            "severity": "MEDIUM",
                            "code": "NOTICE_PERIOD_MISMATCH",
                            "step": step_name,
                            "field": label or name,
                            "observed": val,
                            "expected": f"{expected_notice_days} Days",
                        }
                    )

        # 7. Disallowed / roadmap tool leak in free-text answers
        if ftype in ("text", "textarea") and len(val_low) >= 4:
            for tool in blocked_tools:
                if re.search(rf"\b{re.escape(tool)}\b", val_low):
                    flags.append(
                        {
                            "severity": "HIGH",
                            "code": "DISALLOWED_TOOL_MENTION",
                            "step": step_name,
                            "field": label or name,
                            "observed": val[:120],
                            "expected": f"Must not claim blocked/roadmap tool '{tool}'",
                        }
                    )
                    break

        # 8. Cross-company resume PDF check
        if (ftype == "file" or "resume" in lbl_low) and val_low.endswith(".pdf"):
            m = re.match(r"manjunath_hk_([a-z0-9_]+?)_(?:\d+_)?resume\.pdf$", Path(val_low).name)
            if m and target_company_tokens:
                slug_part = m.group(1)
                if slug_part not in ("master", "resume", "sdet", "qa") and not any(
                    tok in slug_part for tok in target_company_tokens
                ):
                    flags.append(
                        {
                            "severity": "CRITICAL",
                            "code": "CROSS_COMPANY_RESUME_PDF",
                            "step": step_name,
                            "field": label or "Attached Resume File",
                            "observed": val,
                            "expected": f"Resume tailored for {company}",
                        }
                    )

    return flags


@contextlib.contextmanager
def observe_job_context(
    run_id: str | None,
    job_item: dict[str, Any],
    runs_root: Path | None = None,
) -> Iterator[dict[str, Any] | None]:
    """
    ContextVar-isolated job observability scope. Safe across concurrent `asyncio.gather`
    tasks and a zero-overhead no-op when `run_id` is empty or observability is disabled.
    """
    if not run_id or not is_observability_enabled():
        yield None
        return

    jid = str(job_item.get("job_id") or "unknown")
    record: dict[str, Any] = {
        "run_id": str(run_id),
        "job_id": jid,
        "company": str(job_item.get("company") or ""),
        "title": str(job_item.get("title") or ""),
        "url": str(job_item.get("url") or ""),
        "vendor": str(job_item.get("vendor") or ""),
        "runs_root": get_runs_root(runs_root),
        "step_counter": 0,
        "steps": [],
        "audit_flags": [],
    }
    token = _ACTIVE_JOB_CTX.set(record)
    try:
        yield record
    finally:
        _ACTIVE_JOB_CTX.reset(token)


def get_active_job_record() -> dict[str, Any] | None:
    """Returns the active job observability record for the current async task, if any."""
    return _ACTIVE_JOB_CTX.get()


async def emit_step_checkpoint(
    target: Any,
    step_name: str,
    vendor: str = "",
    is_pre_submit: bool = False,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """
    Non-blocking, fail-closed checkpoint hook called right before Next/Continue/Submit
    or at confirmation/park/error states. Captures a compressed JPEG (q=65) + redacted
    DOM snapshot + deterministic bad-fill audit. Never raises to callers.
    """
    if not is_observability_enabled():
        return None
    ctx = _ACTIVE_JOB_CTX.get()
    if ctx is None:
        return None

    slug = _sanitize_slug(step_name, max_len=40)
    if slug in SKIPPED_AUTH_STEP_SLUGS:
        return None

    try:
        page = getattr(target, "page", target)
        if page is None or (hasattr(page, "is_closed") and page.is_closed()):
            return None

        ctx["step_counter"] = int(ctx.get("step_counter", 0)) + 1
        step_idx = ctx["step_counter"]
        if vendor and not ctx.get("vendor"):
            ctx["vendor"] = vendor

        job_dir = Path(ctx["runs_root"]) / _sanitize_slug(ctx["run_id"], 64) / _sanitize_slug(ctx["job_id"], 64)
        job_dir.mkdir(parents=True, exist_ok=True)

        stem = f"step_{step_idx:02d}_{slug}"
        jpg_path = job_dir / f"{stem}.jpg"
        json_path = job_dir / f"{stem}.json"

        # 1. Capture compressed JPEG (viewport-only for ultra-tall LinkedIn/error pages; full-page q=58 for ATS forms)
        pre_url = ""
        with contextlib.suppress(Exception):
            pre_url = str(getattr(page, "url", "") or "").lower()
        use_full_page = not (
            "linkedin.com/jobs/" in pre_url or pre_url.startswith("chrome-error://") or slug == "final_navigation_error"
        )
        screenshot_ok = False
        file_bytes = 0
        try:
            await page.screenshot(path=str(jpg_path), type="jpeg", quality=58, full_page=use_full_page, timeout=4000)
            if jpg_path.exists():
                screenshot_ok = True
                file_bytes = jpg_path.stat().st_size
        except Exception:
            # Fallback to viewport JPEG if full-page capture hits height/timeout limit
            with contextlib.suppress(Exception):
                await page.screenshot(path=str(jpg_path), type="jpeg", quality=58, full_page=False, timeout=3000)
                if jpg_path.exists():
                    screenshot_ok = True
                    file_bytes = jpg_path.stat().st_size

        # 2. Extract visible form controls + redact sensitive inputs
        raw_fields: list[dict[str, Any]] = []
        with contextlib.suppress(Exception):
            extracted = await page.evaluate(_DOM_EXTRACT_JS)
            if isinstance(extracted, list):
                raw_fields = extracted

        redacted_fields: list[dict[str, Any]] = []
        for f in raw_fields:
            lbl = str(f.get("label", ""))
            nm = str(f.get("name", ""))
            ft = str(f.get("type", ""))
            val = redact_sensitive_field(lbl, nm, ft, str(f.get("value", "")))
            redacted_fields.append(
                {
                    "label": lbl,
                    "name": nm,
                    "type": ft,
                    "value": val,
                    "required": bool(f.get("required", False)),
                }
            )

        # 3. Run deterministic ground-truth bad-fill audit
        flags = audit_step_fields_against_ground_truth(
            redacted_fields,
            company=str(ctx.get("company", "")),
            step_name=step_name,
            is_pre_submit=is_pre_submit,
        )

        cur_url = ""
        with contextlib.suppress(Exception):
            cur_url = str(getattr(page, "url", "") or "")

        step_payload = {
            "step_index": step_idx,
            "step_name": step_name,
            "slug": slug,
            "vendor": vendor or ctx.get("vendor", ""),
            "url": cur_url,
            "is_pre_submit": is_pre_submit,
            "captured_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "screenshot_path": str(jpg_path) if screenshot_ok else "",
            "screenshot_bytes": file_bytes,
            "fields_count": len(redacted_fields),
            "fields": redacted_fields,
            "flags": flags,
            "extra": extra or {},
        }
        _atomic_write_json(json_path, step_payload)

        step_summary = {
            "step_index": step_idx,
            "step_name": step_name,
            "vendor": vendor or ctx.get("vendor", ""),
            "url": cur_url,
            "is_pre_submit": is_pre_submit,
            "captured_at_utc": step_payload["captured_at_utc"],
            "screenshot_path": step_payload["screenshot_path"],
            "screenshot_bytes": file_bytes,
            "snapshot_json_path": str(json_path),
            "fields_count": len(redacted_fields),
            "flags": flags,
        }
        ctx["steps"].append(step_summary)
        ctx["audit_flags"].extend(flags)
        return step_summary
    except Exception:
        return None


def prune_old_run_artifacts(keep_days: int = 14, runs_root: Path | None = None) -> int:
    """Prunes run artifact folders older than `keep_days` strictly inside `autopilot_runs/`."""
    root = get_runs_root(runs_root)
    cutoff = time.time() - max(1, int(keep_days)) * 86400
    removed = 0
    for child in root.iterdir():
        if not child.is_dir():
            continue
        with contextlib.suppress(OSError):
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
    return removed


def finalize_run_manifest(
    run_id: str,
    trigger_source: str = "antigravity_automation",
    status: str = "COMPLETED",
    elapsed_sec: float = 0.0,
    applied_items: list[dict[str, Any]] | None = None,
    parked_items: list[dict[str, Any]] | None = None,
    error_items: list[dict[str, Any]] | None = None,
    referral_held_items: list[dict[str, Any]] | None = None,
    pruned_count: int = 0,
    job_artifacts: dict[str, dict[str, Any]] | None = None,
    notes: str = "",
    runs_root: Path | None = None,
) -> Path | None:
    """Persists the complete per-run observability manifest atomically to `manifest.json`."""
    if not run_id or not is_observability_enabled():
        return None

    root = get_runs_root(runs_root)
    run_dir = root / _sanitize_slug(run_id, 64)
    run_dir.mkdir(parents=True, exist_ok=True)
    artifacts = job_artifacts or {}

    def _enrich(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for it in items or []:
            jid = str(it.get("job_id") or "")
            art = artifacts.get(jid, {})
            steps = it.get("steps") if isinstance(it.get("steps"), list) else art.get("steps", [])
            flags = it.get("audit_flags") if isinstance(it.get("audit_flags"), list) else art.get("audit_flags", [])
            merged = dict(it)
            merged["steps"] = steps
            merged["audit_flags"] = flags
            if not merged.get("vendor") and art.get("vendor"):
                merged["vendor"] = art["vendor"]
            out.append(merged)
        return out

    enriched_applied = _enrich(applied_items)
    enriched_parked = _enrich(parked_items)
    enriched_errors = _enrich(error_items)

    all_flags: list[dict[str, Any]] = []
    total_screenshots = 0
    for bucket_name, bucket_items in (
        ("completed", enriched_applied),
        ("parked", enriched_parked),
        ("error", enriched_errors),
    ):
        for item in bucket_items:
            for st in item.get("steps", []):
                if st.get("screenshot_path"):
                    total_screenshots += 1
            for fl in item.get("audit_flags", []):
                fcopy = dict(fl)
                fcopy.setdefault("job_id", item.get("job_id", ""))
                fcopy.setdefault("company", item.get("company", ""))
                fcopy.setdefault("bucket", bucket_name)
                all_flags.append(fcopy)

    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "trigger_source": trigger_source,
        "status": status,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed_sec": round(float(elapsed_sec), 2),
        "counts": {
            "applied": len(enriched_applied),
            "parked": len(enriched_parked),
            "errors": len(enriched_errors),
            "referral_held": len(referral_held_items or []),
            "pruned": max(0, int(pruned_count)),
            "screenshots": total_screenshots,
            "deterministic_flags": len(all_flags),
        },
        "applied_items": enriched_applied,
        "parked_items": enriched_parked,
        "error_items": enriched_errors,
        "referral_held_items": list(referral_held_items or []),
        "deterministic_flags": all_flags,
        "agent_audit": None,
        "report_sent_at": None,
        "report_meta": {},
        "notes": notes,
    }
    manifest_path = run_dir / "manifest.json"
    _atomic_write_json(manifest_path, manifest)

    with contextlib.suppress(Exception):
        prune_old_run_artifacts(keep_days=14, runs_root=root)

    return manifest_path


def load_run_manifest(run_id: str, runs_root: Path | None = None) -> dict[str, Any] | None:
    """Loads a run's `manifest.json` if present."""
    if not run_id:
        return None
    path = get_runs_root(runs_root) / _sanitize_slug(run_id, 64) / "manifest.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def list_run_manifests(
    limit: int = 20, runs_root: Path | None = None, include_tests: bool = False
) -> list[dict[str, Any]]:
    """Lists recent run manifests sorted newest-first."""
    root = get_runs_root(runs_root)
    manifests: list[dict[str, Any]] = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        if not include_tests and child.name.startswith("test_"):
            continue
        mpath = child / "manifest.json"
        if not mpath.exists():
            continue
        with contextlib.suppress(OSError, json.JSONDecodeError):
            data = json.loads(mpath.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                manifests.append(data)
    manifests.sort(key=lambda m: (str(m.get("completed_at_utc", "")), str(m.get("run_id", ""))), reverse=True)
    return manifests[: max(1, int(limit))]


def get_latest_run_id(runs_root: Path | None = None, include_tests: bool = False) -> str | None:
    """Returns the most recent manifest `run_id`, or `None` if no manifests exist."""
    items = list_run_manifests(limit=1, runs_root=runs_root, include_tests=include_tests)
    return str(items[0]["run_id"]) if items else None


def save_agent_audit(run_id: str, agent_audit: dict[str, Any], runs_root: Path | None = None) -> dict[str, Any] | None:
    """Persists the Antigravity agent's multimodal vision audit into `manifest.json`."""
    manifest = load_run_manifest(run_id, runs_root=runs_root)
    if manifest is None:
        return None
    normalized = {
        "verdict": str(agent_audit.get("verdict") or "REVIEWED").upper(),
        "summary": str(agent_audit.get("summary") or "").strip(),
        "reviewed_screenshots": int(agent_audit.get("reviewed_screenshots") or 0),
        "findings": list(agent_audit.get("findings") or []),
        "audited_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    manifest["agent_audit"] = normalized
    path = get_runs_root(runs_root) / _sanitize_slug(run_id, 64) / "manifest.json"
    _atomic_write_json(path, manifest)
    return manifest


def mark_report_sent(
    run_id: str,
    archive_path: str = "",
    mime_bytes: int = 0,
    sent_via: str = "smtp",
    runs_root: Path | None = None,
) -> dict[str, Any] | None:
    """Stamps `report_sent_at` on `manifest.json` so watchdog won't duplicate emails."""
    manifest = load_run_manifest(run_id, runs_root=runs_root)
    if manifest is None:
        return None
    manifest["report_sent_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    manifest["report_meta"] = {
        "archive_path": str(archive_path),
        "mime_bytes": int(mime_bytes),
        "sent_via": str(sent_via),
    }
    path = get_runs_root(runs_root) / _sanitize_slug(run_id, 64) / "manifest.json"
    _atomic_write_json(path, manifest)
    return manifest


def get_unreported_runs(
    min_age_minutes: float = 5.0,
    max_age_hours: float = 24.0,
    runs_root: Path | None = None,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """
    Returns finished non-test runs with `report_sent_at is None` older than `min_age_minutes`
    so the Dead-Man's-Switch watchdog can send a fail-safe deterministic fallback report.
    """
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    min_cutoff = now - timedelta(minutes=float(min_age_minutes))
    max_cutoff = now - timedelta(hours=float(max_age_hours))

    unreported: list[dict[str, Any]] = []
    for m in list_run_manifests(limit=25, runs_root=runs_root, include_tests=False):
        if m.get("report_sent_at"):
            continue
        ts_raw = str(m.get("completed_at_utc") or "")
        if not ts_raw:
            continue
        dt = None
        with contextlib.suppress(ValueError):
            dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        if dt is not None and max_cutoff <= dt <= min_cutoff:
            unreported.append(m)
    return unreported


def build_agent_audit_dump(run_id: str | None = None, runs_root: Path | None = None) -> dict[str, Any]:
    """
    Builds a concise, structured JSON dump for the scheduled Antigravity agent so it can
    visually inspect every captured form JPEG via `read_file` against candidate ground truth.
    """
    target_id = run_id or get_latest_run_id(runs_root=runs_root, include_tests=False)
    if not target_id:
        return {"status": "empty", "message": "No autopilot run manifests found."}

    manifest = load_run_manifest(target_id, runs_root=runs_root)
    if manifest is None:
        return {"status": "not_found", "run_id": target_id}

    def _compact_jobs(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for it in items:
            out.append(
                {
                    "job_id": it.get("job_id", ""),
                    "company": it.get("company", ""),
                    "title": it.get("title", ""),
                    "vendor": it.get("vendor", ""),
                    "url": it.get("url", ""),
                    "reason": it.get("reason") or it.get("error") or "",
                    "unmapped_fields": it.get("unmapped_fields", []),
                    "empty_required_fields": it.get("empty_required_fields", []),
                    "audit_flags": it.get("audit_flags", []),
                    "screenshots": [
                        {
                            "step_index": st.get("step_index"),
                            "step_name": st.get("step_name"),
                            "is_pre_submit": st.get("is_pre_submit", False),
                            "screenshot_path": st.get("screenshot_path", ""),
                            "snapshot_json_path": st.get("snapshot_json_path", ""),
                            "flags": st.get("flags", []),
                        }
                        for st in it.get("steps", [])
                        if st.get("screenshot_path")
                    ],
                }
            )
        return out

    return {
        "status": "ok",
        "run_id": manifest["run_id"],
        "run_status": manifest.get("status", "UNKNOWN"),
        "completed_at_utc": manifest.get("completed_at_utc", ""),
        "counts": manifest.get("counts", {}),
        "deterministic_flags": manifest.get("deterministic_flags", []),
        "completed_jobs": _compact_jobs(manifest.get("applied_items", [])),
        "stuck_or_parked_jobs": _compact_jobs(manifest.get("parked_items", [])),
        "error_jobs": _compact_jobs(manifest.get("error_items", [])),
        "referral_held_jobs": manifest.get("referral_held_items", []),
        "report_sent_at": manifest.get("report_sent_at"),
        "audit_instructions": (
            "Visually inspect the listed `screenshot_path` JPEG files with read_file against "
            "data/profile/candidate_master_data.json (personal details, Bengaluru/Karnataka/India, "
            "7 YOE, 60 Days notice, current/expected CTC, Information Technology). "
            "Flag any wrong dropdown picks, inverted Yes/No work authorization answers, wrong resume PDFs, "
            "or garbled inputs, then call `main.py autopilot-report --run-id <run_id> --agent-audit-json '...'`."
        ),
    }
