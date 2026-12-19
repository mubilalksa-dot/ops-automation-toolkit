"""Turn a summary into a webhook payload (n8n, Slack, Teams, ...)."""

from __future__ import annotations

from .report import Summary


def alert_payload(summary: Summary, source: str = "ops-automation-toolkit") -> dict:
    overdue = [m for m in summary.maintenance if m["state"] == "overdue"]
    severity = "high" if overdue else "normal" if summary.flags else "low"

    headline = (
        f"{summary.trips_completed}/{summary.trips_total} trips completed, "
        f"{summary.distance_km:,.0f} km"
    )
    if overdue:
        headline += f" — {len(overdue)} vehicle(s) overdue for service"

    return {
        "source": source,
        "severity": severity,
        "headline": headline,
        "flags": summary.flags,
        "maintenance": summary.maintenance,
        "summary": summary.to_dict(),
    }
