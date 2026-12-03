"""이벤트 리뷰 요청/응답 스키마. 참여 종료 후 참여자만 작성."""
from typing import Literal, Optional, List
from pydantic import BaseModel, Field


class EventReviewCreateRequest(BaseModel):
    """이벤트 리뷰 등록 요청 (이미지 F_참여자2_평가 등 필드)."""

    overall_experience_rating: int = Field(..., ge=1, le=5, description="전반적 이벤트 경험 별점 1~5 (아주 좋았어요~아쉬웠어요)")
    space_suitability: str = Field(
        ...,
        description="공간 적합도: good_fit(잘 맞았어요) | average(보통이에요) | disappointing(아쉬웠어요)",
    )
    atmosphere_keywords: Optional[List[str]] = Field(
        None,
        description="공간 분위기 키워드 복수 선택 e.g. [\"편안함\", \"집중\", \"직접입력값\"]",
    )
    one_line_comment: Optional[str] = Field(None, max_length=500, description="한 줄로 남기고 싶은 말 (선택)")

    space_rating: Optional[int] = Field(None, ge=1, le=5, description="장소 만족도 1~5")
    content_rating: Optional[int] = Field(None, ge=1, le=5, description="컨텐츠 만족도 1~5")
    operation_rating: Optional[int] = Field(None, ge=1, le=5, description="운영 만족도 1~5")
    food_rating: Optional[int] = Field(None, ge=1, le=5, description="음식 만족도 1~5")

    additional_comments: Optional[str] = Field(None, max_length=3000, description="추가 의견")
    operation_adjustment_feedback: Optional[str] = Field(
        None,
        description=(
            "공간 사용 시 조정 필요. FE는 가능하면 canonical 값으로 전송한다: "
            "none(전혀 없음) | needed(필요했음) | strongly_needed(매우 필요했음). "
            "호환을 위해 한글 라벨(전혀 없음, 필요했음, 매우 필요했음, 매우필요했음 등)도 수신 후 canonical 값으로 저장한다."
        ),
        examples=["needed"],
    )
    final_open_comments: Optional[str] = Field(None, max_length=3000, description="다음 이용자/호스트에게 남기는 팁·소감")
    review_images: Optional[List[str]] = Field(None, max_length=5, description="리뷰 이미지 URL/키 목록. multipart 사용 시 review_image_files 업로드 결과로 대체됩니다.")


class EventReviewUpdateRequest(BaseModel):
    """이벤트 리뷰 수정 요청. 작성자 본인만 이벤트 종료 후 14일 동안 수정 가능."""

    overall_experience_rating: Optional[int] = Field(None, ge=1, le=5, description="전반적 이벤트 경험 별점 1~5")
    space_suitability: Optional[str] = Field(
        None,
        description="공간 적합도: good_fit(잘 맞았어요) | average(보통이에요) | disappointing(아쉬웠어요)",
    )
    atmosphere_keywords: Optional[List[str]] = Field(None, description="공간 분위기 키워드 복수 선택")
    one_line_comment: Optional[str] = Field(None, max_length=500, description="한 줄로 남기고 싶은 말")

    space_rating: Optional[int] = Field(None, ge=1, le=5, description="장소 만족도 1~5")
    content_rating: Optional[int] = Field(None, ge=1, le=5, description="컨텐츠 만족도 1~5")
    operation_rating: Optional[int] = Field(None, ge=1, le=5, description="운영 만족도 1~5")
    food_rating: Optional[int] = Field(None, ge=1, le=5, description="음식 만족도 1~5")

    additional_comments: Optional[str] = Field(None, max_length=3000, description="추가 의견")
    operation_adjustment_feedback: Optional[str] = Field(
        None,
        description="공간 사용 시 조정 필요: none | needed | strongly_needed. 한글 라벨도 수신 후 canonical 값으로 저장합니다.",
        examples=["needed"],
    )
    final_open_comments: Optional[str] = Field(None, max_length=3000, description="다음 이용자/호스트에게 남기는 팁·소감")
    review_images: Optional[List[str]] = Field(None, max_length=5, description="리뷰 이미지 URL/키 목록. multipart 사용 시 review_image_files 업로드 결과로 대체됩니다.")


class EventReviewResponse(BaseModel):
    """이벤트 리뷰 응답."""

    id: int
    event_id: int
    user_id: int
    overall_experience_rating: int
    space_suitability: str
    atmosphere_keywords: Optional[List[str]] = None
    one_line_comment: Optional[str] = None
    space_rating: Optional[int] = None
    content_rating: Optional[int] = None
    operation_rating: Optional[int] = None
    food_rating: Optional[int] = None
    additional_comments: Optional[str] = None
    operation_adjustment_feedback: Optional[str] = None
    final_open_comments: Optional[str] = None
    review_images: Optional[List[str]] = None
    space_condition_review: Optional[dict] = Field(
        None,
        description="이벤트 제안자 리뷰 첨부 사진의 공간 상태 AI 검토 결과. 제안자 리뷰가 아니거나 사진이 2장 미만이면 NOT_REQUESTED입니다.",
    )
    apind_rule_change_contexts: Optional[List[dict]] = Field(
        None,
        description="SLM 리뷰 분석 결과. context_tag, direction, evidence, confidence, analysis_version 목록",
    )
    apind_rule_change_analysis_status: Optional[str] = Field(
        None,
        description="SLM 규칙 변경 맥락 분석 상태: PENDING | SUCCESS | ERROR",
    )
    apind_rule_change_analyzed_at: Optional[str] = Field(None, description="SLM 규칙 변경 맥락 분석 시각")
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    can_edit: bool = Field(False, description="현재 사용자가 이 리뷰를 수정할 수 있는지 여부")
    edit_deadline_at: Optional[str] = Field(None, description="리뷰 수정 가능 마감 시각. 이벤트 종료 시각 + 14일")


class EventReviewStatusResponse(BaseModel):
    """알림/이벤트 종료 후 리뷰 화면 이동 판단용 응답."""

    event_id: int = Field(..., description="이벤트 ID")
    user_id: int = Field(..., description="현재 사용자 ID")
    is_event_completed: bool = Field(..., description="이벤트가 종료 상태(EVENT_COMPLETED)인지 여부")
    is_participant_or_proposer: bool = Field(..., description="현재 사용자가 이벤트 참여자 또는 제안자인지 여부")
    review_submitted: bool = Field(..., description="현재 사용자가 해당 이벤트 리뷰를 이미 작성했는지 여부")
    review_id: Optional[int] = Field(None, description="작성된 리뷰 ID. review_submitted=false이면 null")
    review_created_at: Optional[str] = Field(None, description="리뷰 작성 시각. review_submitted=false이면 null")
    review_updated_at: Optional[str] = Field(None, description="리뷰 마지막 수정 시각. review_submitted=false이면 null")
    can_edit_review: bool = Field(False, description="현재 사용자가 작성한 리뷰를 수정할 수 있는지 여부")
    review_edit_deadline_at: Optional[str] = Field(None, description="리뷰 수정 가능 마감 시각. 이벤트 종료 시각 + 14일")
    evidence_submission_required: bool = Field(
        False,
        description="별도 체크아웃 증빙 제출이 먼저 필요한지 여부. 종료 후 리뷰 제출은 자동 체크아웃 증빙으로 인정하므로 현재는 false입니다.",
    )
    can_write_review: bool = Field(..., description="현재 시점에 리뷰 작성 화면으로 이동 가능한지 여부")
    next_action: Literal["WRITE_REVIEW", "VIEW_REVIEW_RESULT", "SUBMIT_EVIDENCE", "NONE"] = Field(
        ...,
        description=(
            "FE 라우팅 추천 액션. WRITE_REVIEW=리뷰 작성, VIEW_REVIEW_RESULT=리뷰 결과/요약, "
            "SUBMIT_EVIDENCE=체크아웃/증빙 제출, NONE=이동 없음"
        ),
    )
    next_endpoint: Optional[str] = Field(None, description="next_action에 대응하는 API 경로")
    next_method: Optional[Literal["GET", "POST"]] = Field(None, description="next_endpoint 호출 메서드")
    review_update_endpoint: Optional[str] = Field(None, description="리뷰 수정 API 경로. can_edit_review=true일 때 PATCH로 호출합니다.")
