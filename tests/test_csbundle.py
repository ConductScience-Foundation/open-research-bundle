from __future__ import annotations

import json
import pathlib
from datetime import datetime, timezone

import pytest

from csbundle.cli import main as cli_main
from csbundle.mcp_server import handle_rpc
from csbundle.packer import BundlePolicyError, build_bundle, build_citation_cff, build_crossref_xml
from csbundle.phi_cde import inspect_csv_text
from csbundle.redcap import parse_redcap_dictionary
from csbundle.rppr import format_rppr_c5c_block

EXAMPLES = pathlib.Path(__file__).resolve().parent.parent / "examples"


def test_phi_and_cde_clean_preclinical_csv():
    text = (EXAMPLES / "preclinical_maze.csv").read_text(encoding="utf-8")
    res = inspect_csv_text("preclinical_maze.csv", text)
    assert res.row_count == 4
    assert res.column_count == 8
    assert res.phi_flags == []
    matched_cols = {m.column for m in res.cde_matches}
    assert {"age_weeks", "sex", "strain", "treatment_arm", "mwm_escape_latency", "ymaze_alternation", "epm_open_arm_pct"} <= matched_cols
    assert res.share_score_preview >= 85


def test_phi_detects_headers_and_cell_values():
    csv_text = "subject_id,mrn,notes\nS1,998877,contact researcher@example.org\nS2,112233,ssn 123-45-6789\n"
    res = inspect_csv_text("clinical_bad.csv", csv_text)
    flagged = {f.column for f in res.phi_flags}
    assert "mrn" in flagged
    assert "notes" in flagged


def test_redcap_dictionary_parses_metadata_only():
    text = (EXAMPLES / "redcap_dictionary.csv").read_text(encoding="utf-8")
    summary = parse_redcap_dictionary("redcap_dictionary.csv", text)
    assert summary.variable_count == 9
    assert summary.form_names == ["demographics", "labs", "vitals", "outcomes", "diagnoses"]
    assert "mrn" in summary.identifier_variables
    assert "dob" in summary.identifier_variables
    assert summary.cde_mapped_count >= 5


def test_pack_blocks_open_phi_and_allows_metadata_only():
    fixed_now = datetime(2026, 12, 14, 15, 0, 0, tzinfo=timezone.utc)
    bad_audit = inspect_csv_text("bad.csv", "mrn,age_years\n1001,55\n")
    with pytest.raises(BundlePolicyError):
        build_bundle(
            title="Clinical Cohort",
            creators=[{"name": "Jane Doe", "orcid": None}],
            access_mode="open",
            audits=[bad_audit],
            now=fixed_now,
        )

    restricted = build_bundle(
        title="Clinical Cohort <v1> & Dictionary",
        creators=[{"name": "Jane Doe", "orcid": "0000-0002-1825-0097"}],
        resource_kind="metadata_only",
        access_mode="metadata_only_external_access",
        license_id="credentialed_dua",
        grant_number="R01CA245123",
        audits=[bad_audit],
        now=fixed_now,
    )
    assert restricted["commercialFeedEligible"] is False
    assert restricted["identifiers"]["versionDoi"].startswith("10.55157/csd.")
    xml = build_crossref_xml(restricted, now=fixed_now)
    assert "http://www.crossref.org/schema/5.3.1" in xml
    assert "&lt;v1&gt; &amp; Dictionary" in xml
    assert "R01CA245123" in xml
    assert "https://orcid.org/0000-0002-1825-0097" in xml

    cff = build_citation_cff(restricted)
    assert "cff-version: 1.2.0" in cff
    assert 'family-names: "Doe"' in cff


def test_cli_pack_and_redcap_end_to_end(tmp_path: pathlib.Path):
    pack_dir = tmp_path / "pack"
    rc = cli_main([
        "pack",
        str(EXAMPLES / "preclinical_maze.csv"),
        "--title",
        "Preclinical Maze Cohort",
        "--creators",
        "Jane Doe, John Smith",
        "--grant",
        "R01MH123456",
        "--out-dir",
        str(pack_dir),
    ])
    assert rc == 0
    assert (pack_dir / "cs-bundle.v1.json").exists()
    assert (pack_dir / "CITATION.cff").exists()
    assert (pack_dir / "codemeta.json").exists()
    assert (pack_dir / "croissant.json").exists()
    assert (pack_dir / "crossref-5.3.1.xml").exists()
    assert (pack_dir / "CHECKSUMS.sha256").exists()

    redcap_dir = tmp_path / "redcap"
    rc2 = cli_main([
        "redcap",
        str(EXAMPLES / "redcap_dictionary.csv"),
        "--title",
        "Cardiology EHR Codebook",
        "--creators",
        "Jane Doe",
        "--out-dir",
        str(redcap_dir),
    ])
    assert rc2 == 0
    bundle = json.loads((redcap_dir / "cs-bundle.v1.json").read_text(encoding="utf-8"))
    assert bundle["accessMode"] == "metadata_only_external_access"


def test_rppr_block_and_mcp_server():
    block = format_rppr_c5c_block(
        grant_number="R01MH123456",
        project_title="Preclinical Maze Study",
        outputs=[{"dataType": "Trial CSV", "generated": True, "shared": True, "identifiers": "10.55157/csd.example.2026.abc123"}],
        prepared_date="2026-12-14",
    )
    assert "eRA COMMONS RPPR SECTION C.5.c" in block
    assert "10.55157/csd.example.2026.abc123" in block

    init = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init is not None and init["result"]["serverInfo"]["name"] == "conductscience-open-research-bundle"

    tools = handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert tools is not None and len(tools["result"]["tools"]) == 4

    call = handle_rpc({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "check_csv_phi_cde",
            "arguments": {"path": str(EXAMPLES / "preclinical_maze.csv")},
        },
    })
    assert call is not None and call["result"]["isError"] is False
    parsed = json.loads(call["result"]["content"][0]["text"])
    assert parsed["files"][0]["phiFlags"] == []
