"""
Isolated Autopilot Audit Emailer with Inline CID JPEG Filmstrips & 15 MB MIME Guard
(`src/observability/mailer.py`).

Zero coupling to `src/notifier/email_reporter.py` or `src/storage/database.py`.
Archives every rendered report locally to `data/logs/autopilot_report_<run_id>.html`
and dispatches via Gmail `SMTP_SSL:465` using `.env` credentials.
"""

from __future__ import annotations

import email.utils
import html
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from src.observability.recorder import (
    get_runs_root,
    get_unreported_runs,
    load_run_manifest,
    mark_report_sent,
)

# Hard 15 MB raw MIME ceiling (comfortably under Gmail's 25 MB limit including headers & Base64)
MAX_MIME_BYTES = 15 * 1024 * 1024


def _clean_env_email(raw: str | None) -> str:
    val = str(raw or "").strip().strip('"').strip("'")
    if "#" in val:
        val = val.split("#", 1)[0].strip()
    return val


def _clean_env_password(raw: str | None) -> str:
    val = str(raw or "").strip().strip('"').strip("'")
    return "".join(val.split())


def _get_smtp_config() -> tuple[str, str, str]:
    load_dotenv()
    sender = _clean_env_email(os.getenv("GMAIL_USER") or os.getenv("GMAIL_SENDER"))
    password = _clean_env_password(os.getenv("GMAIL_APP_PASSWORD"))
    recipient = _clean_env_email(os.getenv("REPORT_RECIPIENT")) or sender
    return sender, password, recipient


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _select_cid_images(
    manifest: dict[str, Any], max_mime_bytes: int = MAX_MIME_BYTES
) -> tuple[dict[str, str], list[tuple[str, Path, bytes]], int]:
    """
    Prioritizes step JPEGs under the strict MIME byte ceiling:
      Priority 0: Steps with bad-fill flags
      Priority 1: Stuck / parked / error job screenshots
      Priority 2: Completed job review / questions / confirmation / remaining steps
    Returns `(path_to_cid, attached_list[(cid_with_brackets, path, bytes)], omitted_count)`.
    """
    candidates: list[tuple[int, str, Path]] = []
    seen_paths: set[str] = set()

    def _enqueue(items: list[dict[str, Any]], base_prio: int) -> None:
        for it in items:
            for st in it.get("steps", []):
                sp = str(st.get("screenshot_path") or "")
                if not sp or sp in seen_paths:
                    continue
                p = Path(sp)
                if not p.exists() or not p.is_file():
                    continue
                seen_paths.add(sp)
                prio = 0 if st.get("flags") else base_prio
                if prio == 2 and any(
                    k in str(st.get("step_name", "")).lower() for k in ("review", "submit", "question", "confirm")
                ):
                    prio = 1
                candidates.append((prio, sp, p))

    _enqueue(manifest.get("parked_items", []), base_prio=1)
    _enqueue(manifest.get("error_items", []), base_prio=1)
    _enqueue(manifest.get("applied_items", []), base_prio=2)

    candidates.sort(key=lambda row: row[0])

    # Reserve 256 KB for HTML + headers
    used_bytes = 256 * 1024
    path_to_cid: dict[str, str] = {}
    attachments: list[tuple[str, Path, bytes]] = []
    omitted = 0

    for _prio, sp, p in candidates:
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        # Base64 expands binary by ~4/3 (+ headers/boundaries)
        est_mime = int(len(raw) * 1.37) + 512
        if used_bytes + est_mime > max_mime_bytes:
            omitted += 1
            continue
        used_bytes += est_mime
        cid_header = email.utils.make_msgid(domain="autopilot.audit.local")
        path_to_cid[sp] = cid_header[1:-1]
        attachments.append((cid_header, p, raw))

    return path_to_cid, attachments, omitted


def build_autopilot_audit_html(
    manifest: dict[str, Any],
    path_to_cid: dict[str, str] | None = None,
    omitted_images: int = 0,
    for_local_archive: bool = False,
) -> str:
    """
    Renders a clean, inline-CSS HTML audit digest suitable for Gmail (CID images)
    and local browser inspection (`file://` image paths when `for_local_archive=True`).
    """
    run_id = str(manifest.get("run_id", "unknown"))
    counts = manifest.get("counts", {})
    applied = manifest.get("applied_items", [])
    parked = manifest.get("parked_items", [])
    errors = manifest.get("error_items", [])
    referrals = manifest.get("referral_held_items", [])
    det_flags = manifest.get("deterministic_flags", [])
    agent_audit = manifest.get("agent_audit") or {}
    agent_findings = agent_audit.get("findings", []) if isinstance(agent_audit, dict) else []

    total_flags = len(det_flags) + len(agent_findings)
    if total_flags > 0:
        verdict_bg, verdict_fg, verdict_label = (
            "#fef2f2",
            "#b91c1c",
            f"⚠️ {total_flags} SUSPECTED FILL ISSUE(S) — REVIEW",
        )
    elif agent_audit:
        verdict_bg, verdict_fg, verdict_label = "#ecfdf5", "#047857", "✅ AGENT VISION AUDIT VERIFIED — CLEAN"
    else:
        verdict_bg, verdict_fg, verdict_label = "#eff6ff", "#1d4ed8", "📋 DETERMINISTIC AUDIT COMPLETE — 0 FLAGS"

    cid_map = path_to_cid or {}

    def _img_tag(step: dict[str, Any]) -> str:
        sp = str(step.get("screenshot_path") or "")
        if not sp:
            return ""
        sname = _esc(step.get("step_name", "Step"))
        sidx = step.get("step_index", "")
        has_flag = bool(step.get("flags"))
        border = "#dc2626" if has_flag else "#cbd5e1"
        badge = " <span style='color:#dc2626;font-weight:bold;'>⚠️ FLAG</span>" if has_flag else ""
        if for_local_archive:
            src = f"file://{_esc(sp)}"
        elif sp in cid_map:
            src = f"cid:{_esc(cid_map[sp])}"
        else:
            return (
                f"<div style='margin:6px 0;padding:8px;background:#f8fafc;border:1px dashed #94a3b8;font-size:12px;'>"
                f"📷 Step {sidx} ({sname}): omitted to stay under 15 MB Gmail cap — archived locally at <code>{_esc(sp)}</code>"
                f"</div>"
            )
        return (
            f"<div style='margin:10px 0;padding:8px;border:1px solid {border};border-radius:6px;background:#ffffff;'>"
            f"<div style='font-size:12px;font-weight:bold;color:#334155;margin-bottom:6px;'>"
            f"Page {sidx}: {sname}{badge} <span style='font-weight:normal;color:#64748b;'>({step.get('fields_count', 0)} fields captured)</span>"
            f"</div>"
            f"<img src='{src}' alt='{sname}' style='max-width:100%;height:auto;border:1px solid #e2e8f0;border-radius:4px;display:block;' />"
            f"</div>"
        )

    sections: list[str] = []

    # 1. Header & KPI Scorecard
    sections.append(
        f"<div style='background:#0f172a;color:#f8fafc;padding:20px;border-radius:10px 10px 0 0;'>"
        f"<div style='font-size:12px;letter-spacing:0.08em;color:#94a3b8;text-transform:uppercase;'>Antigravity Autopilot Observability Report</div>"
        f"<h2 style='margin:6px 0 4px 0;font-size:20px;'>Run <code>{_esc(run_id)}</code></h2>"
        f"<div style='font-size:13px;color:#cbd5e1;'>Status: <strong>{_esc(manifest.get('status'))}</strong> · "
        f"Trigger: {_esc(manifest.get('trigger_source'))} · Completed: {_esc(manifest.get('completed_at_utc'))} · "
        f"Elapsed: {manifest.get('elapsed_sec', 0)}s</div>"
        f"</div>"
        f"<div style='background:{verdict_bg};color:{verdict_fg};padding:12px 18px;font-weight:bold;font-size:14px;border:1px solid #e2e8f0;border-top:none;'>"
        f"{verdict_label}"
        + (
            f"<div style='font-weight:normal;font-size:13px;margin-top:4px;color:#334155;'>"
            f"<strong>Agent Vision Summary:</strong> {_esc(agent_audit.get('summary'))}</div>"
            if agent_audit.get("summary")
            else ""
        )
        + "</div>"
        f"<table style='width:100%;border-collapse:collapse;margin:14px 0;background:#f8fafc;border:1px solid #e2e8f0;'>"
        f"<tr>"
        f"<td style='padding:12px;text-align:center;border-right:1px solid #e2e8f0;'><div style='font-size:22px;font-weight:bold;color:#059669;'>{counts.get('applied', len(applied))}</div><div style='font-size:11px;color:#475569;'>COMPLETED</div></td>"
        f"<td style='padding:12px;text-align:center;border-right:1px solid #e2e8f0;'><div style='font-size:22px;font-weight:bold;color:#d97706;'>{counts.get('parked', len(parked))}</div><div style='font-size:11px;color:#475569;'>STUCK / PARKED</div></td>"
        f"<td style='padding:12px;text-align:center;border-right:1px solid #e2e8f0;'><div style='font-size:22px;font-weight:bold;color:#2563eb;'>{counts.get('referral_held', len(referrals))}</div><div style='font-size:11px;color:#475569;'>REFERRAL HELD</div></td>"
        f"<td style='padding:12px;text-align:center;border-right:1px solid #e2e8f0;'><div style='font-size:22px;font-weight:bold;color:#dc2626;'>{counts.get('errors', len(errors))}</div><div style='font-size:11px;color:#475569;'>ERRORS</div></td>"
        f"<td style='padding:12px;text-align:center;'><div style='font-size:22px;font-weight:bold;color:#475569;'>{counts.get('screenshots', 0)}</div><div style='font-size:11px;color:#475569;'>PAGE SHOTS</div></td>"
        f"</tr></table>"
    )

    # 2. Suspected Hallucinations / Bad-Fill Alerts
    if total_flags > 0:
        rows_html = []
        for fl in det_flags:
            rows_html.append(
                f"<tr><td style='padding:6px;border:1px solid #fecaca;'><strong>{_esc(fl.get('severity', 'HIGH'))}</strong> (DOM)</td>"
                f"<td style='padding:6px;border:1px solid #fecaca;'>{_esc(fl.get('company'))} ({_esc(fl.get('job_id'))})</td>"
                f"<td style='padding:6px;border:1px solid #fecaca;'>{_esc(fl.get('step'))}</td>"
                f"<td style='padding:6px;border:1px solid #fecaca;'>{_esc(fl.get('field'))}</td>"
                f"<td style='padding:6px;border:1px solid #fecaca;color:#b91c1c;'>{_esc(fl.get('observed'))}</td>"
                f"<td style='padding:6px;border:1px solid #fecaca;'>{_esc(fl.get('expected'))}</td></tr>"
            )
        for af in agent_findings:
            rows_html.append(
                f"<tr><td style='padding:6px;border:1px solid #fecaca;'><strong>{_esc(af.get('severity', 'HIGH'))}</strong> (AI Vision)</td>"
                f"<td style='padding:6px;border:1px solid #fecaca;'>{_esc(af.get('company'))} ({_esc(af.get('job_id'))})</td>"
                f"<td style='padding:6px;border:1px solid #fecaca;'>{_esc(af.get('step_name') or af.get('step'))}</td>"
                f"<td style='padding:6px;border:1px solid #fecaca;'>{_esc(af.get('field') or 'Visual Check')}</td>"
                f"<td style='padding:6px;border:1px solid #fecaca;color:#b91c1c;'>{_esc(af.get('issue') or af.get('observed'))}</td>"
                f"<td style='padding:6px;border:1px solid #fecaca;'>{_esc(af.get('expected', ''))}</td></tr>"
            )
        sections.append(
            "<h3 style='color:#b91c1c;margin-top:20px;'>⚠️ Suspected Hallucinations / Bad-Fill Findings</h3>"
            "<table style='width:100%;border-collapse:collapse;font-size:12px;background:#fff5f5;'>"
            "<tr style='background:#fee2e2;text-align:left;'>"
            "<th style='padding:6px;border:1px solid #fecaca;'>Source</th>"
            "<th style='padding:6px;border:1px solid #fecaca;'>Job</th>"
            "<th style='padding:6px;border:1px solid #fecaca;'>Page</th>"
            "<th style='padding:6px;border:1px solid #fecaca;'>Field</th>"
            "<th style='padding:6px;border:1px solid #fecaca;'>Observed Issue</th>"
            "<th style='padding:6px;border:1px solid #fecaca;'>Expected Ground Truth</th></tr>"
            + "".join(rows_html)
            + "</table>"
        )

    # 3. Stuck / Parked Applications (Actionable in This Session)
    sections.append(
        "<h3 style='color:#b45309;margin-top:22px;'>🚧 Stuck / Parked Applications (Complete in Interactive Session)</h3>"
    )
    if parked or errors:
        resume_ids = [str(it.get("job_id")) for it in (parked + errors) if it.get("job_id")]
        if resume_ids:
            sections.append(
                f"<div style='background:#fffbeb;border:1px solid #fcd34d;border-radius:6px;padding:10px 14px;margin-bottom:12px;font-size:13px;'>"
                f"<strong>Copy-Paste Prompt for This Antigravity Session:</strong><br/>"
                f"<code style='display:inline-block;margin-top:4px;padding:4px 8px;background:#fef3c7;border-radius:4px;'>"
                f"Finish the stuck/parked applications from {_esc(run_id)}: {_esc(', '.join(resume_ids))}</code>"
                f"</div>"
            )
        for it in parked + errors:
            url = _esc(it.get("url", ""))
            reason = _esc(it.get("reason") or it.get("error") or it.get("status") or "NEEDS_REVIEW")
            unmapped = it.get("unmapped_fields") or []
            missing_req = it.get("empty_required_fields") or []
            imgs = "".join(_img_tag(st) for st in it.get("steps", []))
            sections.append(
                f"<div style='border:1px solid #fcd34d;border-radius:8px;padding:12px;margin-bottom:14px;background:#fffdf7;'>"
                f"<div style='font-size:15px;font-weight:bold;color:#0f172a;'>{_esc(it.get('company'))} — {_esc(it.get('title') or 'Role')} "
                f"<span style='font-size:12px;font-weight:normal;color:#64748b;'>(ID: {_esc(it.get('job_id'))} · {_esc(it.get('vendor') or 'ATS')})</span></div>"
                f"<div style='font-size:13px;color:#b45309;margin:4px 0;'><strong>Reason:</strong> {reason}</div>"
                + (
                    f"<div style='font-size:12px;color:#475569;'><strong>Unmapped Fields:</strong> {_esc(', '.join(str(x) for x in unmapped[:8]))}</div>"
                    if unmapped
                    else ""
                )
                + (
                    f"<div style='font-size:12px;color:#dc2626;'><strong>Empty Required:</strong> {_esc(', '.join(str(x) for x in missing_req[:8]))}</div>"
                    if missing_req
                    else ""
                )
                + (f"<div style='margin:6px 0;font-size:12px;'><a href='{url}'>{url}</a></div>" if url else "")
                + imgs
                + "</div>"
            )
    else:
        sections.append(
            "<p style='font-size:13px;color:#64748b;'>None — zero stuck or parked applications in this run.</p>"
        )

    # 4. Completed Applications (With Per-Page Visual Proof)
    sections.append("<h3 style='color:#047857;margin-top:22px;'>✅ Completed Applications (Per-Page Visual Proof)</h3>")
    if applied:
        for it in applied:
            url = _esc(it.get("url", ""))
            jflags = it.get("audit_flags") or []
            badge = (
                f"<span style='background:#fee2e2;color:#b91c1c;padding:2px 8px;border-radius:10px;font-size:11px;'>⚠️ {len(jflags)} flag(s)</span>"
                if jflags
                else "<span style='background:#dcfce7;color:#15803d;padding:2px 8px;border-radius:10px;font-size:11px;'>✅ CLEAN</span>"
            )
            imgs = "".join(_img_tag(st) for st in it.get("steps", []))
            sections.append(
                f"<div style='border:1px solid #cbd5e1;border-radius:8px;padding:12px;margin-bottom:14px;background:#ffffff;'>"
                f"<div style='font-size:15px;font-weight:bold;color:#0f172a;'>{_esc(it.get('company'))} — {_esc(it.get('title') or 'Role')} {badge}</div>"
                f"<div style='font-size:12px;color:#64748b;margin:3px 0;'>Job ID: <code>{_esc(it.get('job_id'))}</code> · "
                f"Vendor: {_esc(it.get('vendor') or 'ATS')} · Pages Captured: {len(it.get('steps', []))}</div>"
                + (f"<div style='margin:4px 0 8px 0;font-size:12px;'><a href='{url}'>{url}</a></div>" if url else "")
                + (
                    imgs
                    or "<div style='font-size:12px;color:#94a3b8;'>No step screenshots recorded for this item.</div>"
                )
                + "</div>"
            )
    else:
        sections.append("<p style='font-size:13px;color:#64748b;'>No applications submitted in this run.</p>")

    # 5. Referral-Held Elite Orgs
    if referrals:
        ref_rows = "".join(
            f"<tr><td style='padding:6px;border:1px solid #e2e8f0;'><strong>{_esc(r.get('company'))}</strong></td>"
            f"<td style='padding:6px;border:1px solid #e2e8f0;'>{_esc(r.get('title'))}</td>"
            f"<td style='padding:6px;border:1px solid #e2e8f0;'>{_esc(r.get('hold_reason') or r.get('reason'))}</td>"
            f"<td style='padding:6px;border:1px solid #e2e8f0;'><a href='{_esc(r.get('url'))}'>Link</a></td></tr>"
            for r in referrals
        )
        sections.append(
            "<h3 style='color:#1d4ed8;margin-top:22px;'>🤝 Referral-Held Elite Organizations (Action Needed)</h3>"
            "<table style='width:100%;border-collapse:collapse;font-size:12px;'>"
            "<tr style='background:#eff6ff;text-align:left;'>"
            "<th style='padding:6px;border:1px solid #e2e8f0;'>Company</th>"
            "<th style='padding:6px;border:1px solid #e2e8f0;'>Role</th>"
            "<th style='padding:6px;border:1px solid #e2e8f0;'>Hold Reason</th>"
            "<th style='padding:6px;border:1px solid #e2e8f0;'>URL</th></tr>" + ref_rows + "</table>"
        )

    overflow_note = (
        f"<p style='font-size:12px;color:#b45309;'>ℹ️ {omitted_images} screenshot(s) were omitted from inline email "
        f"to respect the 15 MB Gmail safety ceiling. Open the local HTML archive to inspect all full-res pages.</p>"
        if omitted_images > 0 and not for_local_archive
        else ""
    )

    return (
        "<!doctype html><html><head><meta charset='utf-8'></head>"
        "<body style='font-family:Arial,Helvetica,sans-serif;color:#0f172a;background:#f1f5f9;margin:0;padding:16px;'>"
        "<div style='max-width:860px;margin:0 auto;background:#ffffff;padding:20px;border-radius:10px;box-shadow:0 1px 3px rgba(0,0,0,0.08);'>"
        + "".join(sections)
        + overflow_note
        + "<hr style='border:none;border-top:1px solid #e2e8f0;margin:20px 0 10px 0;'/>"
        f"<div style='font-size:11px;color:#64748b;'>Dashboard: <a href='http://127.0.0.1:8000'>http://127.0.0.1:8000</a> · "
        f"Run Manifest: <code>data/logs/autopilot_runs/{_esc(run_id)}/manifest.json</code></div>"
        "</div></body></html>"
    )


def send_autopilot_audit_report(
    run_id: str,
    runs_root: Path | None = None,
    dry_run: bool = False,
    max_mime_bytes: int = MAX_MIME_BYTES,
    sent_via: str = "agent_autopilot_report",
) -> dict[str, Any]:
    """
    Renders, archives locally, and dispatches the Gmail inline-CID HTML audit report
    for `run_id`. Enforces the 15 MB raw MIME ceiling and stamps `report_sent_at`.
    """
    manifest = load_run_manifest(run_id, runs_root=runs_root)
    if manifest is None:
        return {"ok": False, "reason": "manifest_not_found", "run_id": run_id}

    root = get_runs_root(runs_root)
    logs_dir = root.parent
    archive_path = logs_dir / f"autopilot_report_{run_id}.html"

    path_to_cid, attachments, omitted = _select_cid_images(manifest, max_mime_bytes=max_mime_bytes)
    local_html = build_autopilot_audit_html(manifest, for_local_archive=True)
    archive_path.write_text(local_html, encoding="utf-8")

    email_html = build_autopilot_audit_html(
        manifest, path_to_cid=path_to_cid, omitted_images=omitted, for_local_archive=False
    )

    counts = manifest.get("counts", {})
    total_flags = len(manifest.get("deterministic_flags", [])) + len(
        (manifest.get("agent_audit") or {}).get("findings", [])
    )
    flag_prefix = f"⚠️ [{total_flags} FLAG(S)] " if total_flags > 0 else ""
    subject = (
        f"{flag_prefix}🤖 Autopilot Audit ({run_id}): "
        f"{counts.get('applied', 0)} Applied · {counts.get('parked', 0)} Stuck · "
        f"{counts.get('referral_held', 0)} Referrals"
    )

    sender, password, recipient = _get_smtp_config()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender or "autopilot@localhost"
    msg["To"] = recipient or "autopilot@localhost"
    msg.set_content(
        f"{subject}\n"
        f"Applied: {counts.get('applied', 0)} | Stuck/Parked: {counts.get('parked', 0)} | "
        f"Errors: {counts.get('errors', 0)} | Flags: {total_flags}\n"
        f"Full local archive: {archive_path}\n"
        f"Dashboard: http://127.0.0.1:8000"
    )
    msg.add_alternative(email_html, subtype="html")
    html_part = msg.get_payload()[1]
    for cid_hdr, img_path, raw_bytes in attachments:
        html_part.add_related(
            raw_bytes,
            maintype="image",
            subtype="jpeg",
            cid=cid_hdr,
            filename=img_path.name,
        )

    raw_mime_size = len(msg.as_bytes())

    if dry_run:
        return {
            "ok": True,
            "sent": False,
            "dry_run": True,
            "run_id": run_id,
            "subject": subject,
            "archive_path": str(archive_path),
            "embedded_images": len(attachments),
            "omitted_images": omitted,
            "mime_bytes": raw_mime_size,
            "within_15mb_cap": raw_mime_size <= max_mime_bytes,
        }

    if not (sender and password):
        return {
            "ok": False,
            "sent": False,
            "reason": "smtp_not_configured",
            "run_id": run_id,
            "archive_path": str(archive_path),
            "embedded_images": len(attachments),
            "omitted_images": omitted,
            "mime_bytes": raw_mime_size,
        }

    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as server:
                server.login(sender, password)
                server.send_message(msg)
            mark_report_sent(
                run_id=run_id,
                archive_path=str(archive_path),
                mime_bytes=raw_mime_size,
                sent_via=sent_via,
                runs_root=runs_root,
            )
            return {
                "ok": True,
                "sent": True,
                "run_id": run_id,
                "subject": subject,
                "archive_path": str(archive_path),
                "embedded_images": len(attachments),
                "omitted_images": omitted,
                "mime_bytes": raw_mime_size,
                "within_15mb_cap": raw_mime_size <= max_mime_bytes,
                "attempts": attempt + 1,
            }
        except (smtplib.SMTPServerDisconnected, OSError) as exc:
            last_exc = exc
            if attempt == 0:
                continue
        except Exception as exc:
            last_exc = exc
            break

    return {
        "ok": False,
        "sent": False,
        "reason": f"smtp_error: {last_exc}",
        "run_id": run_id,
        "archive_path": str(archive_path),
        "mime_bytes": raw_mime_size,
    }


def dispatch_unreported_run_fallbacks(
    min_age_minutes: float = 5.0,
    runs_root: Path | None = None,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """
    Fail-safe called by `run_autopilot_watchdog(notify=True)`: if an automated run
    finished/crashed before the agent sent its email, sends the deterministic fallback report.
    """
    dispatched: list[dict[str, Any]] = []
    for manifest in get_unreported_runs(min_age_minutes=min_age_minutes, runs_root=runs_root):
        rid = str(manifest.get("run_id") or "")
        if not rid:
            continue
        res = send_autopilot_audit_report(
            run_id=rid,
            runs_root=runs_root,
            dry_run=dry_run,
            sent_via="watchdog_fallback",
        )
        dispatched.append(res)
    return dispatched
