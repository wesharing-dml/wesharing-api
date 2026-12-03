import uuid
from typing import Any, Optional

from app.config.base_config import config
from app.schemas.chats import DIDVerificationResponse
from app.services.authledger_client import authledger_response_succeeded, decode_json_like_token, verify_authledger_vp


def _anonymous_id() -> str:
    return f"did_{uuid.uuid4().hex[:8]}"


def _extract_bool_verified(data: Any, status_code: int) -> bool:
    return authledger_response_succeeded(status_code, data)


async def verify_did_token_with_authledger(did_token: Optional[str]) -> DIDVerificationResponse:
    # 기존 동작 유지: did_token 없으면 익명 접근 허용
    if not did_token:
        return DIDVerificationResponse(
            verified=True,
            anonymous_id=_anonymous_id(),
            preferences={},
            can_register=False,
        )

    if config.DID_OUTAGE_BYPASS_ENABLED:
        # Unverified DID claims must not become another user's identity or privileges.
        return DIDVerificationResponse(
            verified=True, anonymous_id=_anonymous_id(), preferences={},
            can_register=False, bypassed=True,
        )

    parsed = decode_json_like_token(did_token)
    if not parsed:
        return DIDVerificationResponse(
            verified=False,
            anonymous_id=_anonymous_id(),
            preferences={},
            can_register=False,
        )

    # proofs 기반 VP 검증
    proofs = parsed.get("proofs")
    vc_type = parsed.get("vcType") or parsed.get("vc_type")
    if isinstance(proofs, list) and vc_type:
        normalized_proofs: list[Any] = []
        for proof in proofs:
            if isinstance(proof, dict):
                proof_payload = dict(proof)
                proof_payload.setdefault("vcType", str(vc_type))
                normalized_proofs.append(proof_payload)
            else:
                normalized_proofs.append(proof)

        req_body = {
            "sourceHolderDid": parsed.get("sourceHolderDid", ""),
            "verfierDid": parsed.get("verfierDid") or parsed.get("verifierDid") or config.DID_ISSUER_DID,
            "payload": {
                "proofs": normalized_proofs,
            },
        }
        status_code, data = await verify_authledger_vp(req_body)
        verified = _extract_bool_verified(data, status_code)
        return DIDVerificationResponse(
            verified=verified,
            anonymous_id=str(parsed.get("did") or parsed.get("anonymous_id") or _anonymous_id()),
            preferences=parsed.get("preferences", {}) if isinstance(parsed.get("preferences"), dict) else {},
            can_register=bool(parsed.get("can_register", False)),
        )

    # proofs가 없는 경우: payload 내 did 존재 여부로 최소 검증 처리
    if parsed.get("did") or parsed.get("sub"):
        return DIDVerificationResponse(
            verified=True,
            anonymous_id=str(parsed.get("did") or parsed.get("sub") or _anonymous_id()),
            preferences=parsed.get("preferences", {}) if isinstance(parsed.get("preferences"), dict) else {},
            can_register=bool(parsed.get("can_register", False)),
        )

    return DIDVerificationResponse(
        verified=False,
        anonymous_id=_anonymous_id(),
        preferences={},
        can_register=False,
    )
