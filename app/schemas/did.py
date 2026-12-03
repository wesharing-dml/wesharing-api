from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class DIDProofItem(BaseModel):
    credentialId: Optional[str] = Field(default=None, description="Deprecated. DID 서비스 v3.1 검증 명세에서는 필수 아님")
    proofItem: List[str] = Field(default_factory=list, description="검증 proof item 목록")
    vcType: str = Field(..., description="VC 타입")


class DIDIssueCredentialRequest(BaseModel):
    issuer_did: Optional[str] = Field(default=None, description="Issuer DID. 미입력 시 서버 기본값 사용")
    source_holder_did: str = Field(default="", description="source holder DID")
    target_holder_did: str = Field(default="", description="target holder DID")
    verifier_did: Optional[str] = Field(default=None, description="Verifier DID. 미입력 시 서버 기본값 사용")
    request_key: Optional[str] = Field(default=None, description="외부 연동 요청 키")
    did_method: Optional[str] = Field(default=None, description="DID Method")
    issue_type: str = Field(default="1", description="DID 서비스 issueType")
    vc_type: Literal["1", "2", "658"] = Field(
        default="1",
        description="발급 scType 유추용 내부 구분값입니다. DID 서비스 발급 요청 payload에는 포함하지 않습니다.",
    )
    sc_type: Optional[Literal["3", "4", "5"]] = Field(
        default=None,
        description="DID 서비스 발급 구분값. 3: 가입증명, 4: 공간소유증명, 5: 이벤트 사용증명",
    )
    credential: Dict[str, Any] = Field(default_factory=dict, description="VC credential payload")


class DIDIssueCredentialResponse(BaseModel):
    success: bool
    status_code: int
    data: Dict[str, Any] = Field(default_factory=dict)


class DIDVerifyPresentationRequest(BaseModel):
    issuer_did: Optional[str] = Field(default=None, description="Issuer DID. 미입력 시 서버 기본값 사용")
    source_holder_did: str = Field(default="", description="source holder DID")
    target_holder_did: str = Field(default="", description="target holder DID")
    verifier_did: Optional[str] = Field(default=None, description="Verifier DID. 미입력 시 서버 기본값 사용")
    vc_type: str = Field(..., description="VC type")
    proofs: List[DIDProofItem] = Field(default_factory=list, description="Proof 목록")


class DIDVerifyPresentationResponse(BaseModel):
    success: bool
    status_code: int
    verified: bool
    data: Dict[str, Any] = Field(default_factory=dict)


class DIDRevokeCredentialRequest(BaseModel):
    issuer_did: Optional[str] = Field(default=None, description="Issuer DID. 미입력 시 서버 기본값 사용")
    source_holder_did: str = Field(default="", description="source holder DID")
    target_holder_did: str = Field(default="", description="target holder DID")
    verifier_did: Optional[str] = Field(default=None, description="Verifier DID. 미입력 시 서버 기본값 사용")
    vc_type: int = Field(..., description="폐기할 VC 타입")


class DIDRevokeCredentialResponse(BaseModel):
    success: bool
    status_code: int
    data: Dict[str, Any] = Field(default_factory=dict)


class DIDCreateContractRequest(BaseModel):
    issuer_did: Optional[str] = Field(default=None, description="Issuer DID. 미입력 시 서버 기본값 사용")
    source_holder_did: str = Field(default="", description="source holder DID")
    booking_code: str = Field(..., description="예약/결제 식별 코드")
    contract_json: Dict[str, Any] = Field(default_factory=dict, description="스마트컨트랙트 생성용 계약 상세 JSON")
    holder_address: Optional[str] = Field(default=None, description="Deprecated. DID 서비스 v3.1 계약 생성 명세에서는 사용하지 않음")
    holder_pkey: Optional[str] = Field(default=None, description="Deprecated. DID 서비스 v3.1 계약 생성 명세에서는 사용하지 않음")


class DIDCreateContractResponse(BaseModel):
    success: bool
    status_code: int
    data: Dict[str, Any] = Field(default_factory=dict)
