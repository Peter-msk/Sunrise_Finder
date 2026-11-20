# -*- coding: utf-8 -*-
"""Private single-user stable embedded API credential payload.

Restored for Sunrise Finder v2.1.0 R5 from the previously approved v2.0.0 private payload. Values are not stored as plaintext literals or sidecar files. Client-side obfuscation is recoverable; this package is private-use only and MUST NOT be publicly distributed.
"""
from __future__ import annotations

import base64
import hashlib
import os
from typing import Dict

BETA_RELEASE_CODE = 'STABLE_PRIVATE_ONEDIR_OBFUSCATED_KEYS_UPDATE_ENDPOINT_GUARD_R4_5_6_V2_1_0_R6'
PARENT_RELEASE_CODE = 'STABLE_PRIVATE_ONEDIR_OBFUSCATED_KEYS_PHOTO_WORKFLOW_MAP_SNAPSHOT_SIGNED_R4_5_6_V2_1_0_R5'
IMMUTABLE_BASELINE_RELEASE_CODE = 'HUB_PERFORMANCE_RESULT_FIELDS_R4_5_5'
BETA_EMBEDDED_KEYS_ENABLED = True
BETA_KEY_ROTATION_REQUIRED = True
PRIVATE_DISTRIBUTION_ONLY = True
_SEED_B85 = '4m^=n`r8KZS9D4ys$Ksm)CdQ2iV8)ockX=U<!LTq'
_PAYLOAD = {
    "JUSO_API_KEY": [
        "NL5oNQ+v0V+=0>ni=^xtEN<pegy#D;g73#Tn4H+9CMNzHP!~",
        "pugG!V"
    ],
    "KAKAO_JS_KEY": [
        "x>R+NNvZ-G*NDLXg5wNsUa}=mHCVB-01hQL`LxUv"
    ],
    "KAKAO_REST_API_KEY": [
        "etzh?OL|T}w7Ksi)x_SI7~Q1U255;KoXKr`hZh-2"
    ],
    "PUBLIC_DATA_API_KEY": [
        "OosGqj8lAvoIIcE*IP49d0ghhHX^5fPAL=k<@~h#W=ZC;Xli",
        "b7HbS>}luizZb^>c2ji=24oz%ss@-ssQ"
    ],
    "TMAP_APP_KEY": [
        "6O=Hg65T#*dSOw=FT^Te#=7sVv0iM>P#j$Te8#9Hs2u(<uu2",
        "FO"
    ],
    "VWORLD_API_DOMAIN": [
        "ci0WWgB0N3#^<u7lSS^{8v&=gUiS"
    ],
    "VWORLD_API_KEY": [
        "p&p<q0n`I1r)wc#WL^dNcAAk-Cg~xW;`N6ar$UcS7V)q)"
    ],
    "VWORLD_BASEMAP_API_DOMAIN": [
        "24Dom@y=*%L3!=`=FCk7l{_fN4g>"
    ],
    "VWORLD_BASEMAP_API_KEY": [
        ")+E3q(R69ZCluc@_N*NmT-|;XC{EV5F8|723-SDtbFmOB^Z"
    ]
}


def _keystream(seed: bytes, field: str, length: int) -> bytes:
    out = bytearray()
    counter = 0
    label = field.encode("utf-8")
    while len(out) < length:
        out.extend(hashlib.sha256(seed + label + counter.to_bytes(4, "big")).digest())
        counter += 1
    return bytes(out[:length])


def load_beta_embedded_key_map() -> Dict[str, str]:
    """Decode approved personal API credentials in memory only."""
    if os.environ.get("SF_DISABLE_BETA_EMBEDDED_KEYS", "").strip() == "1":
        return {}
    seed = base64.b85decode(_SEED_B85.encode("ascii"))
    out: Dict[str, str] = {}
    for field, chunks in _PAYLOAD.items():
        cipher = base64.b85decode("".join(chunks).encode("ascii"))
        plain = bytes(a ^ b for a, b in zip(cipher, _keystream(seed, field, len(cipher))))
        out[field] = plain.decode("utf-8")
    return out
