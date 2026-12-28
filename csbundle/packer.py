from __future__ import annotations

import hashlib
import json
import pathlib
import re
from datetime import datetime, timezone
from typing import Iterable

from . import SCHEMA_VERSION
from .conductid import derive_deterministic_entity_cid, parse_cid
from .phi_cde import CsvAuditResult

CS_DOI_PREFIX = "10.55157"

PERMISSIVE_COMMERCIAL_LICENSES = frozenset({
    "CC0-1.0",
    "CC-BY-4.0",
    "MIT",
    "Apache-2.0",
    "BSD-3-Clause",
})

SPDX_LICENSE_URLS = {
    "CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "CC-BY-4.0": "https://creativecommons.org/licenses/by/4.0/",
    "MIT": "https://opensource.org/licenses/MIT",
    "Apache-2.0": "https://www.apache.org/licenses/LICENSE-2.0",
    "BSD-3-Clause": "https://opensource.org/licenses/BSD-3-Clause",
}


class BundlePolicyError(ValueError):
    """Raised when a bundle violates the PHI or schema policy."""


def escape_xml(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:36]
    return s or "research-record"


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_bundle(
    *,
    title: str,
    creators: list[dict[str, str | None]],
    resource_kind: str = "dataset",
    access_mode: str = "open",
    license_id: str = "CC-BY-4.0",
    grant_number: str | None = None,
    funder_name: str = "National Institutes of Health (NIH)",
    git_repo_url: str | None = None,
    git_commit_sha: str | None = None,
    swhid: str | None = None,
    igsn: str | None = None,
    pid_inst: str | None = None,
    ga4gh_sq: str | None = None,
    bundle_cid: str | None = None,
    entities: list[dict] | None = None,
    external_access_instructions: str | None = None,
    audits: Iterable[CsvAuditResult] = (),
    is_negative_or_null: bool = False,
    now: datetime | None = None,
) -> dict:
    """Build a canonical cs-bundle.v1 manifest with deterministic SHA-256 fingerprint and DOI candidate."""
    ts = now or datetime.now(timezone.utc)
    audit_list = list(audits)
    phi_cols = sorted({f.column for a in audit_list for f in a.phi_flags})

    if access_mode == "open" and phi_cols:
        raise BundlePolicyError(
            f"Open bundle blocked because potential PHI columns were flagged ({', '.join(phi_cols)}). "
            "Remove patient identifiers or use --access-mode metadata_only_external_access."
        )

    matched_cols = sum(len(a.cde_matches) for a in audit_list)
    total_cols = sum(a.column_count for a in audit_list)
    avg_share = round(sum(a.share_score_preview for a in audit_list) / len(audit_list)) if audit_list else None
    commercial_eligible = access_mode == "open" and license_id in PERMISSIVE_COMMERCIAL_LICENSES

    funding = [{"funderName": funder_name, "awardNumber": grant_number}] if grant_number else []
    canonical_core = json.dumps(
        {
            "schemaVersion": SCHEMA_VERSION,
            "resourceKind": resource_kind,
            "title": title,
            "creators": creators,
            "funding": funding,
            "accessMode": access_mode,
            "license": license_id,
            "gitRepoUrl": git_repo_url,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical_core.encode("utf-8")).hexdigest()
    slug = slugify(title)
    doi = f"{CS_DOI_PREFIX}/csd.{slug}.{ts.year}.{digest[:6]}"
    landing_url = f"https://conductscience.org/data/records/{slug}-{digest[:6]}"

    if bundle_cid is not None:
        parsed_cid = parse_cid(bundle_cid)
        if not parsed_cid.ok or parsed_cid.kind != "obj" or not parsed_cid.curie:
            raise BundlePolicyError(f"Invalid bundle_cid (expected valid cid:obj: ConductID): {bundle_cid}")
        resolved_bundle_cid = parsed_cid.curie
    else:
        resolved_bundle_cid = derive_deterministic_entity_cid("obj", "cs-bundle.v1", f"sha256:{digest}")

    identifiers: dict[str, str | None] = {
        "conceptDoi": doi,
        "versionDoi": doi,
        "doiAuthority": "crossref-10.55157",
        "landingUrl": landing_url,
        "gitRepoUrl": git_repo_url,
        "gitCommitSha": git_commit_sha,
        "swhid": swhid,
    }
    if igsn is not None:
        identifiers["igsn"] = igsn
    if pid_inst is not None:
        identifiers["pidInst"] = pid_inst
    if ga4gh_sq is not None:
        identifiers["ga4ghSq"] = ga4gh_sq

    manifest: dict = {
        "schemaVersion": SCHEMA_VERSION,
        "bundleId": f"{slug}-{digest[:6]}",
        "bundleCid": resolved_bundle_cid,
        "resourceKind": resource_kind,
        "title": title,
        "isNegativeOrNullResult": is_negative_or_null or resource_kind == "negative_result",
        "identifiers": identifiers,
        "creators": creators,
        "funding": funding,
        "accessMode": access_mode,
        "externalAccessInstructions": (
            external_access_instructions or "Request access via institutional DUA or IRB."
            if access_mode == "metadata_only_external_access"
            else None
        ),
        "license": license_id,
        "commercialFeedEligible": commercial_eligible,
        "cdeCrosswalk": {
            "packs": ["NIH CDE Core", "OMOP", "ARRIVE Essential 10"],
            "matchedColumns": matched_cols,
            "totalColumns": total_cols,
            "phiColumnsFlagged": phi_cols,
        },
        "verification": {
            "tier": "tier_0_static",
            "bundleFingerprint": f"sha256:{digest}",
            "shareScorePreview": avg_share,
        },
        "createdAt": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if entities is not None:
        validated_entities: list[dict] = []
        for entry in entities:
            parsed_e = parse_cid(str(entry.get("cid", "")))
            if not parsed_e.ok or not parsed_e.curie:
                raise BundlePolicyError(f"Invalid entity ConductID: {entry.get('cid')}")
            validated_entities.append({
                "cid": parsed_e.curie,
                "kind": entry.get("kind") or parsed_e.kind,
                **({"aliases": list(entry["aliases"])} if "aliases" in entry and entry["aliases"] is not None else {}),
                **({"lineage": list(entry["lineage"])} if "lineage" in entry and entry["lineage"] is not None else {}),
            })
        manifest["entities"] = validated_entities
    return manifest


def build_citation_cff(bundle: dict, version: str = "1.0.0") -> str:
    lines = [
        "cff-version: 1.2.0",
        'message: "If you use this dataset or software, please cite it using these metadata."',
        f'title: "{bundle["title"].replace(chr(34), chr(39))}"',
        f'version: "{version}"',
        f'date-released: "{bundle["createdAt"][:10]}"',
        f'license: "{bundle["license"]}"',
    ]
    doi = bundle.get("identifiers", {}).get("versionDoi")
    if doi:
        lines.append(f'doi: "{doi}"')
    repo = bundle.get("identifiers", {}).get("gitRepoUrl")
    if repo:
        lines.append(f'repository-code: "{repo}"')
    sha = bundle.get("identifiers", {}).get("gitCommitSha")
    if sha:
        lines.append(f'commit: "{sha}"')
    lines.append("authors:")
    for creator in bundle.get("creators", []):
        full = str(creator.get("name", "Research Author")).strip()
        tokens = full.split()
        family = tokens[-1] if len(tokens) > 1 else full
        given = " ".join(tokens[:-1]) if len(tokens) > 1 else ""
        lines.append(f'  - family-names: "{family}"')
        if given:
            lines.append(f'    given-names: "{given}"')
        orcid = creator.get("orcid")
        if orcid:
            clean = re.sub(r"^https?://orcid\.org/", "", str(orcid).strip())
            lines.append(f'    orcid: "https://orcid.org/{clean}"')
    return "\n".join(lines) + "\n"


def _orcid_url(raw: object) -> str:
    clean = re.sub(r"^https?://orcid\.org/", "", str(raw).strip())
    return f"https://orcid.org/{clean}"


def build_codemeta_json(bundle: dict, version: str = "1.0.0") -> dict:
    ident = bundle.get("identifiers", {})
    lic = bundle.get("license", "")
    return {
        "@context": "https://doi.org/10.5063/schema/codemeta-2.0",
        "@type": "SoftwareSourceCode" if bundle.get("resourceKind") == "software" else "Dataset",
        "name": bundle["title"],
        "version": version,
        "datePublished": bundle["createdAt"][:10],
        "identifier": ident.get("versionDoi"),
        "codeRepository": ident.get("gitRepoUrl"),
        "license": SPDX_LICENSE_URLS.get(lic),
        "funding": [f.get("awardNumber") for f in bundle.get("funding", []) if f.get("awardNumber")],
        "author": [
            {
                "@type": "Person",
                "name": c["name"],
                **({"@id": _orcid_url(c["orcid"])} if c.get("orcid") else {}),
            }
            for c in bundle.get("creators", [])
        ],
    }


def build_croissant_json(bundle: dict) -> dict:
    ident = bundle.get("identifiers", {})
    lic = bundle.get("license", "")
    return {
        "@context": {
            "@language": "en",
            "@vocab": "https://schema.org/",
            "cr": "http://mlcommons.org/croissant/",
            "conformsTo": "http://purl.org/dc/terms/conformsTo",
        },
        "@type": "Dataset",
        "conformsTo": "http://mlcommons.org/croissant/1.0",
        "name": bundle["title"],
        "identifier": ident.get("versionDoi"),
        "url": ident.get("landingUrl"),
        "license": SPDX_LICENSE_URLS.get(lic, lic),
        "datePublished": bundle["createdAt"][:10],
        "creator": [{"@type": "Person", "name": c["name"]} for c in bundle.get("creators", [])],
    }


def build_crossref_xml(bundle: dict, now: datetime | None = None) -> str:
    """Emit valid Crossref 5.3.1 <doi_batch> XML for ConductScience Data 10.55157."""
    ts = now or datetime.now(timezone.utc)
    year = f"{ts.year:04d}"
    month = f"{ts.month:02d}"
    day = f"{ts.day:02d}"
    batch_ts = ts.strftime("%Y%m%d%H%M%S")
    ident = bundle.get("identifiers", {})
    doi = ident.get("versionDoi") or f"{CS_DOI_PREFIX}/csd.{bundle['bundleId']}"
    landing_url = ident.get("landingUrl") or f"https://conductscience.org/data/records/{bundle['bundleId']}"
    fp = bundle.get("verification", {}).get("bundleFingerprint", "sha256:000000000000").split(":")[-1][:12]

    contributors_lines: list[str] = []
    for idx, creator in enumerate(bundle.get("creators", [])):
        seq = "first" if idx == 0 else "additional"
        parts = str(creator.get("name", "Research Author")).strip().split()
        surname = parts[-1] if len(parts) > 1 else parts[0]
        given = " ".join(parts[:-1]) if len(parts) > 1 else ""
        contributors_lines.append(f'          <person_name sequence="{seq}" contributor_role="author">')
        if given:
            contributors_lines.append(f"            <given_name>{escape_xml(given)}</given_name>")
        contributors_lines.append(f"            <surname>{escape_xml(surname)}</surname>")
        if creator.get("orcid"):
            clean = re.sub(r"^https?://orcid\.org/", "", str(creator["orcid"]).strip())
            contributors_lines.append(f"            <ORCID>https://orcid.org/{escape_xml(clean)}</ORCID>")
        contributors_lines.append("          </person_name>")

    optional_blocks: list[str] = []
    funding = bundle.get("funding", [])
    if funding:
        f_lines = ['        <fr:program name="fundref">']
        for item in funding:
            f_lines.append('          <fr:assertion name="fundgroup">')
            f_lines.append(f'            <fr:assertion name="funder_name">{escape_xml(item["funderName"])}</fr:assertion>')
            f_lines.append(f'            <fr:assertion name="award_number">{escape_xml(item["awardNumber"])}</fr:assertion>')
            f_lines.append("          </fr:assertion>")
        f_lines.append("        </fr:program>")
        optional_blocks.append("\n".join(f_lines))

    lic_url = SPDX_LICENSE_URLS.get(bundle.get("license", ""))
    if lic_url:
        optional_blocks.append(
            "\n".join([
                '        <ai:program name="AccessIndicators">',
                f'          <ai:license_ref applies_to="vor">{escape_xml(lic_url)}</ai:license_ref>',
                "        </ai:program>",
            ])
        )

    if ident.get("gitRepoUrl"):
        optional_blocks.append(
            "\n".join([
                '        <rel:program name="relations">',
                "          <rel:related_item>",
                f'            <rel:inter_work_relation relationship-type="isSupplementedBy" identifier-type="uri">{escape_xml(ident["gitRepoUrl"])}</rel:inter_work_relation>',
                "          </rel:related_item>",
                "        </rel:program>",
            ])
        )

    desc = f"ConductScience Data cs-bundle.v1 ({bundle['resourceKind']}). "
    if bundle.get("accessMode") == "metadata_only_external_access":
        desc += f"Controlled access metadata-only record. {bundle.get('externalAccessInstructions') or ''}".strip()
    else:
        desc += f"Open scientific record ({bundle['license']})."

    dataset_type = "collection" if bundle.get("resourceKind") == "software" else "record"

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<doi_batch xmlns="http://www.crossref.org/schema/5.3.1"',
        '  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
        '  xmlns:fr="http://www.crossref.org/fundref.xsd"',
        '  xmlns:ai="http://www.crossref.org/AccessIndicators.xsd"',
        '  xmlns:rel="http://www.crossref.org/relations.xsd"',
        '  version="5.3.1"',
        '  xsi:schemaLocation="http://www.crossref.org/schema/5.3.1 https://www.crossref.org/schemas/crossref5.3.1.xsd">',
        "  <head>",
        f"    <doi_batch_id>cs-bundle-{escape_xml(fp)}</doi_batch_id>",
        f"    <timestamp>{batch_ts}</timestamp>",
        "    <depositor>",
        "      <depositor_name>ConductScience Data</depositor_name>",
        "      <email_address>research@conductscience.com</email_address>",
        "    </depositor>",
        "    <registrant>ConductScience Inc.</registrant>",
        "  </head>",
        "  <body>",
        "    <database>",
        '      <database_metadata language="en">',
        "        <titles>",
        "          <title>ConductScience Data Repository</title>",
        "        </titles>",
        "        <institution>",
        "          <institution_name>ConductScience Inc.</institution_name>",
        "        </institution>",
        "        <doi_data>",
        f"          <doi>{CS_DOI_PREFIX}/csd</doi>",
        "          <resource>https://conductscience.org/data</resource>",
        "        </doi_data>",
        "      </database_metadata>",
        f'      <dataset dataset_type="{dataset_type}">',
        "        <contributors>",
        "\n".join(contributors_lines),
        "        </contributors>",
        "        <titles>",
        f"          <title>{escape_xml(bundle['title'])}</title>",
        "        </titles>",
        "        <database_date>",
        "          <publication_date>",
        f"            <month>{month}</month>",
        f"            <day>{day}</day>",
        f"            <year>{year}</year>",
        "          </publication_date>",
        "        </database_date>",
        f'        <description language="en">{escape_xml(desc)}</description>',
        *optional_blocks,
        "        <doi_data>",
        f"          <doi>{escape_xml(doi)}</doi>",
        f"          <resource>{escape_xml(landing_url)}</resource>",
        "        </doi_data>",
        "      </dataset>",
        "    </database>",
        "  </body>",
        "</doi_batch>",
    ]
    return "\n".join(lines) + "\n"
