import asyncio
import logging
import json
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config.base_config import config
from app.config.brand import brand
from app.config.db import AsyncSessionLocal
from app.i18n.messages import translate, translations
from app.models.events import Event
from app.models.event_payments import EventPayment
from app.models.spaces import Space
from app.models.users import User
from app.services.authledger_client import (
    authledger_response_succeeded,
    create_authledger_contract,
    issue_authledger_vc,
    outage_bypass_response,
    revoke_authledger_vc,
    verify_authledger_vp,
)
from app.services.authledger_diagnostics import emit, stage, traced_payment_proof
from app.utils.timezone_utils import event_window_from_legacy_kst, utc_naive_to_iso_z

logger = logging.getLogger(__name__)


VC_TYPE_OWNERSHIP = "2"
LEGACY_SC_TYPE_SIGNUP = "3"
LEGACY_SC_TYPE_OWNERSHIP = "4"
LEGACY_SC_TYPE_USAGE = "5"
REVOKE_VC_TYPE_OWNERSHIP = "2"
PAYMENT_PROOF_REQUEST_TIMEOUT_SECONDS = 30.0
USAGE_PROOF_ISSUE_MAX_ATTEMPTS = 2
USAGE_PROOF_ISSUE_RETRY_DELAY_SECONDS = 1.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _json_string(value: Any, *, empty: str = "") -> str:
    if value is None:
        return empty
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


def _string_value(value: Any, *, empty: str = "") -> str:
    if value is None:
        return empty
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _extract_did(response_body: Any) -> str | None:
    if not isinstance(response_body, dict):
        return None
    if response_body.get("did"):
        return str(response_body["did"])
    if isinstance(response_body.get("data"), dict) and response_body["data"].get("did"):
        return str(response_body["data"]["did"])
    if isinstance(response_body.get("result"), dict) and response_body["result"].get("did"):
        return str(response_body["result"]["did"])
    nested = response_body.get("data")
    if isinstance(nested, dict) and nested.get("did"):
        return str(nested["did"])
    return None


def _authledger_success(status_code: int, response_body: Any) -> bool:
    if isinstance(response_body, dict) and response_body.get("bypassed"):
        return False
    return authledger_response_succeeded(status_code, response_body)


def _is_retryable_usage_proof_issue(status_code: int) -> bool:
    return status_code == -1 or status_code >= 500


async def _issue_usage_proof_with_retry(usage_request: dict[str, Any]) -> tuple[int, Any, int]:
    """Retry only transient VC issuance failures; contracts are intentionally never retried."""
    status_code = -1
    response_body: Any = {"code": "DID_REQUEST_NOT_SENT"}
    for attempt in range(1, USAGE_PROOF_ISSUE_MAX_ATTEMPTS + 1):
        status_code, response_body = await issue_authledger_vc(
            usage_request,
            timeout=PAYMENT_PROOF_REQUEST_TIMEOUT_SECONDS,
        )
        if _authledger_success(status_code, response_body):
            return status_code, response_body, attempt
        if attempt < USAGE_PROOF_ISSUE_MAX_ATTEMPTS and _is_retryable_usage_proof_issue(status_code):
            logger.warning(
                "사용증명 VC 발급 재시도 예정: attempt=%s/%s status_code=%s",
                attempt,
                USAGE_PROOF_ISSUE_MAX_ATTEMPTS,
                status_code,
            )
            await asyncio.sleep(USAGE_PROOF_ISSUE_RETRY_DELAY_SECONDS)
            continue
        break
    return status_code, response_body, attempt


def _extract_issued_vc_type(response_body: Any) -> str | None:
    if not isinstance(response_body, dict):
        return None
    candidates = [
        response_body.get("vcType"),
        response_body.get("vc_type"),
    ]
    for key in ("data", "result"):
        nested = response_body.get(key)
        if isinstance(nested, dict):
            candidates.extend([nested.get("vcType"), nested.get("vc_type")])
    for value in candidates:
        if value is not None and str(value).strip():
            return str(value)
    return None


def _usage_vc_type_from_proof(proof: dict[str, Any] | None) -> str | None:
    """Use only the VC type returned by Authledger when the proof was issued."""
    if not isinstance(proof, dict):
        return None
    return _extract_issued_vc_type(proof.get("response_body"))


def _proof_items_from_credential(credential: dict[str, Any]) -> list[str]:
    return [str(key) for key, value in credential.items() if value is not None]


def _build_verify_request(
    source_holder_did: str,
    issued_body: Any,
    credential: dict[str, Any],
    *,
    fallback_vc_type: str | None = None,
) -> dict[str, Any] | None:
    issued_vc_type = _extract_issued_vc_type(issued_body) or fallback_vc_type
    if not source_holder_did or not issued_vc_type:
        return None
    proof_items = _proof_items_from_credential(credential)
    if not proof_items:
        return None
    return {
        "verfierDid": config.DID_ISSUER_DID,
        "sourceHolderDid": source_holder_did,
        "payload": {
            "proofs": [
                {
                    "vcType": issued_vc_type,
                    "proofItem": proof_items,
                }
            ]
        },
    }


async def _verify_issued_credential(
    source_holder_did: str,
    issued_body: Any,
    credential: dict[str, Any],
    *,
    fallback_vc_type: str | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    if config.DID_OUTAGE_BYPASS_ENABLED:
        return _outage_result("verify", accepted=True)
    verify_request = _build_verify_request(source_holder_did, issued_body, credential, fallback_vc_type=fallback_vc_type)
    if verify_request is None:
        return {
            "requested_at": _now_iso(),
            "success": False,
            "status": "skipped",
            "code": "VERIFY_REQUEST_INCOMPLETE",
            "message": translate("did.verify_request_incomplete"),
            "message_i18n": translations("did.verify_request_incomplete"),
        }

    verify_status_code, verify_body = await verify_authledger_vp(verify_request, timeout=timeout)
    return _result_payload(verify_request, verify_status_code, verify_body)


def _result_payload(request_body: dict[str, Any], status_code: int, response_body: Any) -> dict[str, Any]:
    if isinstance(response_body, dict) and response_body.get("bypassed"):
        return _outage_result(response_body["action"], accepted=config.DID_OUTAGE_BYPASS_ENABLED and response_body["action"] == "verify")
    return {
        "requested_at": _now_iso(),
        "success": _authledger_success(status_code, response_body),
        "status_code": status_code,
        "request_body": request_body,
        "response_body": response_body if isinstance(response_body, dict) else {"raw": response_body},
    }


def _outage_result(operation: str, *, accepted: bool = False) -> dict[str, Any]:
    return {
        **outage_bypass_response(operation),
        "requested_at": _now_iso(), "success": accepted,
        "status": "bypassed" if accepted else "deferred",
        "code": "DID_OUTAGE_BYPASSED", "operation": operation,
        "pending_recovery": not accepted,
    }


def _skipped_payload(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {
        "requested_at": _now_iso(),
        "success": False,
        "status": "skipped",
        "code": code,
        "message": message,
        **extra,
    }


async def _revoke_holder_vc(source_holder_did: str | None, vc_type: str | None, reason: str | None = None) -> dict[str, Any]:
    if config.DID_OUTAGE_BYPASS_ENABLED:
        return {**_outage_result("revoke"), "reason": reason}
    if not source_holder_did:
        return _skipped_payload(
            "SOURCE_HOLDER_DID_MISSING",
            translate("did.source_holder_missing.revoke"),
            message_i18n=translations("did.source_holder_missing.revoke"),
            reason=reason,
        )
    if not vc_type:
        return _skipped_payload(
            "ISSUED_VC_TYPE_MISSING",
            "발급 응답의 VC 타입이 없어 증명 폐기를 건너뜁니다.",
            reason=reason,
        )

    revoke_request = {
        "issuerDid": config.DID_ISSUER_DID,
        "sourceHolderDid": source_holder_did,
        "payload": {
            "vcType": vc_type,
        },
    }
    revoke_status_code, revoke_body = await revoke_authledger_vc(revoke_request)
    revoke_result = _result_payload(revoke_request, revoke_status_code, revoke_body)
    if reason:
        revoke_result["reason"] = reason
    return revoke_result


def _iso_datetime(date_yyyy_mm_dd: str | None, hh_mm: str | None, *, fallback: str) -> str:
    if date_yyyy_mm_dd and hh_mm and len(hh_mm) == 5 and ":" in hh_mm:
        window = event_window_from_legacy_kst(date_yyyy_mm_dd, hh_mm, date_yyyy_mm_dd, hh_mm)
        if window:
            return utc_naive_to_iso_z(window[0]) or fallback
    return fallback


def _event_usage_window_iso(event: Event) -> tuple[str, str]:
    if event.activity_start_at and event.activity_end_at:
        return (
            utc_naive_to_iso_z(event.activity_start_at) or "1990-01-01T00:00:00Z",
            utc_naive_to_iso_z(event.activity_end_at) or "1990-01-01T01:00:00Z",
        )
    window = event_window_from_legacy_kst(event.activity_date, event.start_time, event.activity_end_date, event.end_time)
    if window:
        return (
            utc_naive_to_iso_z(window[0]) or "1990-01-01T00:00:00Z",
            utc_naive_to_iso_z(window[1]) or "1990-01-01T01:00:00Z",
        )
    return (
        _iso_datetime(event.activity_date, event.start_time, fallback="1990-01-01T00:00:00Z"),
        _iso_datetime(event.activity_end_date or event.activity_date, event.end_time, fallback="1990-01-01T01:00:00Z"),
    )


def _normalize_ownership_credential(space: Space, owner: User) -> dict[str, Any]:
    return {
        "id": int(space.id),
        "space_id": str(space.space_id or space.id),
        "name": str(space.name or ""),
        "space_type": str(space.space_type or ""),
        "owner_type": str(space.owner_type or ""),
        "address": str(space.address or ""),
        "owner_id": str(owner.did_id or ""),
        "access_type": str(space.access_type or "request-only"),
        "max_capacity": int(space.max_capacity or 0),
        "area_size": float(space.area_size or 0),
        "governance_mode": str(space.governance_mode or "NONE"),
        "memory_narrative": str(space.memory_narrative or ""),
        "floor_info": str(space.floor_info or ""),
    }


def _ownership_vc_type_from_proof(proof: dict[str, Any] | None) -> str | None:
    if not isinstance(proof, dict):
        return None
    response_body = proof.get("response_body") if isinstance(proof.get("response_body"), dict) else {}
    data = response_body.get("data") if isinstance(response_body.get("data"), dict) else {}
    issued_vc_type = data.get("vcType")
    if issued_vc_type:
        return str(issued_vc_type)

    request_body = proof.get("request_body") if isinstance(proof.get("request_body"), dict) else {}
    payload = request_body.get("payload") if isinstance(request_body.get("payload"), dict) else {}
    requested_vc_type = payload.get("vcType")
    if requested_vc_type:
        return str(requested_vc_type)
    return None


def _ownership_proof_candidates(space_infos: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    current = space_infos.get("did_owner_proof")
    if isinstance(current, dict):
        candidates.append(current)
    history = space_infos.get("did_owner_proof_history")
    if isinstance(history, list):
        candidates.extend(item for item in reversed(history) if isinstance(item, dict))
    return candidates


def _latest_successful_ownership_proof(space_infos: dict[str, Any]) -> dict[str, Any] | None:
    for proof in _ownership_proof_candidates(space_infos):
        if proof.get("success") is True:
            return proof
    return None


def _issued_ownership_credential(space: Space) -> dict[str, Any] | None:
    space_infos = space.space_infos if isinstance(space.space_infos, dict) else {}
    proof = _latest_successful_ownership_proof(space_infos) or space_infos.get("did_owner_proof")
    if not isinstance(proof, dict):
        return None

    request_body = proof.get("request_body") if isinstance(proof.get("request_body"), dict) else {}
    payload = request_body.get("payload") if isinstance(request_body.get("payload"), dict) else {}
    credential = payload.get("credential")
    if isinstance(credential, dict):
        return credential

    response_body = proof.get("response_body") if isinstance(proof.get("response_body"), dict) else {}
    data = response_body.get("data") if isinstance(response_body.get("data"), dict) else {}
    proofs = data.get("proofs")
    if isinstance(proofs, list) and proofs:
        first_proof = proofs[0] if isinstance(proofs[0], dict) else {}
        credential = first_proof.get("credential")
        if isinstance(credential, dict):
            return credential
    return None


def _issued_ownership_vc_type(space: Space) -> str:
    space_infos = space.space_infos if isinstance(space.space_infos, dict) else {}
    vc_type = _ownership_vc_type_from_proof(_latest_successful_ownership_proof(space_infos))
    if vc_type:
        return vc_type
    return VC_TYPE_OWNERSHIP


def _extract_event_risk_score(event: Event) -> float:
    deliberation = getattr(event, "deliberation", None)
    if deliberation and getattr(deliberation, "risk_score", None) is not None:
        try:
            return float(deliberation.risk_score)
        except Exception:
            pass
    if isinstance(event.risk_assess_result, dict):
        for key in ("total_score", "risk_score", "score"):
            val = event.risk_assess_result.get(key)
            if val is None:
                continue
            try:
                return float(val)
            except Exception:
                continue
    return 0.0


def _normalize_signup_credential(user: User) -> dict[str, Any]:
    birth_date_value = None
    if getattr(user, "birth_date", None):
        try:
            birth_date_value = user.birth_date.date().isoformat()
        except Exception:
            birth_date_value = str(user.birth_date)
    if not birth_date_value:
        birth_date_value = "1990-01-01"

    birth_year_value = user.birth_year
    if birth_year_value is None and birth_date_value:
        try:
            birth_year_value = int(str(birth_date_value)[:4])
        except Exception:
            birth_year_value = 1990

    # Authledger 명세 기준: credential 하위 필드는 값 타입을 맞춰 전달한다.
    # null은 가능한 배제하고, 선택 필드는 값이 있을 때만 포함한다.
    email_value = str(user.email or "").strip()
    nickname_fallback = email_value.split("@")[0] if email_value and "@" in email_value else "user"

    credential: dict[str, Any] = {
        "id": int(user.id),
        "nickname": str((user.nickname or "").strip() or nickname_fallback),
        "region": str((user.region or "").strip() or "인천광역시"),
        "affiliation": str((user.affiliation or "").strip() or brand.NAME),
        "introduce": str((user.introduce or "").strip() or f"{brand.NAME_KO} 사용자 가입 증명 발급"),
        "email": email_value or f"user{user.id}@example.com",
        "birth_date": str(birth_date_value),
        "birth_year": int(birth_year_value),
    }
    return credential


async def issue_signup_membership_proof(user_id: int) -> None:
    async with AsyncSessionLocal() as session:
        user = await session.get(User, user_id)
        if not user:
            logger.warning("가입증명 발급 대상 사용자를 찾을 수 없습니다. user_id=%s", user_id)
            return

        if config.DID_OUTAGE_BYPASS_ENABLED:
            logger.info("DID_OUTAGE_DEFERRED operation=signup_issue user_id=%s", user_id)
            return

        credential = _normalize_signup_credential(user)
        request_body = {
            "issuerDid": config.DID_ISSUER_DID,
            "sourceHolderDid": "",
            "targetHolderDid": "",
            "payload": {
                "issueType": "1",
                "scType": LEGACY_SC_TYPE_SIGNUP,
                "credential": credential,
            },
        }

        status_code, body = await issue_authledger_vc(request_body)
        issued_did = _extract_did(body)
        issued_vc_type = _extract_issued_vc_type(body)
        if issued_did and issued_vc_type and _authledger_success(status_code, body):
            user.did_id = issued_did
            user.did_signup_vc_type = issued_vc_type
            await session.commit()
            logger.info("가입증명 DID 저장 완료 user_id=%s did=%s vc_type=%s", user.id, issued_did, user.did_signup_vc_type)
            return

        logger.warning("가입증명 발급 실패 user_id=%s status=%s body=%s", user.id, status_code, body)


async def revoke_signup_membership_proof(user_id: int, reason: str | None = None) -> None:
    async with AsyncSessionLocal() as session:
        user = await session.get(User, user_id)
        if not user:
            logger.warning("가입증명 폐기 대상 사용자를 찾을 수 없습니다. user_id=%s", user_id)
            return

        revoke_result = await _revoke_holder_vc(user.did_id, user.did_signup_vc_type, reason)
        if revoke_result.get("pending_recovery"):
            logger.info("DID_OUTAGE_DEFERRED operation=signup_revoke user_id=%s", user_id)
        logger.info("가입증명 폐기 요청 완료 user_id=%s success=%s", user.id, revoke_result.get("success"))


async def verify_signup_membership_proof(user_id: int, *, timeout: float | None = None) -> dict[str, Any]:
    async with AsyncSessionLocal() as session:
        user = await session.get(User, user_id)
        if not user:
            return _skipped_payload(
                "USER_NOT_FOUND",
                "가입증명 검증 대상 사용자를 찾을 수 없습니다.",
            )
        if user.deleted_at is not None:
            return _skipped_payload("USER_NOT_FOUND", "탈퇴한 사용자입니다.")
        if config.DID_OUTAGE_BYPASS_ENABLED:
            return _outage_result("verify", accepted=True)
        if not user.did_id:
            return _skipped_payload(
                "SOURCE_HOLDER_DID_MISSING",
                "사용자 DID가 없어 가입증명 검증을 수행할 수 없습니다.",
            )
        if not user.did_signup_vc_type:
            return _skipped_payload(
                "ISSUED_VC_TYPE_MISSING",
                "발급 응답의 VC 타입이 없어 가입증명 검증을 수행할 수 없습니다.",
            )

        return await _verify_issued_credential(
            user.did_id,
            {"vcType": user.did_signup_vc_type},
            _normalize_signup_credential(user),
            timeout=timeout,
        )


async def issue_space_ownership_proof(space_id: int, force_reissue: bool = False) -> None:
    async with AsyncSessionLocal() as session:
        space = await session.get(Space, space_id)
        if not space or space.deleted_at is not None:
            logger.warning("소유증명 발급 대상 공간을 찾을 수 없습니다. space_id=%s", space_id)
            return
        owner_user_id: int | None = None
        if isinstance(space.owner_id, str) and space.owner_id.startswith("u_"):
            try:
                owner_user_id = int(space.owner_id[2:])
            except ValueError:
                owner_user_id = None
        if owner_user_id is None:
            logger.warning("공간 owner_id 형식이 올바르지 않습니다. space_id=%s owner_id=%s", space.id, space.owner_id)
            return
        owner = await session.get(User, owner_user_id)
        if not owner:
            logger.warning("공간 소유자 사용자를 찾을 수 없습니다. space_id=%s owner_id=%s", space.id, owner_user_id)
            return

        existing_infos = dict(space.space_infos or {})
        latest_successful_proof = _latest_successful_ownership_proof(existing_infos)
        if not force_reissue and latest_successful_proof is not None:
            logger.info("소유증명 이미 발급됨. space_id=%s", space.id)
            return
        if config.DID_OUTAGE_BYPASS_ENABLED:
            pending = {**_outage_result("ownership_issue"), "force_reissue": force_reissue}
            existing_infos["did_owner_issue_deferred"] = pending
            if latest_successful_proof is None:
                existing_infos["did_owner_proof"] = pending
            space.space_infos = existing_infos
            await session.commit()
            logger.info("DID_OUTAGE_DEFERRED operation=ownership_issue space_id=%s", space_id)
            return
        is_reissue = force_reissue and latest_successful_proof is not None
        reissue_vc_type = _ownership_vc_type_from_proof(latest_successful_proof) if is_reissue else None

        if not owner.did_id:
            logger.info("공간 소유자 DID 없음 -> 가입증명 자동 발급 시도. space_id=%s owner_user_id=%s", space.id, owner.id)
            await issue_signup_membership_proof(owner.id)
            await session.refresh(owner)

        if not owner.did_id:
            existing_infos["did_owner_proof"] = {
                "requested_at": _now_iso(),
                "success": False,
                "status": "skipped",
                "code": "SOURCE_HOLDER_DID_MISSING",
                "message": translate("did.space_owner_missing.ownership"),
                "message_i18n": translations("did.space_owner_missing.ownership"),
            }
            space.space_infos = existing_infos
            await session.commit()
            return

        credential = _normalize_ownership_credential(space, owner)
        request_body = {
            "issuerDid": config.DID_ISSUER_DID,
            "sourceHolderDid": owner.did_id,
            "targetHolderDid": "",
            "payload": {
                "issueType": "2" if is_reissue else "1",
                "vcType": reissue_vc_type or VC_TYPE_OWNERSHIP,
                "scType": LEGACY_SC_TYPE_OWNERSHIP,
                "credential": credential,
            },
        }
        status_code, body = await issue_authledger_vc(request_body)
        proof_result = _result_payload(request_body, status_code, body)
        if is_reissue:
            proof_result["reissue_of_vc_type"] = reissue_vc_type
            history = existing_infos.get("did_owner_proof_history")
            if not isinstance(history, list):
                history = []
            history.append(latest_successful_proof)
            existing_infos["did_owner_proof_history"] = history[-20:]
        if _authledger_success(status_code, body) or not latest_successful_proof:
            existing_infos["did_owner_proof"] = proof_result
            if _authledger_success(status_code, body):
                existing_infos.pop("did_owner_issue_deferred", None)
        else:
            existing_infos["did_owner_proof"] = latest_successful_proof
            existing_infos["did_owner_reissue_error"] = proof_result
        space.space_infos = existing_infos
        await session.commit()


async def revoke_space_ownership_proof(space_id: int, reason: str | None = None) -> None:
    async with AsyncSessionLocal() as session:
        space = await session.get(Space, space_id)
        if not space:
            logger.warning("소유증명 폐기 대상 공간을 찾을 수 없습니다. space_id=%s", space_id)
            return

        owner_user_id: int | None = None
        if isinstance(space.owner_id, str) and space.owner_id.startswith("u_"):
            try:
                owner_user_id = int(space.owner_id[2:])
            except ValueError:
                owner_user_id = None
        if owner_user_id is None:
            logger.warning("공간 owner_id 형식이 올바르지 않아 소유증명 폐기를 건너뜁니다. space_id=%s owner_id=%s", space.id, space.owner_id)
            return

        owner = await session.get(User, owner_user_id)
        existing_infos = dict(space.space_infos or {})
        revoke_result = await _revoke_holder_vc(
            owner.did_id if owner else None,
            REVOKE_VC_TYPE_OWNERSHIP,
            reason or "space_deleted",
        )
        existing_infos["did_owner_revoke"] = revoke_result
        space.space_infos = existing_infos
        await session.commit()


async def verify_space_ownership_proof(space_id: int, owner_user_id: int) -> dict[str, Any]:
    async with AsyncSessionLocal() as session:
        space = await session.get(Space, space_id)
        if not space or space.deleted_at is not None:
            return _skipped_payload(
                "SPACE_NOT_FOUND",
                "소유증명 검증 대상 공간을 찾을 수 없습니다.",
            )

        expected_owner_id = _string_value(space.owner_id)
        if expected_owner_id != f"u_{owner_user_id}":
            return _skipped_payload(
                "SPACE_OWNER_MISMATCH",
                "요청 사용자가 공간 소유자가 아니어서 소유증명 검증을 수행할 수 없습니다.",
            )

        owner = await session.get(User, owner_user_id)
        if not owner or owner.deleted_at is not None:
            return _skipped_payload(
                "OWNER_NOT_FOUND",
                "소유증명 검증 대상 공간 소유자를 찾을 수 없습니다.",
            )
        if config.DID_OUTAGE_BYPASS_ENABLED:
            return _outage_result("verify", accepted=True)
        if not owner.did_id:
            return _skipped_payload(
                "SOURCE_HOLDER_DID_MISSING",
                "공간 소유자 DID가 없어 소유증명 검증을 수행할 수 없습니다.",
            )

        space_infos = space.space_infos if isinstance(space.space_infos, dict) else {}
        if _latest_successful_ownership_proof(space_infos) is None:
            return _skipped_payload(
                "OWNERSHIP_PROOF_NOT_ISSUED",
                "성공한 소유증명 발급 이력이 없어 검증을 건너뜁니다.",
            )

        credential = _issued_ownership_credential(space) or _normalize_ownership_credential(space, owner)
        vc_type = _issued_ownership_vc_type(space)
        return await _verify_issued_credential(
            owner.did_id,
            {"vcType": vc_type},
            credential,
            fallback_vc_type=vc_type,
        )


def _build_usage_credential(payment: EventPayment, event, user: User, space: Space) -> dict[str, Any]:
    start_datetime, end_datetime = _event_usage_window_iso(event)
    additional_info = {
        "categories": event.categories or [],
        "participation_mode": event.participation_mode,
        "equipment_types": event.equipment_types or [],
        "special_requests": event.special_requests,
    }
    risk_factors: list[str] = []
    if isinstance(event.proposal_check_result, dict):
        mismatch_items = event.proposal_check_result.get("mismatch_items")
        if isinstance(mismatch_items, list):
            risk_factors = [str(item) for item in mismatch_items if item]

    payment_payload = payment.external_payment_payload if isinstance(payment.external_payment_payload, dict) else {}
    deliberation_required = event.status in {"need_deliberation", "light_deliberation_required", "deliberation_requested"}

    additional_fees = {}
    if isinstance(payment.fee_breakdown, dict):
        additional_fees = {
            key: value
            for key, value in payment.fee_breakdown.items()
            if key not in {"base_amount", "final_amount", "subtotal", "community_operation_fee_amount"}
        }

    # Authledger usage VC schema is immutable on-chain. Send all 24 attributes as strings.
    return {
        "id": _string_value(payment.id),
        "space_id": _string_value(space.id),
        "user_id": _string_value(user.id),
        "title": _string_value(event.title),
        "description": _string_value(event.purpose),
        "start_datetime": _string_value(start_datetime),
        "end_datetime": _string_value(end_datetime),
        "expected_participants": _string_value(event.expected_participants or 0),
        "booking_code": _string_value(payment.payment_reference or f"BK-{payment.id}"),
        "additional_info": _json_string(additional_info, empty="{}"),
        "deliberation_required": _string_value(deliberation_required),
        "risk_score": _string_value(float(_extract_event_risk_score(event))),
        "risk_factors": _json_string(risk_factors, empty="[]"),
        "final_agreement": _json_string(payment_payload.get("final_agreement"), empty=""),
        "conditional_terms": _json_string(payment_payload.get("conditional_terms"), empty=""),
        "payment_type": _string_value(payment_payload.get("payment_type") or "CARD"),
        "base_amount": _string_value(float(payment.base_amount or 0)),
        "deliberation_result": _json_string(payment_payload.get("deliberation_result"), empty=""),
        "contract_id": _string_value(payment_payload.get("contract_id")),
        "contract_terms": _json_string(payment_payload.get("contract_terms"), empty=""),
        "payment_code": _string_value(payment.external_payment_code or payment_payload.get("payment_code")),
        "additional_fees": _json_string(additional_fees, empty="{}"),
        "deposit_amount": _string_value(float(payment.deposit_amount or 0)),
        "civic_seed_contribution": _string_value(float(payment_payload.get("civic_seed_contribution") or 0.0)),
    }


def _build_contract_json(payment: EventPayment, event, user: User, space: Space) -> dict[str, Any]:
    payment_payload = payment.external_payment_payload if isinstance(payment.external_payment_payload, dict) else {}
    now_iso = _now_iso()
    operation_fee = float(payment.community_operation_fee_amount or 0)
    fee_rate_total = max(float(config.PLATFORM_FEE_RATE) + float(config.COMMUNITY_CONTRIBUTION_RATE), 1.0)
    platform_fee = round(operation_fee * (float(config.PLATFORM_FEE_RATE) / fee_rate_total), 2)
    community_fund = round(operation_fee - platform_fee, 2)

    def _as_string_list(value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item) for item in value if item is not None and str(item).strip()]
        if isinstance(value, dict):
            items: list[str] = []
            for key, item in value.items():
                if item is None or item == "":
                    continue
                if isinstance(item, (list, dict)):
                    items.append(f"{key}: {item}")
                else:
                    items.append(str(item))
            return items
        text = str(value).strip()
        return [text] if text else []

    def _compact(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: _compact(item) for key, item in value.items() if item is not None}
        if isinstance(value, list):
            return [_compact(item) for item in value if item is not None]
        return value

    def _amount_string(value: Any) -> str:
        try:
            return str(int(round(float(value or 0))))
        except (TypeError, ValueError):
            return "0"

    def _merge_string_defaults(value: Any, defaults: dict[str, str]) -> dict[str, str]:
        source = value if isinstance(value, dict) else {}
        return {
            key: str(source.get(key) or default)
            for key, default in defaults.items()
        }

    time_label = ""
    if event.start_time and event.end_time:
        time_label = f"{event.start_time}-{event.end_time}"
    elif isinstance(event.time_slots, list) and event.time_slots:
        time_label = ", ".join(str(slot) for slot in event.time_slots if slot)
    elif event.time_slots:
        time_label = str(event.time_slots)

    conditions = _as_string_list(payment_payload.get("conditional_terms"))
    if not conditions:
        if event.categories:
            conditions.extend([f"활동 유형: {category}" for category in event.categories if category])
        if event.equipment_types:
            conditions.extend([f"사용 장비: {equipment}" for equipment in event.equipment_types if equipment])
        if event.food_policy:
            conditions.append(f"음식 정책: {event.food_policy}")
        if event.noise_level:
            conditions.append(f"소음 수준: {event.noise_level}")
        if event.alcohol_policy:
            conditions.append(f"음주 정책: {event.alcohol_policy}")
    if not conditions:
        conditions.append("공간 이용 규칙 및 이벤트 승인 조건 준수")

    organizer_promises = _as_string_list(payment_payload.get("organizer_promises"))
    if not organizer_promises:
        organizer_promises = [
            "공간 이용 규칙 및 승인 조건을 준수합니다.",
            "이벤트 종료 후 공간을 원상 복구합니다.",
        ]
        if event.special_requests:
            organizer_promises.append(f"특별 요청/운영 메모: {event.special_requests}")

    risk_distribution = _as_string_list(payment_payload.get("risk_distribution"))
    if not risk_distribution:
        risk_distribution = [
            f"리스크 스코어: {_extract_event_risk_score(event):g}",
            f"검토 상태: {event.proposal_check_status or event.lifecycle_status or event.status}",
        ]

    community_peer_group = _as_string_list(payment_payload.get("community_peer_group"))
    if not community_peer_group:
        community_peer_group = ["필요 시 공간 운영자 또는 피어 그룹 검토 결과를 따릅니다."]

    location = str(space.address or "")
    address_detail = str(getattr(space, "address_detail", None) or "").strip()
    if address_detail and address_detail not in location:
        location = f"{location} {address_detail}".strip()

    usage_guidelines = _merge_string_defaults(
        payment_payload.get("usage_guidelines"),
        {
            "power": "공간 전력 및 장비 사용 기준을 준수합니다.",
            "access": "이벤트 시작 전 예약/계약 조건에 따라 공간을 이용합니다.",
            "emergency": "긴급 상황 발생 시 119 또는 공간 관리자에게 즉시 연락합니다.",
            "restoration": "이벤트 종료 후 공간을 원상 복구합니다.",
        },
    )
    emergency_contacts = _merge_string_defaults(
        payment_payload.get("emergency_contacts"),
        {
            "fire": "119",
            "emergency": "119",
            "organizer": str(user.nickname or user.email or ""),
            "space_manager": str(payment_payload.get("space_manager_contact") or "공간 관리자"),
        },
    )

    contract_json = {
        "id": str(payment.id),
        "booking_code": str(payment.payment_reference or f"BK-{payment.id}"),
        "contract_id": str(payment_payload.get("contract_id") or f"C-{payment.id}"),
        "contract_type": str(payment_payload.get("contract_type") or "CONDITIONAL"),
        "contract_status": str(payment_payload.get("contract_status") or "SIGNED"),
        "contract_terms": {
            "conditions": conditions,
            "rule_version": str(payment_payload.get("rule_version") or "WESHARING_EVENT_PAYMENT_V1"),
            "event_overview": {
                "date": str(event.activity_date or ""),
                "time": time_label,
                "teams": str(event.expected_participants or 0),
                "location": location,
                "organizer": str(user.nickname or user.email or ""),
                "event_name": str(event.title or ""),
                "trust_level": str(payment_payload.get("trust_level") or "0"),
                "participant_level": str(payment_payload.get("participant_level") or "Level 0"),
            },
            "payment_details": {
                "total": _amount_string(payment.final_amount),
                "currency": payment.currency,
                "final_amount": _amount_string(payment.final_amount),
                "platform_fee": _amount_string(platform_fee),
                "community_fund": _amount_string(community_fund),
                "trust_discount": _amount_string(payment.level_discount_amount),
                "space_usage_fee": _amount_string(payment.base_amount),
            },
            "promises_and_conditions": {
                "organizer": organizer_promises,
                "risk_distribution": risk_distribution,
                "community_peer_group": community_peer_group,
            },
        },
        "contract_generated_at": str(payment_payload.get("contract_generated_at") or now_iso),
        "contract_signed_at": str(payment_payload.get("contract_signed_at") or now_iso),
        "qr_access_code": str(payment_payload.get("qr_access_code") or payment.payment_reference or f"BK-{payment.id}"),
        "usage_guidelines": usage_guidelines,
        "emergency_contacts": emergency_contacts,
    }
    return _compact(contract_json)


@traced_payment_proof
async def create_contract_and_issue_usage_proof(payment_id: int) -> None:
    async with AsyncSessionLocal() as session:
        stmt = (
            select(EventPayment)
            .where(EventPayment.id == payment_id, EventPayment.deleted_at.is_(None))
            .options(
                selectinload(EventPayment.event).selectinload(Event.space).selectinload(Space.space_images),
                selectinload(EventPayment.event).selectinload(Event.deliberation),
                selectinload(EventPayment.user),
            )
            .with_for_update()
        )
        with stage("db_load_lock"):
            result = await session.execute(stmt)
        payment = result.scalar_one_or_none()
        if not payment or not payment.event or not payment.user:
            emit("payment_proof_skip", reason="payment_context_missing")
            logger.warning("사용증명/계약 생성 대상 결제를 찾을 수 없습니다. payment_id=%s", payment_id)
            return

        event = payment.event
        user = payment.user
        space = event.space
        if not space:
            emit("payment_proof_skip", reason="space_missing")
            logger.warning("사용증명/계약 생성 대상 공간이 없습니다. payment_id=%s", payment_id)
            return

        payload = dict(payment.external_payment_payload or {})
        existing_contract = payload.get("did_contract") if isinstance(payload.get("did_contract"), dict) else None
        existing_usage_proof = payload.get("did_usage_proof") if isinstance(payload.get("did_usage_proof"), dict) else None
        contract_succeeded = bool(existing_contract and existing_contract.get("success") is True)
        usage_proof_succeeded = bool(existing_usage_proof and existing_usage_proof.get("success") is True)

        # 결제 완료 후 FE 재시도 또는 중복 background task가 발생해도 이미 발급한 계약/증명은 다시 만들지 않는다.
        if contract_succeeded and usage_proof_succeeded:
            emit("payment_proof_skip", reason="already_completed")
            logger.info("사용증명/계약이 이미 발급되어 재발급을 건너뜁니다. payment_id=%s", payment_id)
            return

        if config.DID_OUTAGE_BYPASS_ENABLED:
            emit("payment_proof_skip", reason="outage_bypass")
            if not contract_succeeded:
                payload["did_contract"] = _outage_result("contract")
            if not usage_proof_succeeded:
                payload["did_usage_proof"] = _outage_result("usage_issue")
            payment.external_payment_payload = payload
            with stage("db_commit"):
                await session.commit()
            logger.info("DID_OUTAGE_DEFERRED operation=usage_issue payment_id=%s", payment_id)
            return

        if not user.did_id:
            emit("payment_proof_skip", reason="holder_did_missing")
            payload["did_usage_proof"] = {
                "requested_at": _now_iso(),
                "success": False,
                "status": "skipped",
                "code": "SOURCE_HOLDER_DID_MISSING",
                "message": translate("did.proposer_missing.usage_proof"),
                "message_i18n": translations("did.proposer_missing.usage_proof"),
            }
            payload["did_contract"] = {
                "requested_at": _now_iso(),
                "success": False,
                "status": "skipped",
                "code": "SOURCE_HOLDER_DID_MISSING",
                "message": translate("did.proposer_missing.contract"),
                "message_i18n": translations("did.proposer_missing.contract"),
            }
            payment.external_payment_payload = payload
            with stage("db_commit"):
                await session.commit()
            return

        if contract_succeeded:
            contract_result = existing_contract
        else:
            contract_request = {
                "payload": {
                    "issuerDid": config.DID_ISSUER_DID,
                    "sourceHolderDid": user.did_id,
                    "contractJson": _build_contract_json(payment, event, user, space),
                },
            }
            with stage("contract"):
                contract_status_code, contract_body = await create_authledger_contract(
                    contract_request,
                    timeout=config.DID_PAYMENT_CONTRACT_TIMEOUT_SEC,
                )
            contract_result = _result_payload(contract_request, contract_status_code, contract_body)
            payload["did_contract"] = contract_result

        if contract_result["success"] and not usage_proof_succeeded:
            usage_credential = _build_usage_credential(payment, event, user, space)
            usage_request = {
                "issuerDid": config.DID_ISSUER_DID,
                "sourceHolderDid": user.did_id,
                "targetHolderDid": "",
                "payload": {
                    "issueType": "1",
                    "scType": LEGACY_SC_TYPE_USAGE,
                    "credential": usage_credential,
                },
            }
            with stage("usage_proof"):
                usage_status_code, usage_body, attempt_count = await _issue_usage_proof_with_retry(usage_request)
            usage_result = _result_payload(usage_request, usage_status_code, usage_body)
            usage_result["attempt_count"] = attempt_count
            payload["did_usage_proof"] = usage_result
        elif not contract_result["success"]:
            payload["did_usage_proof"] = _skipped_payload(
                "CONTRACT_CREATE_FAILED",
                "계약 생성이 성공하지 않아 사용증명 발급을 건너뜁니다.",
            )

        emit("payment_proof_result", contract_succeeded=contract_result["success"],
             usage_proof_succeeded=bool(payload.get("did_usage_proof", {}).get("success")),
             usage_proof_skipped=not contract_result["success"])
        payment.external_payment_payload = payload
        with stage("db_commit"):
            await session.commit()


async def verify_usage_proof_for_event_user(event_id: int, user_id: int, *, db: AsyncSession | None = None) -> dict[str, Any]:
    # QR owns the policy lock; a second session would wait on that same lock
    # when the payment metadata UPDATE fires the policy trigger.
    async with (AsyncSessionLocal() if db is None else nullcontext(db)) as session:
        stmt = (
            select(EventPayment)
            .where(
                EventPayment.event_id == event_id,
                EventPayment.user_id == user_id,
                EventPayment.status == "COMPLETED",
                EventPayment.deleted_at.is_(None),
            )
            .options(
                selectinload(EventPayment.event).selectinload(Event.space),
                selectinload(EventPayment.event).selectinload(Event.deliberation),
                selectinload(EventPayment.user),
            )
            .order_by(EventPayment.created_at.desc())
        )
        result = await session.execute(stmt)
        payment = result.scalar_one_or_none()
        if not payment or not payment.event or not payment.user:
            return _skipped_payload(
                "COMPLETED_USAGE_PAYMENT_NOT_FOUND",
                "검증 대상 사용자 기준 완료된 사용증명 결제를 찾을 수 없어 검증을 건너뜁니다.",
            )

        event = payment.event
        user = payment.user
        space = event.space
        if user.deleted_at is not None or event.deleted_at is not None or event.status == "cancelled" or event.lifecycle_status == "CANCELLED":
            return _skipped_payload("USAGE_EVENT_UNAVAILABLE", "탈퇴한 사용자 또는 취소·삭제된 이벤트입니다.")
        if config.DID_OUTAGE_BYPASS_ENABLED and space:
            return _outage_result("verify", accepted=True)
        if not user.did_id:
            return _skipped_payload(
                "SOURCE_HOLDER_DID_MISSING",
                "검증 대상 사용자 DID가 없어 사용증명 검증을 수행할 수 없습니다.",
            )
        if not space:
            return _skipped_payload(
                "SPACE_NOT_FOUND",
                "사용증명 검증 대상 공간을 찾을 수 없습니다.",
            )

        payload = dict(payment.external_payment_payload or {})
        usage_result = payload.get("did_usage_proof")
        if not isinstance(usage_result, dict) or usage_result.get("success") is not True:
            return _skipped_payload(
                "USAGE_PROOF_NOT_ISSUED",
                "성공한 사용증명 발급 이력이 없어 검증을 건너뜁니다.",
            )

        issued_body = usage_result.get("response_body")
        credential = _build_usage_credential(payment, event, user, space)
        verify_result = await _verify_issued_credential(
            user.did_id,
            issued_body,
            credential,
        )
        payload["did_usage_verify_at_entry"] = verify_result
        payment.external_payment_payload = payload
        if db is None:
            await session.commit()
        else:
            await session.flush()
        return verify_result


async def revoke_usage_proof(payment_id: int, reason: str | None = None) -> None:
    async with AsyncSessionLocal() as session:
        stmt = (
            select(EventPayment)
            .where(EventPayment.id == payment_id, EventPayment.deleted_at.is_(None))
            .options(selectinload(EventPayment.user))
        )
        result = await session.execute(stmt)
        payment = result.scalar_one_or_none()
        if not payment or not payment.user:
            logger.warning("증명 폐기 대상 결제를 찾을 수 없습니다. payment_id=%s", payment_id)
            return

        await _revoke_usage_proof_for_payment(session, payment, reason)


async def revoke_usage_proofs_for_event(event_id: int, reason: str | None = None) -> None:
    async with AsyncSessionLocal() as session:
        stmt = (
            select(EventPayment)
            .where(
                EventPayment.event_id == event_id,
                EventPayment.deleted_at.is_(None),
            )
            .options(selectinload(EventPayment.user))
        )
        result = await session.execute(stmt)
        payments = result.scalars().all()
        if not payments:
            logger.info("이벤트 사용증명 폐기 대상 결제가 없습니다. event_id=%s", event_id)
            return

        for payment in payments:
            await _revoke_usage_proof_for_payment(session, payment, reason)


async def _revoke_usage_proof_for_payment(session, payment: EventPayment, reason: str | None = None) -> None:
    user = payment.user
    payload = dict(payment.external_payment_payload or {})
    if not user:
        payload["did_revoke"] = _skipped_payload(
            "USER_NOT_FOUND",
            "증명 폐기 대상 사용자를 찾을 수 없습니다.",
            reason=reason,
        )
        payment.external_payment_payload = payload
        await session.commit()
        return

    usage_result = payload.get("did_usage_proof")
    if not isinstance(usage_result, dict) or usage_result.get("success") is not True:
        payload["did_revoke"] = _skipped_payload(
            "USAGE_PROOF_NOT_ISSUED",
            "성공한 사용증명 발급 이력이 없어 증명 폐기를 건너뜁니다.",
            reason=reason,
        )
        payment.external_payment_payload = payload
        await session.commit()
        return

    if not user.did_id:
        payload["did_revoke"] = {
            "requested_at": _now_iso(),
            "success": False,
            "status": "skipped",
            "code": "SOURCE_HOLDER_DID_MISSING",
            "message": translate("did.proposer_missing.revoke"),
            "message_i18n": translations("did.proposer_missing.revoke"),
            "reason": reason,
        }
        payment.external_payment_payload = payload
        await session.commit()
        return

    revoke_result = await _revoke_holder_vc(user.did_id, _usage_vc_type_from_proof(usage_result), reason)
    payload["did_revoke"] = revoke_result
    payment.external_payment_payload = payload
    await session.commit()


issue_usage_proof_and_contract = create_contract_and_issue_usage_proof
