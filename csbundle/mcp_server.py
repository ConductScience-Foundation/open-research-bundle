"""Zero-dependency stdio MCP (Model Context Protocol) server for csbundle.

Connects Claude Code, Codex, Cursor, or Antigravity directly to local PHI/CDE
screening, REDCap dictionary conversion, cs-bundle.v1 packaging, Crossref 5.3.1
XML generation, and NIH RPPR Section C.5.c reporting.
"""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

from . import __version__
from .packer import BundlePolicyError, build_bundle, build_citation_cff, build_crossref_xml
from .phi_cde import inspect_csv_text, inspect_path
from .redcap import parse_redcap_dictionary
from .rppr import format_rppr_c5c_block, lookup_nih_grant

TOOLS = [
    {
        "name": "check_csv_phi_cde",
        "description": "Screen a local CSV file or CSV text for HIPAA Safe Harbor PHI indicators and map columns to NIH CDE / OMOP / ARRIVE standards.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Local path to a CSV/TSV file or directory"},
                "csv_text": {"type": "string", "description": "Raw CSV text if no path is provided"},
                "file_name": {"type": "string", "default": "dataset.csv"},
            },
        },
    },
    {
        "name": "convert_redcap_dictionary",
        "description": "Parse a REDCap Data Dictionary CSV (metadata only, zero patient rows) into a HIPAA-safe restricted metadata-only cs-bundle.v1 manifest and Crossref 5.3.1 XML.",
        "inputSchema": {
            "type": "object",
            "required": ["title", "creators"],
            "properties": {
                "path": {"type": "string", "description": "Path to REDCap Data Dictionary CSV"},
                "csv_text": {"type": "string", "description": "Raw REDCap Data Dictionary CSV text"},
                "title": {"type": "string"},
                "creators": {"type": "array", "items": {"type": "string"}},
                "grant_number": {"type": "string"},
                "access_instructions": {"type": "string"},
            },
        },
    },
    {
        "name": "pack_research_bundle",
        "description": "Build a cs-bundle.v1 manifest, CITATION.cff, and Crossref 5.3.1 dataset XML with PHI and commercial license walls enforced.",
        "inputSchema": {
            "type": "object",
            "required": ["title", "creators"],
            "properties": {
                "title": {"type": "string"},
                "creators": {"type": "array", "items": {"type": "string"}},
                "resource_kind": {"type": "string", "enum": ["dataset", "software", "metadata_only", "negative_result"], "default": "dataset"},
                "access_mode": {"type": "string", "enum": ["open", "metadata_only_external_access"], "default": "open"},
                "license": {"type": "string", "default": "CC-BY-4.0"},
                "grant_number": {"type": "string"},
                "git_repo_url": {"type": "string"},
                "data_path": {"type": "string", "description": "Optional local CSV file or directory to screen first"},
            },
        },
    },
    {
        "name": "build_rppr_c5c_report",
        "description": "Look up an NIH award in public NIH RePORTER v2 and format an eRA Commons RPPR Section C.5.c report block.",
        "inputSchema": {
            "type": "object",
            "required": ["grant_number"],
            "properties": {
                "grant_number": {"type": "string"},
                "doi": {"type": "string", "description": "Optional persistent DOI or accession already minted"},
                "offline": {"type": "boolean", "default": False},
            },
        },
    },
]


def dispatch_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "check_csv_phi_cde":
        if args.get("path"):
            results = [r.to_dict() for r in inspect_path(pathlib.Path(args["path"]))]
            return {"files": results}
        text = args.get("csv_text", "")
        return inspect_csv_text(args.get("file_name", "dataset.csv"), text).to_dict()

    if name == "convert_redcap_dictionary":
        if args.get("path"):
            p = pathlib.Path(args["path"])
            summary = parse_redcap_dictionary(p.name, p.read_text(encoding="utf-8", errors="replace"))
        else:
            summary = parse_redcap_dictionary("redcap_dictionary.csv", args.get("csv_text", ""))
        creators = [{"name": n, "orcid": None} for n in args["creators"]]
        bundle = build_bundle(
            title=args["title"],
            creators=creators,
            resource_kind="metadata_only",
            access_mode="metadata_only_external_access",
            license_id="credentialed_dua",
            grant_number=args.get("grant_number"),
            external_access_instructions=args.get("access_instructions")
            or f"REDCap codebook ({summary.variable_count} variables across {len(summary.form_names)} forms). Request row-level access via institutional IRB/DUA.",
        )
        return {
            "redcap": summary.to_dict(),
            "bundle": bundle,
            "crossrefXml": build_crossref_xml(bundle),
        }

    if name == "pack_research_bundle":
        audits = inspect_path(pathlib.Path(args["data_path"])) if args.get("data_path") else []
        creators = [{"name": n, "orcid": None} for n in args["creators"]]
        bundle = build_bundle(
            title=args["title"],
            creators=creators,
            resource_kind=args.get("resource_kind", "dataset"),
            access_mode=args.get("access_mode", "open"),
            license_id=args.get("license", "CC-BY-4.0"),
            grant_number=args.get("grant_number"),
            git_repo_url=args.get("git_repo_url"),
            audits=audits,
        )
        return {
            "bundle": bundle,
            "citationCff": build_citation_cff(bundle),
            "crossrefXml": build_crossref_xml(bundle),
        }

    if name == "build_rppr_c5c_report":
        grant = str(args["grant_number"]).strip()
        info = {"found": False, "grantNumber": grant, "projectTitle": ""}
        if not args.get("offline"):
            try:
                info = lookup_nih_grant(grant)
            except Exception as exc:
                info["lookupError"] = str(exc)
        doi = args.get("doi", "")
        report = format_rppr_c5c_block(
            grant_number=info.get("grantNumber", grant),
            project_title=info.get("projectTitle", ""),
            outputs=[
                {
                    "dataType": "Primary study dataset and analysis bundle",
                    "generated": True,
                    "shared": bool(doi),
                    "repository": "ConductScience Data",
                    "identifiers": doi or "Pending",
                    "status": "Shared for use by others" if doi else "Being prepared for repository submission",
                }
            ],
        )
        return {"award": info, "rpprSectionC5c": report}

    raise ValueError(f"Unknown tool: {name}")


def handle_rpc(message: dict[str, Any]) -> dict[str, Any] | None:
    req_id = message.get("id")
    method = message.get("method", "")
    params = message.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "conductscience-open-research-bundle", "version": __version__},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        try:
            output = dispatch_tool(tool_name, arguments)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(output, indent=2)}],
                    "isError": False,
                },
            }
        except (BundlePolicyError, ValueError, FileNotFoundError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> None:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            continue
        reply = handle_rpc(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
