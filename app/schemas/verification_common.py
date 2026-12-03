from __future__ import annotations

from typing import Any


VERIFICATION_TYPE_ALIASES = {
    "OFFICIAL": "OFFICIAL",
    "RELATION_BASED": "RELATION_BASED",
    "official": "OFFICIAL",
    "official_verification": "OFFICIAL",
    "official-verification": "OFFICIAL",
    "officialVerification": "OFFICIAL",
    "공식": "OFFICIAL",
    "공식검증": "OFFICIAL",
    "공식 검증": "OFFICIAL",
    "공식 검증자": "OFFICIAL",
    "relation_based": "RELATION_BASED",
    "relation-based": "RELATION_BASED",
    "relationBased": "RELATION_BASED",
    "relationbased": "RELATION_BASED",
    "relational": "RELATION_BASED",
    "relational_verification": "RELATION_BASED",
    "relational-verification": "RELATION_BASED",
    "relationalVerification": "RELATION_BASED",
    "relation": "RELATION_BASED",
    "relationship": "RELATION_BASED",
    "relationship_verification": "RELATION_BASED",
    "relationship-verification": "RELATION_BASED",
    "relationshipVerification": "RELATION_BASED",
    "relationship_based": "RELATION_BASED",
    "relationship-based": "RELATION_BASED",
    "relationshipBased": "RELATION_BASED",
    "relationship_based_verification": "RELATION_BASED",
    "relationship-based-verification": "RELATION_BASED",
    "relationshipBasedVerification": "RELATION_BASED",
    "peer": "RELATION_BASED",
    "peer_based": "RELATION_BASED",
    "peer-based": "RELATION_BASED",
    "peerBased": "RELATION_BASED",
    "peer_verification": "RELATION_BASED",
    "peer-verification": "RELATION_BASED",
    "peerVerification": "RELATION_BASED",
    "relation_verification": "RELATION_BASED",
    "relation-verification": "RELATION_BASED",
    "relationVerification": "RELATION_BASED",
    "관계": "RELATION_BASED",
    "관계검증": "RELATION_BASED",
    "관계 검증": "RELATION_BASED",
    "관계기반": "RELATION_BASED",
    "관계 기반": "RELATION_BASED",
    "관계기반검증": "RELATION_BASED",
    "관계 기반 검증": "RELATION_BASED",
}


def normalize_verification_type(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    normalized_key = value.strip()
    return VERIFICATION_TYPE_ALIASES.get(normalized_key, VERIFICATION_TYPE_ALIASES.get(normalized_key.lower(), value))
