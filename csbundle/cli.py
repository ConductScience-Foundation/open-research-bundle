from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

from . import __version__
from .packer import (
    BundlePolicyError,
    build_bundle,
    build_citation_cff,
    build_codemeta_json,
    build_croissant_json,
    build_crossref_xml,
    sha256_file,
)
from .phi_cde import inspect_path
from .redcap import parse_redcap_file
from .rppr import format_rppr_c5c_block, lookup_nih_grant

DEFAULT_DEPOSIT_ENDPOINT = "https://conductscience.org/api/dms/bundle-deposit"


def _parse_creators(raw: str, orcid: str | None = None) -> list[dict[str, str | None]]:
    names = [n.strip() for n in raw.split(",") if n.strip()] or ["Research Author"]
    return [{"name": name, "orcid": orcid if idx == 0 else None} for idx, name in enumerate(names)]


def cmd_check(args: argparse.Namespace) -> int:
    results = inspect_path(pathlib.Path(args.path))
    payload = {"files": [r.to_dict() for r in results]}
    phi_total = sum(len(r.phi_flags) for r in results)

    if args.json_out:
        pathlib.Path(args.json_out).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    md_lines = [
        "# Open Research Bundle: Pre-Deposit PHI and CDE Check",
        "",
        "| File | Rows | Columns | Matched CDEs | PHI Flags | SHARE Preview |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in results:
        md_lines.append(
            f"| `{r.file_name}` | {r.row_count} | {r.column_count} | {len(r.cde_matches)} | {len(r.phi_flags)} | {r.share_score_preview}/100 |"
        )
    if phi_total > 0:
        md_lines.extend(["", "## Potential PHI Flags", ""])
        for r in results:
            for f in r.phi_flags:
                md_lines.append(f"- `{r.file_name}` -> `{f.column}` ({f.scope}): {f.reason}")
    md_text = "\n".join(md_lines) + "\n"

    if args.markdown_out:
        pathlib.Path(args.markdown_out).write_text(md_text, encoding="utf-8")

    print(json.dumps(payload, indent=2) if args.format == "json" else md_text)
    if args.strict_phi and phi_total > 0:
        return 2
    return 0


def cmd_redcap(args: argparse.Namespace) -> int:
    summary = parse_redcap_file(pathlib.Path(args.dictionary))
    creators = _parse_creators(args.creators, args.orcid)
    bundle = build_bundle(
        title=args.title,
        creators=creators,
        resource_kind="metadata_only",
        access_mode="metadata_only_external_access",
        license_id="credentialed_dua",
        grant_number=args.grant,
        external_access_instructions=args.access_instructions
        or f"REDCap codebook ({summary.variable_count} variables across {len(summary.form_names)} forms). Request row-level data through institutional IRB and DUA review.",
    )
    xml = build_crossref_xml(bundle)

    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "cs-bundle.v1.json").write_text(json.dumps(bundle, indent=2) + "\n", encoding="utf-8")
    (out_dir / "redcap-summary.json").write_text(json.dumps(summary.to_dict(), indent=2) + "\n", encoding="utf-8")
    (out_dir / "crossref-5.3.1.xml").write_text(xml, encoding="utf-8")
    print(f"Wrote HIPAA-safe metadata-only bundle ({summary.variable_count} variables, {len(summary.identifier_variables)} identifier fields excluded from rows) to {out_dir}")
    print(f"DOI candidate: {bundle['identifiers']['versionDoi']}")
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    target = pathlib.Path(args.path)
    audits = inspect_path(target)
    creators = _parse_creators(args.creators, args.orcid)
    try:
        bundle = build_bundle(
            title=args.title,
            creators=creators,
            resource_kind=args.kind,
            access_mode=args.access_mode,
            license_id=args.license,
            grant_number=args.grant,
            git_repo_url=args.repo_url,
            git_commit_sha=args.commit_sha,
            swhid=args.swhid,
            external_access_instructions=args.access_instructions,
            audits=audits,
        )
    except BundlePolicyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "cs-bundle.v1.json").write_text(json.dumps(bundle, indent=2) + "\n", encoding="utf-8")
    (out_dir / "CITATION.cff").write_text(build_citation_cff(bundle, version=args.release_version), encoding="utf-8")
    (out_dir / "codemeta.json").write_text(
        json.dumps(build_codemeta_json(bundle, version=args.release_version), indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "croissant.json").write_text(json.dumps(build_croissant_json(bundle), indent=2) + "\n", encoding="utf-8")
    (out_dir / "crossref-5.3.1.xml").write_text(build_crossref_xml(bundle), encoding="utf-8")

    # Emit SHA-256 checksums for input files.
    checksum_lines: list[str] = []
    files_to_hash = [target] if target.is_file() else sorted(p for p in target.rglob("*") if p.is_file() and out_dir not in p.parents)
    for f in files_to_hash:
        rel = f.name if target.is_file() else str(f.relative_to(target)).replace("\\", "/")
        checksum_lines.append(f"{sha256_file(f)}  {rel}")
    (out_dir / "CHECKSUMS.sha256").write_text("\n".join(checksum_lines) + ("\n" if checksum_lines else ""), encoding="utf-8")

    print(f"Packed cs-bundle.v1 into {out_dir}")
    print(f"DOI candidate: {bundle['identifiers']['versionDoi']}")
    print(f"Fingerprint:   {bundle['verification']['bundleFingerprint']}")
    return 0


def cmd_rppr(args: argparse.Namespace) -> int:
    info = {"found": False, "grantNumber": args.grant, "projectTitle": args.title or ""}
    if not args.offline:
        try:
            info = lookup_nih_grant(args.grant)
        except Exception as exc:
            print(f"Warning: NIH RePORTER lookup failed ({exc}); generating offline template.", file=sys.stderr)
    block = format_rppr_c5c_block(
        grant_number=info.get("grantNumber") or args.grant,
        project_title=args.title or info.get("projectTitle") or "",
        outputs=[
            {
                "dataType": args.data_type,
                "generated": True,
                "shared": bool(args.doi),
                "repository": args.repository,
                "identifiers": args.doi or "Pending",
                "status": "Shared for use by others" if args.doi else "Being prepared for repository submission",
            }
        ],
    )
    if args.out:
        pathlib.Path(args.out).write_text(block, encoding="utf-8")
    print(block)
    return 0


def cmd_deposit(args: argparse.Namespace) -> int:
    bundle = json.loads(pathlib.Path(args.bundle).read_text(encoding="utf-8"))
    endpoint = args.endpoint or DEFAULT_DEPOSIT_ENDPOINT
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    token = os.environ.get("CONDUCTSCIENCE_API_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    body = json.dumps({"bundle": bundle, "submitLive": bool(args.live)}).encode("utf-8")
    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            print(json.dumps(data, indent=2))
            return 0
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        print(f"HTTP {exc.code}: {err_body}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="csbundle",
        description="ConductScience Foundation Open Research Bundle CLI (PHI/CDE check, REDCap metadata-only DOI, cs-bundle.v1 packer, RPPR C.5.c, Crossref 5.3.1).",
    )
    parser.add_argument("--version", action="version", version=f"csbundle {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Screen CSV/TSV files locally for PHI and NIH CDEs")
    p_check.add_argument("path", help="CSV/TSV file or directory")
    p_check.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p_check.add_argument("--json-out", help="Write JSON audit report to file")
    p_check.add_argument("--markdown-out", help="Write Markdown audit report to file")
    p_check.add_argument("--strict-phi", action="store_true", help="Exit with code 2 if potential PHI is detected")
    p_check.set_defaults(func=cmd_check)

    p_redcap = sub.add_parser("redcap", help="Convert a REDCap Data Dictionary CSV into a HIPAA-safe metadata-only DOI bundle")
    p_redcap.add_argument("dictionary", help="Path to REDCap Data Dictionary CSV (metadata only, zero patient rows)")
    p_redcap.add_argument("--title", required=True, help="Dataset title")
    p_redcap.add_argument("--creators", required=True, help="Comma-separated creator names")
    p_redcap.add_argument("--orcid", help="Lead creator ORCID iD")
    p_redcap.add_argument("--grant", help="NIH Core Project Number (e.g. R01CA245123)")
    p_redcap.add_argument("--access-instructions", help="Public DUA/IRB access instructions")
    p_redcap.add_argument("--out-dir", default="cs-bundle-out", help="Output directory")
    p_redcap.set_defaults(func=cmd_redcap)

    p_pack = sub.add_parser("pack", help="Pack a dataset or software directory into cs-bundle.v1 + CITATION.cff + CodeMeta + Croissant + Crossref 5.3.1 XML")
    p_pack.add_argument("path", help="File or directory to bundle")
    p_pack.add_argument("--title", required=True)
    p_pack.add_argument("--creators", required=True, help="Comma-separated creator names")
    p_pack.add_argument("--orcid", help="Lead creator ORCID iD")
    p_pack.add_argument("--kind", choices=["dataset", "software", "metadata_only", "negative_result"], default="dataset")
    p_pack.add_argument("--access-mode", choices=["open", "metadata_only_external_access"], default="open")
    p_pack.add_argument("--license", default="CC-BY-4.0")
    p_pack.add_argument("--grant", help="NIH award number")
    p_pack.add_argument("--repo-url", help="Companion GitHub/GitLab repository URL")
    p_pack.add_argument("--commit-sha", help="Pinned Git commit SHA")
    p_pack.add_argument("--swhid", help="ISO/IEC 18670:2025 Software Heritage SWHID")
    p_pack.add_argument("--access-instructions", help="Controlled access request instructions")
    p_pack.add_argument("--release-version", default="1.0.0")
    p_pack.add_argument("--out-dir", default="cs-bundle-out")
    p_pack.set_defaults(func=cmd_pack)

    p_rppr = sub.add_parser("rppr", help="Look up an NIH award and generate an eRA Commons RPPR Section C.5.c block")
    p_rppr.add_argument("--grant", required=True, help="NIH Core Project Number")
    p_rppr.add_argument("--title", help="Optional override project title")
    p_rppr.add_argument("--doi", help="Persistent DOI or accession")
    p_rppr.add_argument("--data-type", default="Primary study dataset and analysis scripts")
    p_rppr.add_argument("--repository", default="ConductScience Data")
    p_rppr.add_argument("--offline", action="store_true", help="Skip live NIH RePORTER lookup")
    p_rppr.add_argument("--out", help="Optional output file path")
    p_rppr.set_defaults(func=cmd_rppr)

    p_dep = sub.add_parser("deposit", help="Validate or submit a cs-bundle.v1.json manifest to a ConductScience-compatible endpoint")
    p_dep.add_argument("bundle", help="Path to cs-bundle.v1.json")
    p_dep.add_argument("--endpoint", default=DEFAULT_DEPOSIT_ENDPOINT)
    p_dep.add_argument("--live", action="store_true", help="Request live Crossref 10.55157 registration (requires CONDUCTSCIENCE_API_TOKEN)")
    p_dep.set_defaults(func=cmd_deposit)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
