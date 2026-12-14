<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/ConductScience-Foundation/open-research-bundle/main/assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/ConductScience-Foundation/open-research-bundle/main/assets/banner-light.svg">
    <img alt="Open Research Bundle (cs-bundle.v1), ConductScience Foundation" src="https://raw.githubusercontent.com/ConductScience-Foundation/open-research-bundle/main/assets/banner-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/ConductScience-Foundation/open-research-bundle/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/ConductScience-Foundation/open-research-bundle/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-141345">
  <img alt="Runtime dependencies: 0" src="https://img.shields.io/badge/runtime%20deps-0-0f6b4a">
  <img alt="License: MIT + CC0-1.0" src="https://img.shields.io/badge/license-MIT%20%2B%20CC0--1.0-5b3fd0">
</p>

**Open Research Bundle (`cs-bundle.v1`)** is a zero-dependency open standard and automation toolkit maintained by **ConductScience Foundation** (`https://conductsciencefoundation.org`) for automating 2026 NIH Data Management and Sharing compliance (NOT-OD-26-046 and NOT-OD-26-100), local PHI and Common Data Element screening, REDCap metadata-only DOIs, RPPR Section C.5.c exports, and Crossref 5.3.1 dataset packaging.

Hosted web tools, free persistent DOIs (`10.55157/csd.*`), and 60-day institutional pilots live at https://conductscience.org/dms and https://conductscience.org/data/deposit.

---

## What It Automates

| Workflow | Command / Entry Point | What Happens Locally (Zero Data Uploaded) |
| --- | --- | --- |
| **1. GitHub Releases & CI** | `uses: ConductScience-Foundation/open-research-bundle@v0.1.2` | Blocks open releases if potential PHI is found, maps columns to NIH CDE / OMOP / ARRIVE, writes `cs-bundle.v1.json`, `CITATION.cff`, `codemeta.json`, `croissant.json`, `CHECKSUMS.sha256`, and `crossref-5.3.1.xml`. |
| **2. Research Labs (CLI)** | `csbundle check` / `csbundle pack` | Runs offline in Python 3.10+ with zero external packages at the end of any Python, R, Jupyter, or Snakemake pipeline. |
| **3. Clinical Teams (REDCap)** | `csbundle redcap dictionary.csv` | Reads only the REDCap Data Dictionary CSV (zero patient rows), flags HIPAA identifiers, maps clinical CDEs, and emits a restricted metadata-only DOI bundle + Crossref 5.3.1 XML. |
| **4. Coding Agents (MCP)** | `csbundle-mcp` (`python -m csbundle.mcp_server`) | Standard stdio JSON-RPC MCP server exposing local PHI/CDE checks, REDCap conversion, bundle packing, and NIH RePORTER RPPR Section C.5.c generation to Claude Code, Codex, Cursor, and Antigravity. |

---

## Install (Zero Runtime Dependencies)

```bash
pip install open-research-bundle
```

Or run once without installing using `uvx`:

```bash
uvx --from open-research-bundle csbundle check data/ --strict-phi
```

Or install directly from GitHub:

```bash
pip install git+https://github.com/ConductScience-Foundation/open-research-bundle.git
```

Or run directly from a local checkout:

```bash
git clone https://github.com/ConductScience-Foundation/open-research-bundle.git
cd open-research-bundle
pip install -e .
```

---

## 1. GitHub Action (Automatic on Every Release)

Drop `.github/workflows/research-bundle.yml` into any lab or bioinformatics repository:

```yaml
name: Open Research Bundle

on:
  release:
    types: [published]
  workflow_dispatch:

jobs:
  bundle:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: ConductScience-Foundation/open-research-bundle@v0.1.2
        with:
          path: data/
          title: "Longitudinal Behavioral Assay Dataset"
          creators: "Jane Doe, John Smith"
          orcid: "0000-0002-1825-0097"
          license: "CC-BY-4.0"
          grant: "R01MH123456"
          strict-phi: "true"
      - uses: actions/upload-artifact@v4
        with:
          name: cs-bundle-v1
          path: cs-bundle-out/
```

If any CSV header or sampled cell matches a HIPAA Safe Harbor identifier (`mrn`, `dob`, `ssn`, email addresses) while `access-mode` is `open`, the workflow stops with exit code `2` before any file is packaged or released.

---

## 2. CLI Quick Start

### Screen local CSVs for PHI and NIH Common Data Elements

```bash
csbundle check examples/preclinical_maze.csv --strict-phi
```

### Pack a dataset or software release into `cs-bundle.v1` + Crossref 5.3.1 XML

```bash
csbundle pack examples/preclinical_maze.csv \
  --title "Preclinical Behavioral Maze Cohort" \
  --creators "Jane Doe, John Smith" \
  --orcid "0000-0002-1825-0097" \
  --grant "R01MH123456" \
  --license "CC-BY-4.0" \
  --out-dir cs-bundle-out
```

Generated artifacts in `cs-bundle-out/`:
- `cs-bundle.v1.json`: canonical bundle manifest conforming to `contracts/cs-bundle-1.0.0.schema.json` (CC0-1.0)
- `CITATION.cff`: GitHub-native citation metadata
- `codemeta.json`: FAIR4RS CodeMeta metadata
- `croissant.json`: MLCommons Croissant 1.0 JSON-LD
- `crossref-5.3.1.xml`: Crossref 5.3.1 `<doi_batch>` dataset XML under prefix `10.55157`
- `CHECKSUMS.sha256`: SHA-256 digest manifest of every input file

### Convert a REDCap Data Dictionary into a HIPAA-safe metadata-only DOI bundle

```bash
csbundle redcap examples/redcap_dictionary.csv \
  --title "Cardiology EHR Observational Cohort Dictionary" \
  --creators "Jane Doe" \
  --grant "R01HL123456" \
  --access-instructions "Submit IRB approval and institutional DUA request to clinical-data@example.edu." \
  --out-dir redcap-bundle-out
```

Zero patient rows are read or stored. The bundle sets `accessMode: "metadata_only_external_access"` and `commercialFeedEligible: false`.

### Generate an eRA Commons RPPR Section C.5.c block from NIH RePORTER

```bash
csbundle rppr --grant R01MH123456 --doi 10.55157/csd.example.2026.a1b2c3
```

### Validate or submit a bundle to ConductScience Data (or any compatible endpoint)

```bash
# Server-side validation preview (no token required)
csbundle deposit cs-bundle-out/cs-bundle.v1.json

# Authenticated live Crossref 10.55157 registration
CONDUCTSCIENCE_API_TOKEN="your-token" csbundle deposit cs-bundle-out/cs-bundle.v1.json --live
```

---

## 3. MCP Server for Coding Agents (Claude Code, Codex, Cursor, Antigravity)

Add `csbundle-mcp` to your MCP client configuration:

```json
{
  "mcpServers": {
    "open-research-bundle": {
      "command": "csbundle-mcp"
    }
  }
}
```

Exposed MCP tools:
- `check_csv_phi_cde`: local HIPAA Safe Harbor PHI & NIH CDE screening
- `convert_redcap_dictionary`: REDCap codebook to restricted metadata-only `cs-bundle.v1` + Crossref XML
- `pack_research_bundle`: bundle manifest, `CITATION.cff`, and Crossref 5.3.1 XML generation with policy enforcement
- `build_rppr_c5c_report`: live NIH RePORTER lookup and eRA Commons RPPR Section C.5.c text formatting

---

## Scope and Honest Limitations

- **PHI screening is a preventive pre-deposit check, not a HIPAA legal determination.** Always confirm de-identification with your institution's IRB or Privacy Office before sharing human-subject rows openly.
- **No vendor lock-in.** The JSON Schema (`contracts/cs-bundle-1.0.0.schema.json`) is dedicated to the public domain under CC0-1.0, and the CLI/Action/MCP server run completely offline or against any repository endpoint you pass via `--endpoint`.
- **Hosted registration:** Free persistent DOIs (`10.55157/csd.*`), web workbenches, and Top-100 NIH university readiness profiles are hosted by ConductScience Inc. at https://conductscience.org/dms and https://conductscience.org/dms/universities.

---

## Related Open Infrastructure

- **ConductScience NIH DMS Hub:** https://conductscience.org/dms
- **ConductScience Data Deposit Workbench:** https://conductscience.org/data/deposit
- **Top 100 FY2026 NIH University Readiness Profiles:** https://conductscience.org/dms/universities
- **SHARE Framework (Data Sharing Quality 0–100):** https://github.com/ConductScience-Foundation/share-framework
- **SHARE Pre-Deposit Check:** https://github.com/ConductScience-Foundation/share-check

## License & Attribution

- Code, CLI, GitHub Action, and MCP server: **MIT License** (`LICENSE`).
- `contracts/cs-bundle-1.0.0.schema.json`: **CC0 1.0 Universal (Public Domain)**.
- Maintained by **ConductScience Foundation** (`https://conductsciencefoundation.org`) alongside **ConductScience** (`https://conductscience.com`) and **Shuhan He** (`https://github.com/ShuhanCS`).
