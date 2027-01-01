"""
Isolated Autopilot Application Observability & Visual Audit Package.

Provides zero-coupling, fail-closed step screenshot recording, deterministic
ground-truth bad-fill detection, atomic per-run JSON manifests, and a Gmail
inline-CID HTML audit mailer. Controlled via `OBSERVABILITY_ENABLED` (default 1).
"""

from __future__ import annotations

from src.observability.mailer import (
    MAX_MIME_BYTES,
    build_autopilot_audit_html,
    dispatch_unreported_run_fallbacks,
    send_autopilot_audit_report,
)
from src.observability.recorder import (
    audit_step_fields_against_ground_truth,
    build_agent_audit_dump,
    emit_step_checkpoint,
    finalize_run_manifest,
    get_active_job_record,
    get_latest_run_id,
    get_runs_root,
    get_unreported_runs,
    is_observability_enabled,
    list_run_manifests,
    load_run_manifest,
    mark_report_sent,
    observe_job_context,
    prune_old_run_artifacts,
    redact_sensitive_field,
    save_agent_audit,
)

__all__ = [
    "MAX_MIME_BYTES",
    "audit_step_fields_against_ground_truth",
    "build_agent_audit_dump",
    "build_autopilot_audit_html",
    "dispatch_unreported_run_fallbacks",
    "emit_step_checkpoint",
    "finalize_run_manifest",
    "get_active_job_record",
    "get_latest_run_id",
    "get_runs_root",
    "get_unreported_runs",
    "is_observability_enabled",
    "list_run_manifests",
    "load_run_manifest",
    "mark_report_sent",
    "observe_job_context",
    "prune_old_run_artifacts",
    "redact_sensitive_field",
    "save_agent_audit",
    "send_autopilot_audit_report",
]
