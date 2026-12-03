from fastapi import APIRouter, Depends, HTTPException

from app.config.base_config import config
from app.middlewares.auth import require_auth
from app.schemas.did import (
    DIDCreateContractRequest,
    DIDCreateContractResponse,
    DIDIssueCredentialRequest,
    DIDIssueCredentialResponse,
    DIDRevokeCredentialRequest,
    DIDRevokeCredentialResponse,
    DIDVerifyPresentationRequest,
    DIDVerifyPresentationResponse,
)
from app.services.authledger_client import authledger_response_succeeded, create_authledger_contract, issue_authledger_vc, revoke_authledger_vc, verify_authledger_vp

router = APIRouter(prefix="/did")

LEGACY_SC_TYPE_BY_VC_TYPE = {
    "1": "3",
    "2": "4",
    "658": "5",
}


def _authledger_verified(status_code: int, data) -> bool:
    return authledger_response_succeeded(status_code, data)


@router.post(
    "/credentials/issue",
    response_model=DIDIssueCredentialResponse,
    tags=["did"],
    openapi_extra={"summary": "DID VC 발급 (DID 서비스 연동, 발급은 scType 3/4/5로 구분)"},
)
async def issue_did_credential(
    request: DIDIssueCredentialRequest,
    _user=Depends(require_auth),
):
    request_body = {
        "issuerDid": request.issuer_did or config.DID_ISSUER_DID,
        "sourceHolderDid": request.source_holder_did,
        "targetHolderDid": request.target_holder_did,
        "payload": {
            "credential": request.credential,
            "issueType": request.issue_type,
            # Authledger 발급은 scType으로 구분한다. vcType은 발급 응답에서만 사용한다.
            "scType": request.sc_type or LEGACY_SC_TYPE_BY_VC_TYPE.get(request.vc_type),
        },
    }
    if request.did_method:
        request_body["payload"]["didMethod"] = request.did_method
    if request.request_key:
        request_body["payload"]["requestKey"] = request.request_key

    status_code, data = await issue_authledger_vc(request_body)
    success = authledger_response_succeeded(status_code, data)
    if not success:
        raise HTTPException(status_code=502 if status_code == -1 or 200 <= status_code < 300 else status_code, detail=data)

    return DIDIssueCredentialResponse(success=True, status_code=status_code, data=data if isinstance(data, dict) else {"raw": data})


@router.post(
    "/presentations/verify",
    response_model=DIDVerifyPresentationResponse,
    tags=["did"],
    openapi_extra={"summary": "DID VP 검증 (DID 서비스 연동)"},
)
async def verify_did_presentation(
    request: DIDVerifyPresentationRequest,
    _user=Depends(require_auth),
):
    request_body = {
        "verfierDid": request.verifier_did or config.DID_ISSUER_DID,
        "sourceHolderDid": request.source_holder_did,
        "payload": {
            "proofs": [proof.model_dump(exclude_none=True) for proof in request.proofs],
        },
    }
    status_code, data = await verify_authledger_vp(request_body)
    if not (200 <= status_code < 300):
        raise HTTPException(status_code=502 if status_code == -1 else status_code, detail=data)

    return DIDVerifyPresentationResponse(
        success=True,
        status_code=status_code,
        verified=_authledger_verified(status_code, data),
        data=data if isinstance(data, dict) else {"raw": data},
    )


@router.post(
    "/credentials/revoke",
    response_model=DIDRevokeCredentialResponse,
    tags=["did"],
    openapi_extra={"summary": "DID VC 폐기 (DID 서비스 연동)"},
)
async def revoke_did_credential(
    request: DIDRevokeCredentialRequest,
    _user=Depends(require_auth),
):
    request_body = {
        "issuerDid": request.issuer_did or config.DID_ISSUER_DID,
        "sourceHolderDid": request.source_holder_did,
        "payload": {
            "vcType": request.vc_type,
        },
    }
    status_code, data = await revoke_authledger_vc(request_body)
    if not authledger_response_succeeded(status_code, data):
        raise HTTPException(status_code=502 if status_code == -1 or 200 <= status_code < 300 else status_code, detail=data)
    return DIDRevokeCredentialResponse(success=True, status_code=status_code, data=data if isinstance(data, dict) else {"raw": data})


@router.post(
    "/contracts/create",
    response_model=DIDCreateContractResponse,
    tags=["did"],
    openapi_extra={"summary": "DID 계약 생성 (DID 서비스 연동)"},
)
async def create_did_contract(
    request: DIDCreateContractRequest,
    _user=Depends(require_auth),
):
    request_body = {
        "payload": {
            "issuerDid": request.issuer_did or config.DID_ISSUER_DID,
            "sourceHolderDid": request.source_holder_did,
            "contractJson": request.contract_json,
        },
    }
    request_body["payload"]["contractJson"].setdefault("booking_code", request.booking_code)
    status_code, data = await create_authledger_contract(request_body)
    if not authledger_response_succeeded(status_code, data):
        raise HTTPException(status_code=502 if status_code == -1 or 200 <= status_code < 300 else status_code, detail=data)
    return DIDCreateContractResponse(success=True, status_code=status_code, data=data if isinstance(data, dict) else {"raw": data})
