"""ConductID (conductscience.cid/1) v1.0.0 — Zero-dependency Python reference SDK.

Canonical format: cid:<kind>:<26-char-lowercase-crockford-base32>
Bit layout:       120-bit payload + 10-bit CRC-10 (poly 0x233 over "<kind>:" + payload15) = 130 bits.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote, urlparse

CONDUCTID_VERSION = "1.0.0"
CONDUCTID_SCHEMA = "conductscience.cid/1"
STUDY_HANDOFF_SCHEMA = "cs-study-handoff/1.0"
RESOLVER_BASE_URL = "https://conductscience.org/id/"
CROCKFORD32 = "0123456789abcdefghjkmnpqrstvwxyz"

ONTOLOGICAL_KINDS = ("sub", "grp", "mat", "dev", "loc", "def", "run", "obj")
PROJECTION_KINDS = ("p", "blind", "pub")
CID_KINDS = ONTOLOGICAL_KINDS + PROJECTION_KINDS
MONOTONIC_ALLOWED_KINDS = ("run", "obj")

_KIND_SET = frozenset(CID_KINDS)
_MONOTONIC_SET = frozenset(MONOTONIC_ALLOWED_KINDS)
_HKDF_SALT = b"conductscience.cid.hkdf.v1"
_DETERMINISTIC_DOMAIN_KEY = "conductscience.cid.deterministic.v1"

_DECODE_MAP: dict[str, int] = {}
for _idx, _ch in enumerate(CROCKFORD32):
    _DECODE_MAP[_ch] = _idx
    _DECODE_MAP[_ch.upper()] = _idx

_FORBIDDEN_PII_KEYS = frozenset({
    "email",
    "user_email",
    "owner_email",
    "name",
    "full_name",
    "first_name",
    "last_name",
    "dob",
    "date_of_birth",
    "birth_date",
    "phone",
    "phone_number",
    "ssn",
    "mrn",
    "medical_record_number",
    "token",
    "invite_token",
    "address",
    "street_address",
})

_SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?$")
_DIGEST_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_CURIE_RE = re.compile(r"^cid:([a-z]+):([0-9a-zA-Z]{26})$", re.IGNORECASE)
_CANONICAL_RE = re.compile(r"^cid:[a-z]+:[0-9a-hjkmnp-tv-z]{26}$")
_SEQ_RE = re.compile(r"^[A-Z*-]+$")


class HipaaTimestampForbiddenError(ValueError):
    """Raised when monotonic wall-clock timestamp minting is attempted on non-run/obj kinds."""

    def __init__(self, kind: str) -> None:
        super().__init__(
            f'Monotonic timestamp ConductIDs are forbidden for kind "{kind}" '
            '(HIPAA Safe Harbor prevents wall-clock dates in subject/material identifiers). '
            'Only "run" and "obj" permit monotonic timestamps.'
        )


@dataclass(frozen=True)
class ParsedCid:
    ok: bool
    reason: str | None = None
    curie: str | None = None
    kind: str | None = None
    token: str | None = None
    payload_hex: str | None = None
    crc: int | None = None
    version: str | None = None
    sha256: str | None = None
    resolver_url: str | None = None
    bench_code: str | None = None
    bids_sub: str | None = None


def _assert_valid_kind(kind: str) -> None:
    if kind not in _KIND_SET:
        raise ValueError(f'Unknown ConductID kind "{kind}".')


def crc10_atm(kind: str, payload15: bytes) -> int:
    _assert_valid_kind(kind)
    if not isinstance(payload15, (bytes, bytearray)) or len(payload15) != 15:
        raise ValueError("payload15 must be 15 bytes.")
    crc_input = f"{kind}:".encode("ascii") + bytes(payload15)
    crc = 0
    for byte in crc_input:
        crc ^= byte << 2
        for _ in range(8):
            if crc & 0x200:
                crc = ((crc << 1) ^ 0x233) & 0x3FF
            else:
                crc = (crc << 1) & 0x3FF
    return crc


def encode_payload_to_token(kind: str, payload15: bytes) -> str:
    crc = crc10_atm(kind, payload15)
    p = int.from_bytes(payload15, "big")
    n = (p << 10) | crc
    chars = []
    for shift in range(125, -1, -5):
        chars.append(CROCKFORD32[(n >> shift) & 0x1F])
    return "".join(chars)


def decode_token_to_parts(token26: str) -> tuple[bytes, int] | None:
    if not isinstance(token26, str) or len(token26) != 26:
        return None
    n = 0
    for ch in token26:
        val = _DECODE_MAP.get(ch)
        if val is None:
            return None
        n = (n << 5) | val
    crc = n & 0x3FF
    p = n >> 10
    return p.to_bytes(15, "big"), crc


def format_cid_from_payload(kind: str, payload15: bytes) -> str:
    return f"cid:{kind}:{encode_payload_to_token(kind, payload15)}"


def mint_cid(kind: str, entropy15: bytes | None = None) -> str:
    _assert_valid_kind(kind)
    payload = os.urandom(15) if entropy15 is None else bytes(entropy15)
    if len(payload) != 15:
        raise ValueError("entropy15 must be exactly 15 bytes.")
    return format_cid_from_payload(kind, payload)


def mint_monotonic_cid(
    kind: str,
    timestamp_ms: int | None = None,
    random9: bytes | None = None,
) -> str:
    _assert_valid_kind(kind)
    if kind not in _MONOTONIC_SET:
        raise HipaaTimestampForbiddenError(kind)
    ts = int(time.time() * 1000) if timestamp_ms is None else timestamp_ms
    if not isinstance(ts, int) or isinstance(ts, bool) or ts < 0 or ts > 0xFFFFFFFFFFFF:
        raise ValueError("timestamp_ms must be an integer in [0, 2^48 - 1].")
    rand = os.urandom(9) if random9 is None else bytes(random9)
    if len(rand) != 9:
        raise ValueError("random9 must be exactly 9 bytes.")
    payload = ts.to_bytes(6, "big") + rand
    return format_cid_from_payload(kind, payload)


def normalize_human_typed_cid(raw: str) -> str:
    if not isinstance(raw, str):
        return ""
    trimmed = raw.strip()
    m = re.match(r"^(cid:[a-z]+:)([0-9A-Za-z-]+)$", trimmed, re.IGNORECASE)
    if not m:
        return trimmed
    prefix = m.group(1).lower()
    body = m.group(2).replace("-", "").lower().replace("i", "1").replace("l", "1").replace("o", "0")
    return f"{prefix}{body}"


def parse_cid(raw: str) -> ParsedCid:
    if not isinstance(raw, str):
        return ParsedCid(ok=False, reason="invalid_format")
    text = raw.strip()
    if not text:
        return ParsedCid(ok=False, reason="invalid_format")

    if text.lower().startswith(("http://", "https://")):
        parsed_url = urlparse(text)
        host = (parsed_url.hostname or "").lower()
        path = unquote(parsed_url.path)
        if host in ("conductscience.org", "www.conductscience.org") and path.startswith("/id/"):
            rest = path[4:]
        elif host == "id.conductscience.com" and path.startswith("/"):
            rest = path[1:]
        else:
            return ParsedCid(ok=False, reason="invalid_format")
        rest = rest.rstrip("/")
        text = f"{rest}#{parsed_url.fragment}" if parsed_url.fragment else rest

    sha256: str | None = None
    if "#" in text:
        text, frag = text.split("#", 1)
        fm = _DIGEST_RE.match(frag)
        if not fm:
            return ParsedCid(ok=False, reason="invalid_digest")
        sha256 = fm.group(1).lower()

    version: str | None = None
    if "@" in text:
        text, version = text.split("@", 1)
        if not _SEMVER_RE.match(version):
            return ParsedCid(ok=False, reason="invalid_version")

    m = _CURIE_RE.match(text)
    if not m:
        return ParsedCid(ok=False, reason="invalid_format")
    kind = m.group(1).lower()
    raw_token = m.group(2)
    if kind not in _KIND_SET:
        return ParsedCid(ok=False, reason="unknown_kind")
    parts = decode_token_to_parts(raw_token)
    if parts is None:
        return ParsedCid(ok=False, reason="invalid_format")
    payload15, crc = parts
    if crc != crc10_atm(kind, payload15):
        return ParsedCid(ok=False, reason="checksum_mismatch")
    token = raw_token.lower()
    curie = f"cid:{kind}:{token}"
    return ParsedCid(
        ok=True,
        curie=curie,
        kind=kind,
        token=token,
        payload_hex=payload15.hex(),
        crc=crc,
        version=version,
        sha256=sha256,
        resolver_url=f"{RESOLVER_BASE_URL}{curie}",
        bench_code=f"CS-{token[:4].upper()}-{token[4:8].upper()}",
        bids_sub=f"sub-{token[:10]}",
    )


def is_canonical_cid(raw: str) -> bool:
    if not isinstance(raw, str) or not _CANONICAL_RE.match(raw):
        return False
    parsed = parse_cid(raw)
    return parsed.ok and parsed.curie == raw


def derive_scoped_cid(*, secret: str, source_id: str, target_kind: str, scope: str) -> str:
    _assert_valid_kind(target_kind)
    if not isinstance(secret, str) or not secret:
        raise ValueError("secret must be a non-empty string.")
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("source_id must be a non-empty string.")
    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("scope must be a non-empty string.")
    prk = hmac.new(_HKDF_SALT, secret.encode("utf-8"), hashlib.sha256).digest()
    info = f"{target_kind}:{scope.strip()}\n{source_id.strip()}".encode("utf-8") + b"\x01"
    okm = hmac.new(prk, info, hashlib.sha256).digest()
    return format_cid_from_payload(target_kind, okm[:15])


def derive_study_participant_cid(study_secret: str, study_key: str, raw_subject_anchor: str) -> str:
    return derive_scoped_cid(
        secret=study_secret,
        source_id=raw_subject_anchor,
        target_kind="p",
        scope=f"study:{study_key}",
    )


def derive_blinded_cid(blind_salt: str, experiment_key: str, source_cid: str) -> str:
    return derive_scoped_cid(
        secret=blind_salt,
        source_id=source_cid,
        target_kind="blind",
        scope=f"blind:{experiment_key}",
    )


def derive_public_release_cid(release_key: str, release_slug: str, source_cid_or_anchor: str) -> str:
    return derive_scoped_cid(
        secret=release_key,
        source_id=source_cid_or_anchor,
        target_kind="pub",
        scope=f"release:{release_slug}",
    )


def derive_nda_guid_pseudo_key(release_key: str, release_slug: str, source_cid_or_anchor: str) -> str:
    cid = derive_scoped_cid(
        secret=release_key,
        source_id=source_cid_or_anchor,
        target_kind="pub",
        scope=f"nda:{release_slug}",
    )
    token = cid.split(":")[2]
    return f"NDAR_INV{token[:11].upper()}"


def derive_deterministic_entity_cid(kind: str, namespace: str, canonical_key: str) -> str:
    _assert_valid_kind(kind)
    return derive_scoped_cid(
        secret=_DETERMINISTIC_DOMAIN_KEY,
        source_id=canonical_key,
        target_kind=kind,
        scope=f"det:{namespace}",
    )


def normalize_iso11784_microchip(raw: str, *, strict: bool = True) -> str | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.lower().startswith("rfid:iso11784:"):
        text = text[len("rfid:iso11784:"):]
    digits = re.sub(r"[\s.-]+", "", text)
    if not re.fullmatch(r"\d{15}", digits):
        return None
    if digits == "0" * 15:
        return None
    prefix = int(digits[:3])
    if strict and (prefix < 1 or prefix == 999):
        return None
    return f"rfid:iso11784:{digits}"


def compute_ga4gh_sq_digest(sequence: str) -> str:
    if not isinstance(sequence, str):
        raise ValueError("sequence must be a string.")
    normalized = re.sub(r"\s+", "", sequence).upper()
    if not normalized or not _SEQ_RE.fullmatch(normalized):
        raise ValueError("sequence must contain non-empty ASCII IUPAC characters.")
    digest24 = hashlib.sha512(normalized.encode("ascii")).digest()[:24]
    b64url = base64.urlsafe_b64encode(digest24).decode("ascii").rstrip("=")
    return f"sq.{b64url}"


def canonical_json(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Non-finite numbers are not allowed in canonical JSON.")
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(canonical_json(item) for item in value) + "]"
    if isinstance(value, dict):
        items = [(k, value[k]) for k in sorted(value.keys())]
        return "{" + ",".join(f"{json.dumps(k, ensure_ascii=False)}:{canonical_json(v)}" for k, v in items) + "}"
    raise TypeError(f"Unsupported canonical JSON type: {type(value).__name__}")


def _assert_no_forbidden_pii_keys(obj: Any, path: str = "") -> None:
    if isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _assert_no_forbidden_pii_keys(item, f"{path}[{i}]")
        return
    if isinstance(obj, dict):
        for key, val in obj.items():
            if str(key).lower() in _FORBIDDEN_PII_KEYS:
                loc = f"{path}.{key}" if path else str(key)
                raise ValueError(f'Forbidden PII field "{loc}" in zero-PII Study Handoff token.')
            _assert_no_forbidden_pii_keys(val, f"{path}.{key}" if path else str(key))


def _parse_iso_utc(raw: str) -> datetime:
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * ((4 - len(text) % 4) % 4)
    return base64.urlsafe_b64decode(text + pad)


def sign_study_handoff_token(payload: dict[str, Any], hmac_secret: str) -> str:
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict.")
    if not isinstance(hmac_secret, str) or len(hmac_secret) < 16:
        raise ValueError("hmac_secret must be at least 16 characters.")
    _assert_no_forbidden_pii_keys(payload)
    if payload.get("schema") != STUDY_HANDOFF_SCHEMA:
        raise ValueError(f'payload.schema must be "{STUDY_HANDOFF_SCHEMA}".')
    s = parse_cid(str(payload.get("study_cid", "")))
    p = parse_cid(str(payload.get("participant_cid", "")))
    v = parse_cid(str(payload.get("visit_cid", "")))
    if not s.ok or s.kind != "def":
        raise ValueError("study_cid must be a valid cid:def: ConductID.")
    if not p.ok or p.kind != "p":
        raise ValueError("participant_cid must be a valid cid:p: ConductID.")
    if not v.ok or v.kind != "run":
        raise ValueError("visit_cid must be a valid cid:run: ConductID.")
    issued = _parse_iso_utc(str(payload.get("issued_at", "")))
    expires = _parse_iso_utc(str(payload.get("expires_at", "")))
    if expires <= issued:
        raise ValueError("expires_at must be after issued_at.")
    body_b64 = _b64url_encode(canonical_json(payload).encode("utf-8"))
    sig = hmac.new(hmac_secret.encode("utf-8"), f"v1.{body_b64}".encode("ascii"), hashlib.sha256).digest()
    return f"v1.{body_b64}.{_b64url_encode(sig)}"


def verify_study_handoff_token(
    token: str,
    hmac_secret: str,
    now_iso: str | None = None,
) -> dict[str, Any]:
    if not isinstance(token, str):
        return {"ok": False, "reason": "invalid_format"}
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        return {"ok": False, "reason": "invalid_format"}
    _, body_b64, sig_b64 = parts
    expected_sig = hmac.new(hmac_secret.encode("utf-8"), f"v1.{body_b64}".encode("ascii"), hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
    except Exception:
        return {"ok": False, "reason": "invalid_signature"}
    if not hmac.compare_digest(actual_sig, expected_sig):
        return {"ok": False, "reason": "invalid_signature"}
    try:
        payload = json.loads(_b64url_decode(body_b64).decode("utf-8"))
    except Exception:
        return {"ok": False, "reason": "invalid_payload"}
    try:
        _assert_no_forbidden_pii_keys(payload)
    except ValueError:
        return {"ok": False, "reason": "forbidden_pii"}
    if not isinstance(payload, dict) or payload.get("schema") != STUDY_HANDOFF_SCHEMA:
        return {"ok": False, "reason": "invalid_schema"}
    s = parse_cid(str(payload.get("study_cid", "")))
    p = parse_cid(str(payload.get("participant_cid", "")))
    v = parse_cid(str(payload.get("visit_cid", "")))
    if not (s.ok and s.kind == "def" and p.ok and p.kind == "p" and v.ok and v.kind == "run"):
        return {"ok": False, "reason": "invalid_cid"}
    try:
        now_dt = datetime.now(timezone.utc) if now_iso is None else _parse_iso_utc(now_iso)
        exp_dt = _parse_iso_utc(str(payload.get("expires_at", "")))
    except Exception:
        return {"ok": False, "reason": "expired"}
    if now_dt > exp_dt:
        return {"ok": False, "reason": "expired"}
    return {"ok": True, "payload": payload}
