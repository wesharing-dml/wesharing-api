"""
API 응답 코드·메시지 정형화 (code + content).

원칙:
- 서비스 레이어에서 발생하는 비즈니스/검증 오류는 code로 식별한다.
- code 문자열은 의미 있는 영문 식별자(예: REGISTER_SUCCESS)로 관리한다.
- content는 FE 표시용 기본 메시지다.
"""
from __future__ import annotations

from typing import Dict, Any
from dataclasses import dataclass


@dataclass(frozen=True)
class ResponseCode:
    """단일 응답 코드 (code + content)."""
    code: str
    content: str

    def to_message(self, **extra: Any) -> Dict[str, Any]:
        """응답용 message 딕셔너리 생성. code, content 포함, extra 키는 그대로 추가."""
        out: Dict[str, Any] = {"code": self.code, "content": self.content}
        out.update(extra)
        return out


def message_with_code(code: ResponseCode, **extra: Any) -> Dict[str, Any]:
    """ResponseCode로 message 딕셔너리 생성 (code, content + 선택 필드)."""
    return code.to_message(**extra)


class ResponseCodes:
    """모듈별 응답 코드 모음 (한 파일에서 관리)."""

    # --- 공통 ---
    class Common:
        SERVER_ERROR = ResponseCode("INTERNAL_SERVER_ERROR", "서버 오류가 발생했습니다.")
        INVALID_REQUEST = ResponseCode("INVALID_REQUEST", "입력 데이터가 올바르지 않습니다.")
        NOT_FOUND = ResponseCode("NOT_FOUND", "요청한 리소스를 찾을 수 없습니다.")
        CONFLICT = ResponseCode("CONFLICT", "현재 상태와 충돌하는 요청입니다.")
        UPSTREAM_ERROR = ResponseCode("UPSTREAM_ERROR", "외부 연동 처리 중 오류가 발생했습니다.")
        FORBIDDEN = ResponseCode("FORBIDDEN", "권한이 없습니다.")

    # --- 인증 ---
    class Auth:
        AUTH_REQUIRED = ResponseCode("AUTH_REQUIRED", "인증이 필요합니다.")
        INVALID_TOKEN = ResponseCode("INVALID_TOKEN", "유효하지 않은 토큰입니다.")
        TOKEN_EXPIRED = ResponseCode("TOKEN_EXPIRED", "토큰이 만료되었습니다.")

    # --- 공간 ---
    class Space:
        REGISTER_SUCCESS = ResponseCode("REGISTER_SUCCESS", "공간등록에 성공했습니다.")
        REGISTER_FAILED = ResponseCode("REGISTER_FAILED", "공간등록에 실패 했습니다.")
        DUPLICATE_ADDRESS_PENDING_REVIEW = ResponseCode(
            "SPACE_DUPLICATE_ADDRESS_PENDING_REVIEW",
            "동일 주소의 운영 중 공간이 확인되어 관리자 검토가 필요합니다. 고객센터로 문의해 주세요.",
        )
        REGISTER_SUCCESS_NEXT = ResponseCode(
            "REGISTER_SUCCESS_NEXT",
            "이제 공간을 더 잘 설명할 수 있는 추가 정보를 몇 가지만 여쭤볼게요.\n"
            "이 정보는 공간을 찾는 분들이 원하는 곳을 정확히 찾을 수 있도록 도와줍니다.\n"
            "**첫 번째 질문입니다.**\n이 공간의 성격은 어떤가요?",
        )

        NOT_FOUND = ResponseCode("SPACE_NOT_FOUND", "공간을 찾을 수 없습니다.")
        SERVER_ERROR = ResponseCode("SPACE_SERVER_ERROR", "서버 오류가 발생했습니다.")
        REQUIRED_FIELDS_MISSING = ResponseCode("REQUIRED_FIELDS_MISSING", "필수 항목을 모두 입력해주세요.")
        DRAFT_SAVED = ResponseCode("DRAFT_SAVED", "임시저장되었습니다.")
        DRAFT_FORBIDDEN = ResponseCode("DRAFT_FORBIDDEN", "해당 공간을 수정할 수 없습니다.")
        NO_SEARCH_RESULTS = ResponseCode("NO_SEARCH_RESULTS", "검색 결과가 없습니다.")
        DELETE_SUCCESS = ResponseCode("DELETE_SUCCESS", "공간이 삭제되었습니다.")
        DELETE_FORBIDDEN = ResponseCode("DELETE_FORBIDDEN", "해당 공간을 삭제할 수 없습니다.")
        RULES_SAVED = ResponseCode("RULES_SAVED", "규칙이 저장되었습니다.")
        RULES_FORBIDDEN = ResponseCode("RULES_FORBIDDEN", "해당 공간의 규칙을 수정할 수 없습니다.")

    # --- 사용자 ---
    class User:
        EMAIL_ALREADY_REGISTERED = ResponseCode("EMAIL_ALREADY_REGISTERED", "이미 가입된 이메일입니다. 로그인을 시도해주세요.")
        SEND_VERIFICATION_FAILED = ResponseCode("SEND_VERIFICATION_FAILED", "이메일 발송에 실패했습니다")
        VERIFICATION_SENT = ResponseCode("VERIFICATION_SENT", "인증코드가 발송되었습니다")
        EMAIL_VERIFY_AGAIN = ResponseCode("EMAIL_VERIFY_AGAIN", "이메일을 다시 확인해주세요.")
        INVALID_REQUEST = ResponseCode("USER_INVALID_REQUEST", "요청이 올바르지 않습니다.")
        INVALID_CODE = ResponseCode("INVALID_CODE", "인증코드가 올바르지 않거나 만료되었습니다.")
        SERVER_ERROR = ResponseCode("USER_SERVER_ERROR", "서버 오류가 발생했습니다.")
        INVALID_EMAIL_FORMAT = ResponseCode("INVALID_EMAIL_FORMAT", "올바른 이메일 형식이 아닙니다.")
        KAKAO_CONFIGURATION_MISSING = ResponseCode("KAKAO_CONFIGURATION_MISSING", "카카오 로그인 환경 설정이 완료되지 않았습니다.")
        KAKAO_REDIRECT_URI_MISMATCH = ResponseCode("KAKAO_REDIRECT_URI_MISMATCH", "카카오 로그인 redirect URI가 서버 설정과 일치하지 않습니다.")
        KAKAO_TOKEN_EXCHANGE_FAILED = ResponseCode("KAKAO_TOKEN_EXCHANGE_FAILED", "카카오 로그인 인증 처리에 실패했습니다.")
        KAKAO_USER_INFO_FAILED = ResponseCode("KAKAO_USER_INFO_FAILED", "카카오 사용자 정보를 확인하지 못했습니다.")
        KAKAO_EMAIL_REQUIRED = ResponseCode("KAKAO_EMAIL_REQUIRED", "카카오 로그인에 필요한 이메일 동의가 필요합니다.")
        KAKAO_ACCOUNT_CONFLICT = ResponseCode("KAKAO_ACCOUNT_CONFLICT", "카카오 계정 연결 정보가 기존 계정과 충돌합니다.")
        NAVER_CONFIGURATION_MISSING = ResponseCode("NAVER_CONFIGURATION_MISSING", "네이버 로그인 환경 설정이 완료되지 않았습니다.")
        NAVER_REDIRECT_URI_MISMATCH = ResponseCode("NAVER_REDIRECT_URI_MISMATCH", "네이버 로그인 callback URL이 서버 설정과 일치하지 않습니다.")
        NAVER_TOKEN_EXCHANGE_FAILED = ResponseCode("NAVER_TOKEN_EXCHANGE_FAILED", "네이버 로그인 인증 처리에 실패했습니다.")
        NAVER_USER_INFO_FAILED = ResponseCode("NAVER_USER_INFO_FAILED", "네이버 사용자 정보를 확인하지 못했습니다.")
        NAVER_EMAIL_REQUIRED = ResponseCode("NAVER_EMAIL_REQUIRED", "네이버 로그인에 필요한 이메일 동의가 필요합니다.")
        NAVER_ACCOUNT_CONFLICT = ResponseCode("NAVER_ACCOUNT_CONFLICT", "네이버 계정 연결 정보가 기존 계정과 충돌합니다.")
        NAVER_EMAIL_ACCOUNT_CONFLICT = ResponseCode("NAVER_EMAIL_ACCOUNT_CONFLICT", "동일 이메일의 네이버 계정 연결 정보를 확인할 수 없습니다.")
        GOOGLE_CONFIGURATION_MISSING = ResponseCode("GOOGLE_CONFIGURATION_MISSING", "Google 로그인 환경 설정이 완료되지 않았습니다.")
        GOOGLE_REDIRECT_URI_MISMATCH = ResponseCode("GOOGLE_REDIRECT_URI_MISMATCH", "Google 로그인 redirect URI가 서버 설정과 일치하지 않습니다.")
        GOOGLE_TOKEN_EXCHANGE_FAILED = ResponseCode("GOOGLE_TOKEN_EXCHANGE_FAILED", "Google 로그인 인증 처리에 실패했습니다.")
        GOOGLE_USER_INFO_FAILED = ResponseCode("GOOGLE_USER_INFO_FAILED", "Google 사용자 정보를 확인하지 못했습니다.")
        GOOGLE_EMAIL_REQUIRED = ResponseCode("GOOGLE_EMAIL_REQUIRED", "Google 로그인에 필요한 이메일 동의가 필요합니다.")
        GOOGLE_ACCOUNT_CONFLICT = ResponseCode("GOOGLE_ACCOUNT_CONFLICT", "Google 계정 연결 정보가 기존 계정과 충돌합니다.")
        GOOGLE_EMAIL_ACCOUNT_CONFLICT = ResponseCode("GOOGLE_EMAIL_ACCOUNT_CONFLICT", "동일 이메일의 Google 계정 연결 정보를 확인할 수 없습니다.")

    # --- 세션 ---
    class Session:
        SERVER_ERROR = ResponseCode("SESSION_SERVER_ERROR", "서버 오류가 발생했습니다.")

    # --- 채팅 ---
    class Chat:
        SERVER_ERROR = ResponseCode("CHAT_SERVER_ERROR", "요청 처리 중 오류가 발생했습니다.")
        RETRY_MESSAGE = ResponseCode("RETRY_MESSAGE", "다시 시도해주세요.")

    # --- 파일 ---
    class File:
        SERVER_ERROR = ResponseCode("FILE_SERVER_ERROR", "서버 오류가 발생했습니다.")

    # --- 사용자 매뉴얼 ---
    class Manual:
        NOT_FOUND = ResponseCode("MANUAL_NOT_FOUND", "매뉴얼을 찾을 수 없습니다.")
        STORAGE_UNAVAILABLE = ResponseCode("MANUAL_STORAGE_UNAVAILABLE", "매뉴얼 저장소에 일시적으로 접근할 수 없습니다.")

    # --- CS 문의 ---
    class CSInquiry:
        TYPE_INVALID = ResponseCode("CS_INQUIRY_TYPE_INVALID", "유효하지 않은 문의 유형입니다.")
        STATUS_INVALID = ResponseCode("CS_INQUIRY_STATUS_INVALID", "유효하지 않은 문의 상태입니다.")
        NOT_FOUND = ResponseCode("CS_INQUIRY_NOT_FOUND", "문의 내역을 찾을 수 없습니다.")
        FORBIDDEN = ResponseCode("CS_INQUIRY_FORBIDDEN", "해당 문의에 접근 권한이 없습니다.")
        ADMIN_ONLY = ResponseCode("CS_INQUIRY_ADMIN_ONLY", "관리자만 수행할 수 있습니다.")
        CREATE_FAILED = ResponseCode("CS_INQUIRY_CREATE_FAILED", "문의 등록 중 오류가 발생했습니다.")
        LIST_FAILED = ResponseCode("CS_INQUIRY_LIST_FAILED", "문의 내역 조회 중 오류가 발생했습니다.")
        SEARCH_FAILED = ResponseCode("CS_INQUIRY_SEARCH_FAILED", "문의 검색 중 오류가 발생했습니다.")
        DETAIL_FAILED = ResponseCode("CS_INQUIRY_DETAIL_FAILED", "문의 상세 조회 중 오류가 발생했습니다.")
        PATCH_FAILED = ResponseCode("CS_INQUIRY_PATCH_FAILED", "문의 수정 중 오류가 발생했습니다.")
        DELETE_FAILED = ResponseCode("CS_INQUIRY_DELETE_FAILED", "문의 삭제 중 오류가 발생했습니다.")
        CATEGORIES_FETCH_FAILED = ResponseCode("CS_INQUIRY_CATEGORIES_FETCH_FAILED", "문의 유형 조회 중 오류가 발생했습니다.")

    # 서비스 전반에서 사용하는 에러 코드 사전
    ERROR_MAP: Dict[str, ResponseCode] = {
        # 인증/공통
        "AUTH_REQUIRED": Auth.AUTH_REQUIRED,
        "INVALID_TOKEN": Auth.INVALID_TOKEN,
        "TOKEN_EXPIRED": Auth.TOKEN_EXPIRED,
        "INVALID_REQUEST": Common.INVALID_REQUEST,
        "NOT_FOUND": Common.NOT_FOUND,
        "CONFLICT": Common.CONFLICT,
        "FORBIDDEN": Common.FORBIDDEN,
        "INTERNAL_SERVER_ERROR": Common.SERVER_ERROR,
        "UPSTREAM_ERROR": Common.UPSTREAM_ERROR,
        "KAKAO_CONFIGURATION_MISSING": User.KAKAO_CONFIGURATION_MISSING,
        "KAKAO_REDIRECT_URI_MISMATCH": User.KAKAO_REDIRECT_URI_MISMATCH,
        "KAKAO_TOKEN_EXCHANGE_FAILED": User.KAKAO_TOKEN_EXCHANGE_FAILED,
        "KAKAO_USER_INFO_FAILED": User.KAKAO_USER_INFO_FAILED,
        "KAKAO_EMAIL_REQUIRED": User.KAKAO_EMAIL_REQUIRED,
        "KAKAO_ACCOUNT_CONFLICT": User.KAKAO_ACCOUNT_CONFLICT,
        "NAVER_CONFIGURATION_MISSING": User.NAVER_CONFIGURATION_MISSING,
        "NAVER_REDIRECT_URI_MISMATCH": User.NAVER_REDIRECT_URI_MISMATCH,
        "NAVER_TOKEN_EXCHANGE_FAILED": User.NAVER_TOKEN_EXCHANGE_FAILED,
        "NAVER_USER_INFO_FAILED": User.NAVER_USER_INFO_FAILED,
        "NAVER_EMAIL_REQUIRED": User.NAVER_EMAIL_REQUIRED,
        "NAVER_ACCOUNT_CONFLICT": User.NAVER_ACCOUNT_CONFLICT,
        "NAVER_EMAIL_ACCOUNT_CONFLICT": User.NAVER_EMAIL_ACCOUNT_CONFLICT,
        "GOOGLE_CONFIGURATION_MISSING": User.GOOGLE_CONFIGURATION_MISSING,
        "GOOGLE_REDIRECT_URI_MISMATCH": User.GOOGLE_REDIRECT_URI_MISMATCH,
        "GOOGLE_TOKEN_EXCHANGE_FAILED": User.GOOGLE_TOKEN_EXCHANGE_FAILED,
        "GOOGLE_USER_INFO_FAILED": User.GOOGLE_USER_INFO_FAILED,
        "GOOGLE_EMAIL_REQUIRED": User.GOOGLE_EMAIL_REQUIRED,
        "GOOGLE_ACCOUNT_CONFLICT": User.GOOGLE_ACCOUNT_CONFLICT,
        "GOOGLE_EMAIL_ACCOUNT_CONFLICT": User.GOOGLE_EMAIL_ACCOUNT_CONFLICT,
        # 공간
        "SPACE_INVALID_MULTIPART_DATA": ResponseCode("SPACE_INVALID_MULTIPART_DATA", "data 필드는 유효한 JSON 문자열이어야 합니다."),
        "REQUIRED_FIELDS_MISSING": Space.REQUIRED_FIELDS_MISSING,
        "REGISTER_SUCCESS": Space.REGISTER_SUCCESS,
        "REGISTER_FAILED": Space.REGISTER_FAILED,
        "SPACE_DUPLICATE_ADDRESS_PENDING_REVIEW": Space.DUPLICATE_ADDRESS_PENDING_REVIEW,
        "REGISTER_SUCCESS_NEXT": Space.REGISTER_SUCCESS_NEXT,
        "DRAFT_SAVED": Space.DRAFT_SAVED,
        "DRAFT_FORBIDDEN": Space.DRAFT_FORBIDDEN,
        "NO_SEARCH_RESULTS": Space.NO_SEARCH_RESULTS,
        "DELETE_SUCCESS": Space.DELETE_SUCCESS,
        "DELETE_FORBIDDEN": Space.DELETE_FORBIDDEN,
        "RULES_SAVED": Space.RULES_SAVED,
        "RULES_FORBIDDEN": Space.RULES_FORBIDDEN,
        "SPACE_NOT_FOUND": ResponseCode("SPACE_NOT_FOUND", "공간을 찾을 수 없거나 삭제되었습니다."),
        # 이벤트
        "EVENT_NOT_FOUND": ResponseCode("EVENT_NOT_FOUND", "이벤트를 찾을 수 없습니다."),
        "EVENT_FORBIDDEN": ResponseCode("EVENT_FORBIDDEN", "이벤트 접근 권한이 없습니다."),
        "EVENT_PROPOSER_ONLY": ResponseCode("EVENT_PROPOSER_ONLY", "이벤트 제안자만 조회할 수 있습니다."),
        "EVENT_PATCH_FAILED": ResponseCode("EVENT_PATCH_FAILED", "이벤트 수정 중 오류가 발생했습니다."),
        "EVENT_PROPOSAL_FAILED": ResponseCode("EVENT_PROPOSAL_FAILED", "이벤트 제안 처리 중 오류가 발생했습니다."),
        "ALREADY_PARTICIPANT": ResponseCode("ALREADY_PARTICIPANT", "이미 해당 이벤트에 참여 중입니다."),
        "JOIN_FAILED": ResponseCode("JOIN_FAILED", "참여 처리 중 오류가 발생했습니다."),
        "QR_NOT_FOUND": ResponseCode("QR_NOT_FOUND", "유효하지 않거나 만료된 QR 코드입니다."),
        "EVENT_CHECKOUT_IMAGE_LIMIT": ResponseCode("EVENT_CHECKOUT_IMAGE_LIMIT", "체크아웃 사진은 최대 5장까지 업로드할 수 있습니다."),
        "EVENT_CHECKOUT_INVALID_DATA": ResponseCode("EVENT_CHECKOUT_INVALID_DATA", "체크아웃 데이터 형식이 올바르지 않습니다."),
        "EVENT_ALREADY_CHECKED_OUT": ResponseCode("EVENT_ALREADY_CHECKED_OUT", "이미 셀프 체크아웃이 완료되었습니다."),
        "EVENT_CHECKIN_REQUIRED": ResponseCode("EVENT_CHECKIN_REQUIRED", "체크인 완료 후 셀프 체크아웃을 제출할 수 있습니다."),
        "EVENT_ATTENDANCE_NOT_FOUND": ResponseCode("EVENT_ATTENDANCE_NOT_FOUND", "체크인/체크아웃 기록을 찾을 수 없습니다."),
        "ISSUE_NOT_FOUND": ResponseCode("ISSUE_NOT_FOUND", "이슈를 찾을 수 없습니다."),
        "ISSUE_FORBIDDEN": ResponseCode("ISSUE_FORBIDDEN", "이슈 처리 권한이 없습니다."),
        "ISSUE_NOT_FINALIZED": ResponseCode("ISSUE_NOT_FINALIZED", "아직 평가 가능한 상태가 아닙니다."),
        "INVALID_EVALUATION": ResponseCode("INVALID_EVALUATION", "만족 평가에는 불만족 사유를 입력할 수 없습니다."),
        "UNRESOLVABLE_REASON_REQUIRED": ResponseCode("UNRESOLVABLE_REASON_REQUIRED", "조치하지 못한 이유를 입력해야 합니다."),
        "RISK_ANALYSIS_RESULT_NOT_FOUND": ResponseCode("RISK_ANALYSIS_RESULT_NOT_FOUND", "저장된 리스크 분석 결과가 없습니다."),
        "PROPOSAL_CHECK_NOT_FOUND": ResponseCode("PROPOSAL_CHECK_NOT_FOUND", "저장된 제안 결과가 없습니다."),
        "PROPOSAL_CHECK_FETCH_FAILED": ResponseCode("PROPOSAL_CHECK_FETCH_FAILED", "제안 결과 조회 중 오류가 발생했습니다."),
        "REVIEW_FAILED": ResponseCode("REVIEW_FAILED", "리뷰 등록 중 오류가 발생했습니다."),
        "ALREADY_REVIEWED": ResponseCode("ALREADY_REVIEWED", "이미 해당 이벤트에 리뷰를 작성하셨습니다."),
        "NOT_PARTICIPANT": ResponseCode("NOT_PARTICIPANT", "해당 이벤트에 참여한 사용자만 수행할 수 있습니다."),
        # 숙의/피어
        "DELIBERATION_NOT_FOUND": ResponseCode("DELIBERATION_NOT_FOUND", "숙의를 찾을 수 없습니다."),
        "DELIBERATION_FORBIDDEN": ResponseCode("DELIBERATION_FORBIDDEN", "숙의 접근 권한이 없습니다."),
        "DELIBERATION_NOT_REQUIRED": ResponseCode("DELIBERATION_NOT_REQUIRED", "현재 이벤트는 숙의 생성이 필요한 상태가 아닙니다."),
        "DELIBERATION_ALREADY_EXISTS": ResponseCode("DELIBERATION_ALREADY_EXISTS", "이미 숙의가 생성되어 있습니다."),
        "DELIBERATION_CREATE_FAILED": ResponseCode("DELIBERATION_CREATE_FAILED", "숙의 생성 중 오류가 발생했습니다."),
        "DELIBERATION_FETCH_FAILED": ResponseCode("DELIBERATION_FETCH_FAILED", "숙의 조회 중 오류가 발생했습니다."),
        "LIGHT_REVIEW_QUEUE_FETCH_FAILED": ResponseCode("LIGHT_REVIEW_QUEUE_FETCH_FAILED", "경량 숙의 대기 목록 조회 중 오류가 발생했습니다."),
        "LIGHT_REVIEW_FETCH_FAILED": ResponseCode("LIGHT_REVIEW_FETCH_FAILED", "경량 숙의 상세 조회 중 오류가 발생했습니다."),
        "LIGHT_REVIEW_PROPOSAL_NOT_FOUND": ResponseCode("LIGHT_REVIEW_PROPOSAL_NOT_FOUND", "경량 숙의 제안서를 찾을 수 없습니다."),
        "LIGHT_REVIEW_PROPOSAL_FORBIDDEN": ResponseCode("LIGHT_REVIEW_PROPOSAL_FORBIDDEN", "제안서 보기 권한이 없습니다."),
        "LIGHT_REVIEW_PROPOSAL_FETCH_FAILED": ResponseCode("LIGHT_REVIEW_PROPOSAL_FETCH_FAILED", "경량 숙의 제안서 보기 조회 중 오류가 발생했습니다."),
        "NOT_LIGHT_DELIBERATION": ResponseCode("NOT_LIGHT_DELIBERATION", "경량 숙의 대상 이벤트가 아닙니다."),
        "LIGHT_ADJUSTMENT_SUBMIT_FAILED": ResponseCode("LIGHT_ADJUSTMENT_SUBMIT_FAILED", "경량 숙의 조정안 제출 중 오류가 발생했습니다."),
        "LIGHT_REVIEW_DECISION_FAILED": ResponseCode("LIGHT_REVIEW_DECISION_FAILED", "경량 숙의 검토 결정 중 오류가 발생했습니다."),
        "EVIDENCE_REQUEST_FETCH_FAILED": ResponseCode("EVIDENCE_REQUEST_FETCH_FAILED", "추가 증빙 요청 조회 중 오류가 발생했습니다."),
        "EVIDENCE_SUBMISSION_FAILED": ResponseCode("EVIDENCE_SUBMISSION_FAILED", "추가 증빙 제출 중 오류가 발생했습니다."),
        "PEER_EVIDENCE_REVIEW_FORBIDDEN": ResponseCode("PEER_EVIDENCE_REVIEW_FORBIDDEN", "피어 증빙 패키지 리뷰 권한이 없습니다."),
        "PEER_EVIDENCE_REVIEW_COMMENT_REQUIRED": ResponseCode("PEER_EVIDENCE_REVIEW_COMMENT_REQUIRED", "보완 필요 또는 추가 확인 필요 시 설명을 입력해야 합니다."),
        "PEER_EVIDENCE_REVIEW_FETCH_FAILED": ResponseCode("PEER_EVIDENCE_REVIEW_FETCH_FAILED", "피어 증빙 패키지 리뷰 조회 중 오류가 발생했습니다."),
        "PEER_EVIDENCE_REVIEW_SUBMIT_FAILED": ResponseCode("PEER_EVIDENCE_REVIEW_SUBMIT_FAILED", "피어 증빙 패키지 리뷰 결과 제출 중 오류가 발생했습니다."),
        "PEER_PROPOSAL_SUMMARY_FETCH_FAILED": ResponseCode("PEER_PROPOSAL_SUMMARY_FETCH_FAILED", "일반숙의 제안서 요약 조회 중 오류가 발생했습니다."),
        "PEER_OPINION_FORBIDDEN": ResponseCode("PEER_OPINION_FORBIDDEN", "피어 의견 접근 권한이 없습니다."),
        "PEER_OPINION_ALREADY_SUBMITTED": ResponseCode("PEER_OPINION_ALREADY_SUBMITTED", "이미 제출된 의견은 임시저장할 수 없습니다."),
        "PEER_OPINION_DRAFT_SAVE_FAILED": ResponseCode("PEER_OPINION_DRAFT_SAVE_FAILED", "피어 의견 임시저장 중 오류가 발생했습니다."),
        "PEER_OPINION_SUBMIT_FAILED": ResponseCode("PEER_OPINION_SUBMIT_FAILED", "피어 의견 제출 중 오류가 발생했습니다."),
        "PEER_OPINION_LIST_FETCH_FAILED": ResponseCode("PEER_OPINION_LIST_FETCH_FAILED", "피어 의견 목록 조회 중 오류가 발생했습니다."),
        "PEER_OPINION_NOT_READY": ResponseCode("PEER_OPINION_NOT_READY", "모든 피어 의견 제출 완료 또는 마감 시간 도달 후 종합 요약이 가능합니다."),
        "PEER_OPINION_AGGREGATE_FAILED": ResponseCode("PEER_OPINION_AGGREGATE_FAILED", "피어 의견 종합 요약 생성 중 오류가 발생했습니다."),
        "PEER_OPINION_AGGREGATE_FETCH_FAILED": ResponseCode("PEER_OPINION_AGGREGATE_FETCH_FAILED", "피어 의견 종합 요약 조회 중 오류가 발생했습니다."),
        "PROPOSER_NOT_FOUND": ResponseCode("PROPOSER_NOT_FOUND", "제안자 정보를 찾을 수 없습니다."),
        "PROPOSER_REVIEW_FETCH_FAILED": ResponseCode("PROPOSER_REVIEW_FETCH_FAILED", "제안자 요약 조회 중 오류가 발생했습니다."),
        "PROPOSER_OPTION_SUBMIT_FAILED": ResponseCode("PROPOSER_OPTION_SUBMIT_FAILED", "옵션 선택 제출 중 오류가 발생했습니다."),
        "PEER_SELECTED_OPTION_FETCH_FAILED": ResponseCode("PEER_SELECTED_OPTION_FETCH_FAILED", "선택 옵션 조회 중 오류가 발생했습니다."),
        "D9_PREVIEW_FETCH_FAILED": ResponseCode("D9_PREVIEW_FETCH_FAILED", "D9 미리보기 조회 중 오류가 발생했습니다."),
        "PEER_GROUP_NOT_FOUND": ResponseCode("PEER_GROUP_NOT_FOUND", "피어그룹을 찾을 수 없습니다."),
        "PEER_GROUP_ADMIN_ONLY": ResponseCode("PEER_GROUP_ADMIN_ONLY", "피어그룹 관리자만 수행할 수 있습니다."),
        "PEER_GROUP_FETCH_FAILED": ResponseCode("PEER_GROUP_FETCH_FAILED", "피어그룹 조회 중 오류가 발생했습니다."),
        "PEER_GROUP_CREATE_FAILED": ResponseCode("PEER_GROUP_CREATE_FAILED", "피어그룹 생성 중 오류가 발생했습니다."),
        "PEER_GROUP_DELETE_FAILED": ResponseCode("PEER_GROUP_DELETE_FAILED", "피어그룹 삭제 중 오류가 발생했습니다."),
        "PEER_GROUP_FORBIDDEN": ResponseCode("PEER_GROUP_FORBIDDEN", "피어그룹 수행 권한이 없습니다."),
        "PEER_GROUP_ALREADY_MEMBER": ResponseCode("PEER_GROUP_ALREADY_MEMBER", "이미 피어그룹 멤버입니다."),
        "PEER_GROUP_SELECTION_REQUIRED": ResponseCode("PEER_GROUP_SELECTION_REQUIRED", "일반 숙의는 피어그룹 선택이 필요합니다."),
        "PEER_GROUP_SELECTION_INVALID": ResponseCode("PEER_GROUP_SELECTION_INVALID", "선택한 피어그룹을 찾을 수 없거나 현재 요청할 수 없습니다."),
        "PEER_GROUP_MEMBER_NOT_FOUND": ResponseCode("PEER_GROUP_MEMBER_NOT_FOUND", "해당 멤버를 찾을 수 없습니다."),
        "PEER_GROUP_MEMBER_ALREADY_EXISTS": ResponseCode("PEER_GROUP_MEMBER_ALREADY_EXISTS", "이미 피어그룹에 등록된 멤버입니다."),
        "PEER_GROUP_MEMBER_ADD_FAILED": ResponseCode("PEER_GROUP_MEMBER_ADD_FAILED", "피어그룹 멤버 등록 중 오류가 발생했습니다."),
        "PEER_GROUP_MEMBER_REMOVE_FAILED": ResponseCode("PEER_GROUP_MEMBER_REMOVE_FAILED", "피어그룹 멤버 제외 중 오류가 발생했습니다."),
        "PEER_GROUP_SELF_REMOVE_NOT_ALLOWED": ResponseCode("PEER_GROUP_SELF_REMOVE_NOT_ALLOWED", "관리자 본인은 이 API로 제외할 수 없습니다."),
        "PEER_GROUP_USER_SEARCH_FAILED": ResponseCode("PEER_GROUP_USER_SEARCH_FAILED", "초대 대상 검색 중 오류가 발생했습니다."),
        "PEER_GROUP_USER_RECOMMEND_FAILED": ResponseCode("PEER_GROUP_USER_RECOMMEND_FAILED", "추천 사용자 조회 중 오류가 발생했습니다."),
        "PEER_GROUP_RECOMMENDATION_FETCH_FAILED": ResponseCode("PEER_GROUP_RECOMMENDATION_FETCH_FAILED", "피어그룹 추천 조회 중 오류가 발생했습니다."),
        "PEER_JOIN_REQUEST_PENDING": ResponseCode("PEER_JOIN_REQUEST_PENDING", "이미 대기 중인 가입 신청이 있습니다."),
        "PEER_JOIN_REQUEST_NOT_FOUND": ResponseCode("PEER_JOIN_REQUEST_NOT_FOUND", "가입 신청을 찾을 수 없습니다."),
        "PEER_JOIN_REQUEST_ALREADY_DECIDED": ResponseCode("PEER_JOIN_REQUEST_ALREADY_DECIDED", "이미 처리된 가입 신청입니다."),
        "PEER_JOIN_REQUEST_CREATE_FAILED": ResponseCode("PEER_JOIN_REQUEST_CREATE_FAILED", "가입 신청 중 오류가 발생했습니다."),
        "PEER_JOIN_REQUEST_FETCH_FAILED": ResponseCode("PEER_JOIN_REQUEST_FETCH_FAILED", "가입 신청 목록 조회 중 오류가 발생했습니다."),
        "PEER_JOIN_REQUEST_DECIDE_FAILED": ResponseCode("PEER_JOIN_REQUEST_DECIDE_FAILED", "가입 신청 처리 중 오류가 발생했습니다."),
        # 결제
        "PAYMENT_NOT_FOUND": ResponseCode("PAYMENT_NOT_FOUND", "결제 정보를 찾을 수 없습니다."),
        "PAYMENT_FORBIDDEN": ResponseCode("PAYMENT_FORBIDDEN", "본인 결제 건만 조회/수정할 수 있습니다."),
        "PAYMENT_ALREADY_EXISTS": ResponseCode("PAYMENT_ALREADY_EXISTS", "해당 이벤트의 결제는 이미 생성되어 있습니다."),
        "PAYMENT_NOT_AVAILABLE": ResponseCode("PAYMENT_NOT_AVAILABLE", "정책상 승인 완료된 이벤트만 결제 페이지에 진입할 수 있습니다."),
        "PAYMENT_CONFIRM_NOT_ALLOWED": ResponseCode("PAYMENT_CONFIRM_NOT_ALLOWED", "현재 상태에서는 결제 승인을 진행할 수 없습니다."),
        "PAYMENT_ALREADY_CANCELLED": ResponseCode("PAYMENT_ALREADY_CANCELLED", "이미 취소된 결제입니다."),
        "PAYMENT_CANCEL_NOT_ALLOWED": ResponseCode("PAYMENT_CANCEL_NOT_ALLOWED", "현재 상태에서는 취소할 수 없습니다."),
        "EVENT_HOST_ONLY": ResponseCode("EVENT_HOST_ONLY", "이벤트 제안자만 결제 정보를 조회/수정할 수 있습니다."),
        "NOT_EVENT_PARTICIPANT": ResponseCode("NOT_EVENT_PARTICIPANT", "본인 결제 건만 조회/수정할 수 있습니다."),
        "EVENT_PARTICIPANT_NOT_FOUND": ResponseCode("EVENT_PARTICIPANT_NOT_FOUND", "이벤트 참여 정보를 찾을 수 없습니다."),
        "OPERATION_CHECKLIST_REQUIRED": ResponseCode("OPERATION_CHECKLIST_REQUIRED", "필수 운영 준비 점검 항목을 모두 체크해야 합니다."),
        "COVENANT_TERMS_REQUIRED": ResponseCode("COVENANT_TERMS_REQUIRED", "필수 약속/서약 항목에 모두 동의해야 합니다."),
        "INVALID_OPERATION_TERM_IDS": ResponseCode("INVALID_OPERATION_TERM_IDS", "유효하지 않은 운영 준비 점검 term_id가 포함되어 있습니다."),
        "INVALID_COVENANT_TERM_IDS": ResponseCode("INVALID_COVENANT_TERM_IDS", "유효하지 않은 약속/서약 term_id가 포함되어 있습니다."),
        "SIGNATURE_REQUIRED": ResponseCode("SIGNATURE_REQUIRED", "외부 결제 단계로 넘어가기 전에 서명이미지를 먼저 저장해야 합니다."),
        "INVALID_PAYMENT_STEP": ResponseCode("INVALID_PAYMENT_STEP", "current_step 값이 유효하지 않습니다."),
        "EXTERNAL_PAYMENT_DISABLED": ResponseCode("EXTERNAL_PAYMENT_DISABLED", "외부 결제 연동이 비활성화되어 있습니다."),
        "EXTERNAL_PAYMENT_BASE_URL_MISSING": ResponseCode("EXTERNAL_PAYMENT_BASE_URL_MISSING", "외부 결제 BASE URL이 설정되지 않았습니다."),
        "EXTERNAL_PAYMENT_SECRET_KEY_MISSING": ResponseCode("EXTERNAL_PAYMENT_SECRET_KEY_MISSING", "외부 결제 시크릿 키가 설정되지 않았습니다."),
        "EXTERNAL_PAYMENT_TIMEOUT": ResponseCode("EXTERNAL_PAYMENT_TIMEOUT", "외부 결제 준비 요청이 시간 초과되었습니다."),
        "EXTERNAL_PAYMENT_CONFIRM_TIMEOUT": ResponseCode("EXTERNAL_PAYMENT_CONFIRM_TIMEOUT", "외부 결제 승인 요청이 시간 초과되었습니다."),
        "EXTERNAL_PAYMENT_CANCEL_TIMEOUT": ResponseCode("EXTERNAL_PAYMENT_CANCEL_TIMEOUT", "외부 결제 취소 요청이 시간 초과되었습니다."),
        "EXTERNAL_PAYMENT_GET_TIMEOUT": ResponseCode("EXTERNAL_PAYMENT_GET_TIMEOUT", "외부 결제 조회 요청이 시간 초과되었습니다."),
        "EXTERNAL_PAYMENT_NETWORK_ERROR": ResponseCode("EXTERNAL_PAYMENT_NETWORK_ERROR", "외부 결제 연동 중 네트워크 오류가 발생했습니다."),
        "EXTERNAL_PAYMENT_ERROR": ResponseCode("EXTERNAL_PAYMENT_ERROR", "외부 결제 준비 요청이 실패했습니다."),
        "EXTERNAL_PAYMENT_CONFIRM_ERROR": ResponseCode("EXTERNAL_PAYMENT_CONFIRM_ERROR", "외부 결제 승인 요청이 실패했습니다."),
        "EXTERNAL_PAYMENT_CANCEL_ERROR": ResponseCode("EXTERNAL_PAYMENT_CANCEL_ERROR", "외부 결제 취소 요청이 실패했습니다."),
        "EXTERNAL_PAYMENT_GET_ERROR": ResponseCode("EXTERNAL_PAYMENT_GET_ERROR", "외부 결제 조회 요청이 실패했습니다."),
        # 뱃지/알림/사용자
        "BADGE_SEED_FAILED": ResponseCode("BADGE_SEED_FAILED", "기본 배지 시드 중 오류가 발생했습니다."),
        "BADGE_FETCH_FAILED": ResponseCode("BADGE_FETCH_FAILED", "배지 조회 중 오류가 발생했습니다."),
        "BADGE_NOT_FOUND": ResponseCode("BADGE_NOT_FOUND", "배지를 찾을 수 없습니다."),
        "BADGE_CODE_EXISTS": ResponseCode("BADGE_CODE_EXISTS", "이미 존재하는 배지 코드입니다."),
        "BADGE_CREATE_FAILED": ResponseCode("BADGE_CREATE_FAILED", "배지 생성 중 오류가 발생했습니다."),
        "BADGE_PATCH_FAILED": ResponseCode("BADGE_PATCH_FAILED", "배지 수정 중 오류가 발생했습니다."),
        "BADGE_DELETE_FAILED": ResponseCode("BADGE_DELETE_FAILED", "배지 삭제 중 오류가 발생했습니다."),
        "BADGE_RECALCULATE_FAILED": ResponseCode("BADGE_RECALCULATE_FAILED", "배지 재계산 중 오류가 발생했습니다."),
        "MY_BADGE_FETCH_FAILED": ResponseCode("MY_BADGE_FETCH_FAILED", "내 뱃지 조회 중 오류가 발생했습니다."),
        "MY_BADGE_VISIBILITY_PATCH_FAILED": ResponseCode("MY_BADGE_VISIBILITY_PATCH_FAILED", "배지 표시 변경 중 오류가 발생했습니다."),
        "MY_BADGE_MAINTAIN_FETCH_FAILED": ResponseCode("MY_BADGE_MAINTAIN_FETCH_FAILED", "유지 조건 조회 중 오류가 발생했습니다."),
        "MY_BADGE_EVIDENCE_FETCH_FAILED": ResponseCode("MY_BADGE_EVIDENCE_FETCH_FAILED", "획득 근거 조회 중 오류가 발생했습니다."),
        "USER_BADGE_NOT_FOUND": ResponseCode("USER_BADGE_NOT_FOUND", "내 배지를 찾을 수 없습니다."),
        "LOCAL_REGULAR": ResponseCode("LOCAL_REGULAR", "우리동네 단골"),
        "PERFECT_RECORD": ResponseCode("PERFECT_RECORD", "신뢰의 아이콘"),
        "QUICK_RESPONDER": ResponseCode("QUICK_RESPONDER", "빛의 속도"),
        "STEWARDSHIP": ResponseCode("STEWARDSHIP", "커뮤니티 수호자"),
        "COMMUNITY_BUILDER": ResponseCode("COMMUNITY_BUILDER", "커뮤니티 빌더"),
        "CULTURE_HOST": ResponseCode("CULTURE_HOST", "문화 호스트"),
        "KNOWLEDGE_SHARER": ResponseCode("KNOWLEDGE_SHARER", "지식 나눔이"),
        "LOCAL_ECONOMY_CATALYST": ResponseCode("LOCAL_ECONOMY_CATALYST", "경제 활성화"),
        "CARE_NETWORKER": ResponseCode("CARE_NETWORKER", "돌봄 네트워커"),
        "GREEN_HOST": ResponseCode("GREEN_HOST", "그린 호스트"),
        "NOTIFICATION_NOT_FOUND": ResponseCode("NOTIFICATION_NOT_FOUND", "알림을 찾을 수 없습니다."),
        "USER_NOT_FOUND": ResponseCode("USER_NOT_FOUND", "사용자를 찾을 수 없습니다."),
        # CS 문의
        "CS_INQUIRY_TYPE_INVALID": CSInquiry.TYPE_INVALID,
        "CS_INQUIRY_STATUS_INVALID": CSInquiry.STATUS_INVALID,
        "CS_INQUIRY_NOT_FOUND": CSInquiry.NOT_FOUND,
        "CS_INQUIRY_FORBIDDEN": CSInquiry.FORBIDDEN,
        "CS_INQUIRY_ADMIN_ONLY": CSInquiry.ADMIN_ONLY,
        "CS_INQUIRY_CREATE_FAILED": CSInquiry.CREATE_FAILED,
        "CS_INQUIRY_LIST_FAILED": CSInquiry.LIST_FAILED,
        "CS_INQUIRY_SEARCH_FAILED": CSInquiry.SEARCH_FAILED,
        "CS_INQUIRY_DETAIL_FAILED": CSInquiry.DETAIL_FAILED,
        "CS_INQUIRY_PATCH_FAILED": CSInquiry.PATCH_FAILED,
        "CS_INQUIRY_DELETE_FAILED": CSInquiry.DELETE_FAILED,
        "CS_INQUIRY_CATEGORIES_FETCH_FAILED": CSInquiry.CATEGORIES_FETCH_FAILED,
        # DID
        "DID_SERVICE_URL_MISSING": ResponseCode("DID_SERVICE_URL_MISSING", "DID 서비스 URL이 설정되지 않았습니다."),
        "DID_AUTH_TOKEN_MISSING": ResponseCode("DID_AUTH_TOKEN_MISSING", "DID 인증 토큰이 설정되지 않았습니다."),
        "SOURCE_HOLDER_DID_MISSING": ResponseCode("SOURCE_HOLDER_DID_MISSING", "source_holder_did 값이 필요합니다."),
        "DID_CONTRACT_MISSING_HOLDER_INFO": ResponseCode("DID_CONTRACT_MISSING_HOLDER_INFO", "계약 생성에 필요한 DID holder 정보가 부족합니다."),
        "DID_TIMEOUT": ResponseCode("DID_TIMEOUT", "DID 서비스 요청이 시간 초과되었습니다."),
        "DID_REQUEST_ERROR": ResponseCode("DID_REQUEST_ERROR", "DID 서비스 요청 중 오류가 발생했습니다."),
        # 기타
        "INVALID_TERM_TYPE": ResponseCode("INVALID_TERM_TYPE", "유효하지 않은 약관 타입입니다."),
        "INVALID_SPACE_SUITABILITY": ResponseCode("INVALID_SPACE_SUITABILITY", "space_suitability 값이 유효하지 않습니다."),
        "INVALID_OPERATION_FEEDBACK": ResponseCode("INVALID_OPERATION_FEEDBACK", "operation_adjustment_feedback 값이 유효하지 않습니다."),
    }

    # 기존 코드(C000 등) 호환용 alias
    LEGACY_CODE_ALIASES: Dict[str, str] = {
        "G001": "INTERNAL_SERVER_ERROR",
        "C000": "REGISTER_SUCCESS",
        "C001": "REGISTER_FAILED",
        "C002": "REGISTER_SUCCESS_NEXT",
        "C003": "SPACE_NOT_FOUND",
        "C004": "SPACE_SERVER_ERROR",
        "C005": "REQUIRED_FIELDS_MISSING",
        "C006": "DRAFT_SAVED",
        "C007": "DRAFT_FORBIDDEN",
        "C008": "NO_SEARCH_RESULTS",
        "C009": "DELETE_SUCCESS",
        "C010": "DELETE_FORBIDDEN",
        "C011": "RULES_SAVED",
        "C012": "RULES_FORBIDDEN",
        "U001": "EMAIL_ALREADY_REGISTERED",
        "U002": "SEND_VERIFICATION_FAILED",
        "U003": "VERIFICATION_SENT",
        "U004": "EMAIL_VERIFY_AGAIN",
        "U005": "USER_INVALID_REQUEST",
        "U006": "INVALID_CODE",
        "U007": "USER_SERVER_ERROR",
        "U008": "INVALID_EMAIL_FORMAT",
    }

    @classmethod
    def normalize_code(cls, code: str | None) -> str | None:
        if code is None:
            return None
        return cls.LEGACY_CODE_ALIASES.get(code, code)

    @classmethod
    def resolve(cls, code: str | None) -> ResponseCode | None:
        normalized = cls.normalize_code(code)
        if normalized is None:
            return None
        # 공통/도메인 상수
        for group in (cls.Common, cls.Auth, cls.Space, cls.User, cls.Session, cls.Chat, cls.File, cls.Manual):
            for _, value in group.__dict__.items():
                if isinstance(value, ResponseCode) and value.code == normalized:
                    return value
        return cls.ERROR_MAP.get(normalized)
