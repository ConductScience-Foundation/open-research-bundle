from __future__ import annotations

import json
import pathlib
from datetime import datetime, timezone

import pytest

from csbundle.conductid import compute_ga4gh_sq_digest, is_canonical_cid, mint_cid, parse_cid
from csbundle.packer import BundlePolicyError, build_bundle

SCHEMA_PATH = pathlib.Path(__file__).resolve().parent.parent / "contracts" / "cs-bundle-1.0.0.schema.json"


def test_bundle_mints_deterministic_bundle_cid():
    fixed_now = datetime(2026, 12, 27, 2, 0, 0, tzinfo=timezone.utc)
    b1 = build_bundle(
        title="Excavation Trench 4 Ceramics",
        creators=[{"name": "Jane Doe", "orcid": "0000-0002-1825-0097"}],
        now=fixed_now,
    )
    b2 = build_bundle(
        title="Excavation Trench 4 Ceramics",
        creators=[{"name": "Jane Doe", "orcid": "0000-0002-1825-0097"}],
        now=fixed_now,
    )
    assert is_canonical_cid(b1["bundleCid"])
    assert parse_cid(b1["bundleCid"]).kind == "obj"
    assert b1["bundleCid"] == b2["bundleCid"]


def test_bundle_preserves_extended_identifiers_and_entities():
    fixed_now = datetime(2026, 12, 27, 2, 0, 0, tzinfo=timezone.utc)
    mat_cid = mint_cid("mat", bytes.fromhex("11" * 15))
    parent_cid = mint_cid("mat", bytes.fromhex("22" * 15))
    sq = compute_ga4gh_sq_digest("ACGTACGTACGT")

    bundle = build_bundle(
        title="Core Sample Assay",
        creators=[{"name": "Alex Rivera", "orcid": None}],
        igsn="10.60510/cs-core-004",
        pid_inst="21.T11998/0000-001A-3905-F",
        ga4gh_sq=sq,
        entities=[
            {
                "cid": mat_cid,
                "kind": "mat",
                "aliases": ["igsn:10.60510/cs-core-004"],
                "lineage": [{"relation": "SUBSAMPLE_OF", "targetCid": parent_cid}],
            }
        ],
        now=fixed_now,
    )
    assert bundle["identifiers"]["igsn"] == "10.60510/cs-core-004"
    assert bundle["identifiers"]["pidInst"] == "21.T11998/0000-001A-3905-F"
    assert bundle["identifiers"]["ga4ghSq"] == sq
    assert len(bundle["entities"]) == 1
    assert bundle["entities"][0]["cid"] == mat_cid
    assert bundle["entities"][0]["lineage"][0]["relation"] == "SUBSAMPLE_OF"


def test_bundle_rejects_invalid_bundle_cid_and_entity_cid():
    fixed_now = datetime(2026, 12, 27, 2, 0, 0, tzinfo=timezone.utc)
    with pytest.raises(BundlePolicyError, match="bundle_cid"):
        build_bundle(
            title="Bad CID Bundle",
            creators=[{"name": "Jane Doe", "orcid": None}],
            bundle_cid="cid:obj:00000000000000000000000000",
            now=fixed_now,
        )

    with pytest.raises(BundlePolicyError, match="entity ConductID"):
        build_bundle(
            title="Bad Entity Bundle",
            creators=[{"name": "Jane Doe", "orcid": None}],
            entities=[{"cid": "cid:mat:not-valid", "kind": "mat"}],
            now=fixed_now,
        )


def test_schema_declares_conductid_and_crosswalk_fields():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    props = schema["properties"]
    assert "bundleCid" in props
    assert "entities" in props
    id_props = props["identifiers"]["properties"]
    assert {"igsn", "pidInst", "ga4ghSq"} <= set(id_props)
