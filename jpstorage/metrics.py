"""Prometheus text-format exposition built from engine status and scrub state."""
from __future__ import annotations


def _escape(value) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _line(name, value, **labels) -> str:
    if labels:
        rendered = ",".join(f'{k}="{_escape(v)}"' for k, v in sorted(labels.items()))
        return f"{name}{{{rendered}}} {value}"
    return f"{name} {value}"


def render_metrics(status: dict, scrub: dict | None = None) -> str:
    out = []

    def metric(name, help_text, kind="gauge"):
        out.append(f"# HELP {name} {help_text}")
        out.append(f"# TYPE {name} {kind}")

    members = status.get("members", [])
    objects = status.get("objects", [])
    metric("jpusd_members", "Registered pool members.")
    out.append(_line("jpusd_members", len(members)))
    metric("jpusd_members_online", "Pool members currently reachable.")
    out.append(_line("jpusd_members_online", sum(1 for m in members if m.get("online"))))
    metric("jpusd_member_free_bytes", "Free bytes on each member volume.")
    for m in members:
        out.append(_line("jpusd_member_free_bytes", int(m.get("free_bytes", 0)), member=m.get("id", "")))
    metric("jpusd_objects", "Stored objects by state.")
    states = {}
    for o in objects:
        states[o.get("state", "UNKNOWN")] = states.get(o.get("state", "UNKNOWN"), 0) + 1
    if not states:
        out.append(_line("jpusd_objects", 0, state="COMMITTED"))
    for state, count in sorted(states.items()):
        out.append(_line("jpusd_objects", count, state=state))
    metric("jpusd_committed_bytes", "Bytes of committed objects (single copy).")
    out.append(_line("jpusd_committed_bytes", int(status.get("committed_bytes", 0))))
    audit = status.get("audit", {}) or {}
    metric("jpusd_audit_valid", "1 when the hash-chained audit log verifies.")
    out.append(_line("jpusd_audit_valid", 1 if audit.get("valid") else 0))
    metric("jpusd_audit_entries", "Entries in the audit log.")
    out.append(_line("jpusd_audit_entries", int(audit.get("entries", 0) or 0)))
    if scrub is not None:
        metric("jpusd_scrub_running", "1 while an integrity scrub is running.")
        out.append(_line("jpusd_scrub_running", 1 if scrub.get("running") else 0))
        last = scrub.get("last_result") or {}
        metric("jpusd_scrub_last_unhealthy_objects", "Unhealthy objects found by the last scrub.")
        out.append(_line("jpusd_scrub_last_unhealthy_objects", int(last.get("unhealthy", 0))))
        metric("jpusd_scrub_last_finished_timestamp_seconds", "Unix time the last scrub finished.")
        out.append(_line("jpusd_scrub_last_finished_timestamp_seconds", float(scrub.get("last_finished") or 0)))
    return "\n".join(out) + "\n"
