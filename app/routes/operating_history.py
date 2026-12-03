"""Existing completion/rule comparison screens consume these confirmed-fact APIs."""
from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.db import get_async_db
from app.models.event_live_issues import EventLiveIssue
from app.models.events import Event
from app.models.operating_history import OperatingCase, OperatingCaseRevision, OperatingFoodNotice
from app.models.users import User
from app.routes.users import get_user_from_token
from app.schemas.operating_history import (
    OperatingCaseRequest, OperatingFactStatusRequest, OperatingLimitsRequest, OperatingReferenceResponse, OperatingResultResponse, SeriousIssueRequest,
)
from app.services import operating_history_service as service

router = APIRouter()


async def active_user(user_data=Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    user_id = int(user_data["user_id"])
    user = await db.get(User, user_id)
    if user is None or user.deleted_at is not None or user.status != "ACTIVE":
        service.fail("OPERATING_ACTIVE_USER_REQUIRED", "가입이 완료된 활성 계정으로 이용해주세요.", 403)
    return user_id


async def event_space(db, event_id):
    event = (await db.execute(select(Event).where(Event.id == event_id, Event.deleted_at.is_(None)))).scalar_one_or_none()
    if event is None:
        service.fail("EVENT_NOT_FOUND", "모임을 찾을 수 없습니다.", 404)
    space, _ = await service.load_space(db, event.space_id)
    return event, space


@router.get("/spaces/my/food-policy-notices", tags=["space"], summary="[공간] 제공자 최초 진입 시 음식 정책 안내 대상 공간 목록")
async def get_my_food_policy_notices(user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    from app.models.spaces import Space
    records = (await db.execute(select(OperatingFoodNotice, Space).join(Space, Space.id == OperatingFoodNotice.space_id).where(
        Space.owner_id == f"u_{user_id}", Space.deleted_at.is_(None), OperatingFoodNotice.acknowledged_at.is_(None),
    ).order_by(OperatingFoodNotice.id))).all()
    return {"show_notice": bool(records), "policy_version": service.POLICY,
        "items": [{"space_id": space.id, "space_name": space.name, "notice_endpoint": f"/api/spaces/{space.id}/food-policy-notice",
            "ack_endpoint": f"/api/spaces/{space.id}/food-policy-notice/ack"} for notice, space in records]}


@router.get("/events/{event_id}/rule-submissions", tags=["event"], summary="[이벤트] 제출 당시 규칙 사본과 재제출 이력 조회")
async def get_event_rule_submissions(event_id: int, user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    event, space = await event_space(db, event_id)
    if event.proposer_id != user_id and space.owner_id != f"u_{user_id}":
        service.fail("OPERATING_SUBMISSION_FORBIDDEN", "신청자와 공간 제공자만 신청 규칙 사본을 확인할 수 있습니다.", 403)
    return {"event_id": event_id, "current": event.submitted_rule_snapshot,
        "approved_conditions": event.approved_operation_conditions, "history": event.rule_submission_history or []}


@router.get("/events/{event_id}/operating-result", tags=["event"], response_model=OperatingResultResponse, summary="[이벤트] 제공자 실제 운영 결과·정정 이력 조회")
async def get_operating_result(event_id: int, response: Response, user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    event, space = await event_space(db, event_id)
    service.owner(space, user_id)
    response.headers["Cache-Control"] = "no-store"
    record = (await db.execute(select(OperatingCase).where(OperatingCase.event_id == event_id, OperatingCase.expires_at > service.now()))).scalar_one_or_none()
    history = (await db.execute(select(OperatingCaseRevision).where(OperatingCaseRevision.event_id == event_id,
        OperatingCaseRevision.expires_at > service.now()).order_by(OperatingCaseRevision.revision))).scalars()
    return {"event_id": event_id, "revision": record.revision if record else 0, "result": record.facts if record else None,
        "history": [row.facts for row in history], "approved_conditions": event.approved_operation_conditions,
        "rule_revision": (event.submitted_rule_snapshot or {}).get("revision"),
        "historical_conditions_verified": bool((event.submitted_rule_snapshot or {}).get("verified") and service.approved_values_known(event.approved_operation_conditions)),
        "expires_at": service.iso(record.expires_at) if record else None, "policy_version": service.POLICY}


@router.put("/events/{event_id}/operating-result", tags=["event"], response_model=OperatingResultResponse, summary="[이벤트] 제공자 실제 운영 결과 저장·정정",
    description="기존 종료 확인과 분리된 실제 조건·NORMAL/PROBLEM/INSUFFICIENT 결과. 최초 expected_revision=0, 정정은 최신 revision·정정 사유 필수. 종료일부터 180일. 원문·사진·URL 복제 없음.")
async def save_operating_result(event_id: int, request: OperatingCaseRequest, response: Response, user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    event, space = await event_space(db, event_id)
    facts = await service.save_case(db, event, space, user_id, request)
    # Refresh pending recommendations in the same transaction; prior evaluations remain immutable.
    _, rule = await service.load_space(db, space.id)
    await service.refresh_proposals(db, space, rule)
    await db.commit()
    response.headers["Cache-Control"] = "no-store"
    record = (await db.execute(select(OperatingCase).where(OperatingCase.event_id == event_id))).scalar_one()
    return {"event_id": event_id, "revision": facts["revision"], "result": facts, "policy_version": service.POLICY,
        "approved_conditions": facts.get("approved"), "rule_revision": facts.get("rule_revision"),
        "historical_conditions_verified": bool(facts.get("rule_verified") and service.approved_values_known(facts.get("approved"))),
        "expires_at": service.iso(record.expires_at)}


@router.get("/events/{event_id}/operating-reference", tags=["event"], response_model=OperatingReferenceResponse,
    summary="[이벤트] 운영 사례 참고 안전점수", description="원래 display_score·risk_score·승인·결제·요금에 영향 없음. 최근 180일 최대 5건. 동일 선택 유형 집합·비교 가능한 실제 조건 사용. S4 중복 불명확 시 HOLD. 신청자는 요약만, 공간 제공자는 사례 ID·제외 사유도 조회.")
async def get_operating_reference(event_id: int, response: Response, user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    event, space = await event_space(db, event_id)
    is_owner = space.owner_id == f"u_{user_id}"
    if not is_owner and event.proposer_id != user_id:
        service.fail("OPERATING_REFERENCE_FORBIDDEN", "신청자와 공간 제공자만 참고점수를 확인할 수 있습니다.", 403)
    result = await service.evaluate_reference(db, event, space)
    await db.commit()
    if not is_owner:
        result = {**result, "cases": []}
    response.headers["Cache-Control"] = "no-store"
    return result


@router.put("/events/{event_id}/issues/{issue_id}/serious-confirmation", tags=["event"], summary="[이벤트] 중대 이슈 사실·조치 완료 별도 확인")
async def confirm_operating_serious_issue(event_id: int, issue_id: int, request: SeriousIssueRequest,
    user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    event, space = await event_space(db, event_id)
    issue = await db.get(EventLiveIssue, issue_id)
    if issue is None or issue.event_id != event_id:
        service.fail("EVENT_ISSUE_NOT_FOUND", "모임 이슈를 찾을 수 없습니다.", 404)
    result = await service.confirm_serious_issue(db, space, event, issue, user_id, request)
    await db.commit()
    return result


@router.get("/events/{event_id}/issues/{issue_id}/serious-confirmation", tags=["event"], summary="[이벤트] 중대 이슈 확인·해제 이력 조회")
async def get_operating_serious_issue(event_id: int, issue_id: int, user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    _, space = await event_space(db, event_id)
    service.owner(space, user_id)
    issue = await db.get(EventLiveIssue, issue_id)
    if issue is None or issue.event_id != event_id:
        service.fail("EVENT_ISSUE_NOT_FOUND", "모임 이슈를 찾을 수 없습니다.", 404)
    metadata = issue.metadata_json or {}
    return {"current": metadata.get("operating_serious_issue"), "history": metadata.get("operating_serious_issue_history", []),
        "fact_status": metadata.get("operating_fact_status"), "fact_status_history": metadata.get("operating_fact_status_history", [])}


@router.put("/events/{event_id}/issues/{issue_id}/operating-fact-status", tags=["event"], summary="[이벤트] 연결된 이슈의 운영 사실 확인 취소·복원",
    description="별도 사실 확인 절차. 운영 결과 정정·이슈 해결·리뷰 비공개·원문 삭제만으로는 확인된 사건을 취소하지 않음. 중대 이슈 완화 차단은 별도 확인 API에서 처리.")
async def set_operating_fact_status(event_id: int, issue_id: int, request: OperatingFactStatusRequest,
    user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    from copy import deepcopy
    _, space = await event_space(db, event_id)
    space, _ = await service.load_space(db, space.id, lock=True)
    service.owner(space, user_id)
    issue = (await db.execute(select(EventLiveIssue).where(EventLiveIssue.id == issue_id,
        EventLiveIssue.event_id == event_id).with_for_update())).scalar_one_or_none()
    if issue is None:
        service.fail("EVENT_ISSUE_NOT_FOUND", "모임 이슈를 찾을 수 없습니다.", 404)
    await service.validate_refs(db, event_id, request.evidence)
    metadata = deepcopy(issue.metadata_json or {})
    version = (metadata.get("operating_fact_status") or {}).get("version", 0)
    if version != request.expected_version:
        service.fail("OPERATING_FACT_VERSION_CHANGED", "사실 확인 상태가 변경됐습니다.", version=version)
    result = request.model_dump(mode="json", exclude={"expected_version"})
    result.update(version=version + 1, confirmed_by=user_id, confirmed_at=service.iso(service.now()))
    metadata["operating_fact_status"] = result
    metadata["operating_fact_status_history"] = [*metadata.get("operating_fact_status_history", []), result]
    issue.metadata_json = metadata
    await db.commit()
    return result


@router.get("/spaces/{space_id}/operating-limits", tags=["space"], summary="[공간] 확인된 규칙 완화 허용 한계 조회")
async def get_operating_limits(space_id: int, user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    space, _ = await service.load_space(db, space_id)
    service.owner(space, user_id)
    return {"limits": (space.space_infos or {}).get("operating_limits"), "policy_version": service.POLICY}


@router.put("/spaces/{space_id}/operating-limits", tags=["space"], summary="[공간] 검증 근거로 규칙 완화 허용 한계 확인",
    description="공간 제공자가 승인된 검증을 근거로 운영 시간 범위·음주 한계를 확인. 시간·음주 확대는 확인 전 제한. 기존 max_capacity 저장 필드는 호환을 위해 유지하지만 정원 확대의 별도 수용 한계 확인 조건으로 사용하지 않음. 정원 확대는 최종 승인 인원·실제 운영 인원 등 운영 근거로 검증. 현재 공간 규칙을 직접 변경하는 API가 아님.")
async def confirm_operating_limits(space_id: int, request: OperatingLimitsRequest, user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    space, _ = await service.load_space(db, space_id, lock=True)
    result = await service.confirm_limits(db, space, user_id, request)
    await db.commit()
    return result


@router.get("/spaces/{space_id}/food-policy-notice", tags=["space"], summary="[공간] 기존 다과 허용 공간 정책 전환 안내 조회")
async def get_food_policy_notice(space_id: int, user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    space, _ = await service.load_space(db, space_id)
    service.owner(space, user_id)
    notice = (await db.execute(select(OperatingFoodNotice).where(OperatingFoodNotice.space_id == space_id))).scalar_one_or_none()
    return {"show_notice": bool(notice and notice.acknowledged_at is None), "policy_version": service.POLICY,
        "history_id": notice.history_id if notice else None, "applied_at": service.iso(notice.created_at) if notice else None,
        "title": "음식 허용 기준이 변경됐어요", "message": "간단한 다과·식사 허용은 준비된 음식의 반입·취식을 허용하며 현장 조리는 포함하지 않습니다. 원하지 않으면 반입 금지로 변경할 수 있으며, 다과도 허용되지 않습니다.",
        "settings_endpoint": f"/api/spaces/{space_id}/rules", "ack_endpoint": f"/api/spaces/{space_id}/food-policy-notice/ack"}


@router.post("/spaces/{space_id}/food-policy-notice/ack", tags=["space"], summary="[공간] 음식 정책 전환 안내 확인 저장")
async def acknowledge_food_policy_notice(space_id: int, user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    space, _ = await service.load_space(db, space_id, lock=True)
    service.owner(space, user_id)
    notice = (await db.execute(select(OperatingFoodNotice).where(OperatingFoodNotice.space_id == space_id))).scalar_one_or_none()
    if notice and notice.acknowledged_at is None:
        notice.acknowledged_at, notice.acknowledged_by = service.now(), user_id
    await db.commit()
    return {"show_notice": False, "policy_version": service.POLICY}


@router.post("/spaces/{space_id}/rule-change/proposals/{proposal_id}/refresh", tags=["space"], summary="[공간] 미결 선택 항목을 최신 규칙·근거로 재검토")
async def refresh_operating_proposal(space_id: int, proposal_id: str, user_id: int = Depends(active_user), db: AsyncSession = Depends(get_async_db)):
    _, _, _, detail = await service.get_proposal_detail(db, space_id, proposal_id, user_id, rebase=True)
    await db.commit()
    return detail
