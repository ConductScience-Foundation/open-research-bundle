from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone

NIH_REPORTER_ENDPOINT = "https://api.reporter.nih.gov/v2/projects/search"


def lookup_nih_grant(grant_number: str, timeout: int = 15) -> dict:
    """Query public NIH RePORTER v2 for an award by Core Project Number."""
    clean = grant_number.strip().upper()
    payload = json.dumps({
        "criteria": {"project_nums": [clean]},
        "offset": 0,
        "limit": 1,
    }).encode("utf-8")
    req = urllib.request.Request(
        NIH_REPORTER_ENDPOINT,
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    results = data.get("results") or []
    if not results:
        return {"found": False, "grantNumber": clean}
    row = results[0]
    pis = row.get("principal_investigators") or []
    lead_pi = pis[0].get("full_name") if pis else None
    org = row.get("organization") or {}
    return {
        "found": True,
        "grantNumber": row.get("core_project_num") or clean,
        "projectTitle": row.get("project_title") or "",
        "institution": org.get("org_name") or "",
        "piName": lead_pi or "",
        "nihInstitute": (row.get("agency_ic_admin") or {}).get("abbreviation") or "NIH",
        "projectEndDate": row.get("project_end_date"),
    }


def format_rppr_c5c_block(
    *,
    grant_number: str,
    project_title: str,
    outputs: list[dict],
    prepared_date: str | None = None,
) -> str:
    """Render an eRA Commons RPPR Section C.5.c plain-text reporting block."""
    today = prepared_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = [
        "eRA COMMONS RPPR SECTION C.5.c (DATA MANAGEMENT AND SHARING)",
        f"Award / Core Project Number: {grant_number or 'Not specified'}",
        f"Project Title: {project_title or 'Not specified'}",
        f"Prepared: {today}",
        "",
    ]
    for idx, item in enumerate(outputs, start=1):
        lines.extend([
            f"Data Type {idx}: {item.get('dataType', 'Primary scientific dataset')}",
            f"  Has data been generated to date? {'Yes' if item.get('generated', True) else 'No'}",
            f"  Has data been shared for use by others? {'Yes' if item.get('shared', False) else 'No'}",
            f"  Repository: {item.get('repository') or 'ConductScience Data'}",
            f"  Unique Persistent Identifiers (DOI / Accession / SWHID): {item.get('identifiers') or 'Pending'}",
            f"  Status: {item.get('status') or 'Being prepared for repository submission'}",
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"
