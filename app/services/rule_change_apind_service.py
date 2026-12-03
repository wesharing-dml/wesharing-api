from __future__ import annotations

import base64
import json
import logging
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import String, cast, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.apind_rule_change_proposals import ApindRuleChangeProposal
from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_deliberations import EventDeliberation
from app.models.event_deliberation_peer_opinions import EventDeliberationPeerOpinion
from app.models.event_live_issues import EventLiveIssue
from app.models.event_payments import EventPayment
from app.models.event_reviews import EventReview
from app.models.events import Event
from app.models.rule_change_signal_logs import RuleChangeSignalLog
from app.models.rule_change_workflow_logs import RuleChangeWorkflowLog
from app.models.rule_change_notification_deliveries import RuleChangeNotificationDelivery
from app.models.spaces import Space
from app.services import api_and_d_client
from app.utils.timezone_utils import event_window_from_legacy_kst, utc_naive_to_iso_z, utc_now_naive

logger = logging.getLogger(__name__)

APIND_PROPOSAL_ID_PREFIX = "apind-"
APIND_DECISION_TO_DML_STATUS = {
    "APPLY": "applied",
    "KEEP": "kept",
    "REWORK_REQUESTED": "rework_requested",
}
APIND_WITHDRAWN_PROPOSAL_STATUSES = {"WITHDRAWN", "CANCELLED", "REVOKED"}
RULE_CHANGE_TRIGGER_WINDOW_DAYS = 60
RULE_CHANGE_TRIGGER_MIN_REPEAT = 2
RULE_CHANGE_CONTEXT_MIN_CONFIDENCE = 0.8
RULE_REVIEW_QUEUE_REPEATED_ISSUE_MIN_COUNT = 3
RULE_CHANGE_REVIEW_NEGATIVE_MAX_RATING = 2
RULE_CHANGE_LEARNING_DECISIONS = {"PARTIAL_COMPLEMENT_REQUIRED", "ADDITIONAL_REVIEW_REQUIRED"}
RULE_CHANGE_COMPLETED_PEER_DECISIONS = {"CONFIRMED", "PARTIAL_COMPLEMENT_REQUIRED", "ADDITIONAL_REVIEW_REQUIRED"}
RULE_CHANGE_HIGH_RISK_ISSUE_TYPES = {"safety", "legal", "civil_complaint", "facility_damage", "misuse"}
RULE_CHANGE_CONFUSION_KEYWORDS = ("규칙", "룰", "오해", "혼선", "헷갈", "문의", "몰랐", "불명확")
RULE_CHANGE_REQUIRED_LIFECYCLE_STATUS = "EVENT_COMPLETED"
RULE_CHANGE_REQUIRED_APPROVAL_TYPE = "LIGHT_DELIBERATION"
RULE_CHANGE_REQUIRED_DELIBERATION_STATUS = "COMPLETED"


def _json_log_value(value: Any) -> Any:
    if value is None or isinstance(value, (dict, list, str, int, float, bool)):
        return value
    return {"raw": str(value)[:2000]}


def _workflow_status(ok: bool, *, skipped: bool = False) -> str:
    if skipped:
        return "SKIPPED"
    return "SUCCESS" if ok else "FAILED"


def _space_owner_user_id(space: Space) -> int | None:
    raw_owner_id = str(space.owner_id or "").strip()
    if raw_owner_id.startswith("u_"):
        raw_owner_id = raw_owner_id[2:]
    return int(raw_owner_id) if raw_owner_id.isdigit() else None


async def add_rule_change_workflow_log(
    session: AsyncSession,
    *,
    workflow_step: str,
    status: str,
    space_id: int | None = None,
    apind_space_id: str | None = None,
    dml_event_id: int | None = None,
    event_id: str | None = None,
    apind_proposal_id: str | None = None,
    dml_proposal_id: str | None = None,
    payload: Any | None = None,
    response: Any | None = None,
    created_by_user_id: int | None = None,
    occurred_at: datetime | None = None,
) -> RuleChangeWorkflowLog:
    row = RuleChangeWorkflowLog(
        space_id=space_id,
        apind_space_id=apind_space_id,
        dml_event_id=dml_event_id,
        event_id=event_id,
        apind_proposal_id=apind_proposal_id,
        dml_proposal_id=dml_proposal_id,
        workflow_step=workflow_step,
        status=status,
        payload=_json_log_value(payload),
        response=_json_log_value(response),
        created_by_user_id=created_by_user_id,
        occurred_at=occurred_at or datetime.utcnow(),
    )
    session.add(row)
    await session.flush()
    return row


async def add_rule_change_signal_log(
    session: AsyncSession,
    *,
    payload: dict[str, Any] | None,
    status: str,
    apind_status_code: int | None = None,
    apind_response: Any | None = None,
    error_message: str | None = None,
    event_id: int | str | None = None,
) -> RuleChangeSignalLog:
    signal_payload = payload if isinstance(payload, dict) else {}
    raw_space_id = signal_payload.get("dml_space_id")
    raw_event_id = signal_payload.get("event_id", event_id)
    try:
        space_id = int(raw_space_id) if raw_space_id is not None else None
    except (TypeError, ValueError):
        space_id = None
    try:
        dml_event_id = int(raw_event_id) if raw_event_id is not None and str(raw_event_id).isdigit() else None
    except (TypeError, ValueError):
        dml_event_id = None
    trigger_context = signal_payload.get("rule_change_trigger") if isinstance(signal_payload.get("rule_change_trigger"), dict) else None
    row = RuleChangeSignalLog(
        space_id=space_id,
        apind_space_id=str(signal_payload.get("space_id")) if signal_payload.get("space_id") is not None else None,
        dml_event_id=dml_event_id,
        event_id=str(raw_event_id) if raw_event_id is not None else None,
        approval_type=str(signal_payload.get("approval_type")) if signal_payload.get("approval_type") is not None else None,
        payload=_json_log_value(payload),
        trigger_context=trigger_context,
        apind_status_code=apind_status_code,
        apind_response=_json_log_value(apind_response),
        status=status,
        submitted_at=utc_now_naive(),
        error_message=error_message,
    )
    session.add(row)
    await session.flush()
    return row


def dml_proposal_id_from_apind(apind_proposal_id: str) -> str:
    encoded = base64.urlsafe_b64encode(apind_proposal_id.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{APIND_PROPOSAL_ID_PREFIX}{encoded}"


def _json_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ", ".join(str(item) for item in value if item is not None)
    return str(value)


def _approval_type(event: Event) -> str:
    value = str(event.proposal_check_status or "").strip().upper()
    if value in {"AUTO_PASS", "LIGHT_DELIBERATION", "GENERAL_DELIBERATION"}:
        return value
    if event.status == "light_deliberation_required":
        return "LIGHT_DELIBERATION"
    if event.status in {"need_deliberation", "deliberation_requested"}:
        return "GENERAL_DELIBERATION"
    return "AUTO_PASS"


def _event_original_payload(event: Event, space: Space | None) -> dict[str, Any]:
    window = (
        (event.activity_start_at, event.activity_end_at)
        if event.activity_start_at and event.activity_end_at
        else event_window_from_legacy_kst(event.activity_date, event.start_time, event.activity_end_date, event.end_time)
    )
    activity_start_at = window[0] if window else None
    activity_end_at = window[1] if window else None
    return {
        "space_id": str(space.space_id if space else event.space_id),
        "proposer_id": event.proposer_id,
        "activity_date": event.activity_date,
        "activity_end_date": event.activity_end_date,
        "start_time": event.start_time,
        "end_time": event.end_time,
        "activity_start_at": utc_naive_to_iso_z(activity_start_at),
        "activity_end_at": utc_naive_to_iso_z(activity_end_at),
        "title": event.title,
        "expected_participants": event.expected_participants,
        "purpose": event.purpose,
        "categories": _json_text(event.categories),
        "participation_mode": event.participation_mode,
        "equipment_types": _json_text(event.equipment_types),
        "noise_level": event.noise_level,
        "food_policy": event.food_policy,
        "alcohol_policy": event.alcohol_policy,
        "special_requests": event.special_requests,
        "proposal_check_status": event.proposal_check_status,
        "status": event.status,
        "lifecycle_status": event.lifecycle_status,
        "risk_assess_result": event.risk_assess_result,
        "proposal_check_result": event.proposal_check_result,
    }


def _live_issue_payload(issue: EventLiveIssue) -> dict[str, Any]:
    return {
        "id": issue.id,
        "reporter_user_id": issue.reporter_user_id,
        "category": issue.category,
        "title": issue.title,
        "description": issue.description,
        "status": issue.status,
        "reported_at": issue.reported_at.isoformat() if issue.reported_at else None,
        "resolved_at": issue.resolved_at.isoformat() if issue.resolved_at else None,
        "metadata_json": issue.metadata_json,
    }


def _review_payload(review: EventReview) -> dict[str, Any]:
    return {
        "id": review.id,
        "user_id": review.user_id,
        "overall_experience_rating": review.overall_experience_rating,
        "space_suitability": review.space_suitability,
        "atmosphere_keywords": review.atmosphere_keywords,
        "one_line_comment": review.one_line_comment,
        "space_rating": review.space_rating,
        "content_rating": review.content_rating,
        "operation_rating": review.operation_rating,
        "food_rating": review.food_rating,
        "additional_comments": review.additional_comments,
        "operation_adjustment_feedback": review.operation_adjustment_feedback,
        "final_open_comments": review.final_open_comments,
        "rule_change_contexts": review.apind_rule_change_contexts or [],
        "rule_change_analysis_status": review.apind_rule_change_analysis_status,
        "rule_change_analyzed_at": (
            review.apind_rule_change_analyzed_at.isoformat() if review.apind_rule_change_analyzed_at else None
        ),
        "created_at": review.created_at.isoformat() if review.created_at else None,
    }


def _event_reference_at(event: Event) -> datetime:
    # 룰 변경 판단은 이벤트가 종료되고 리뷰가 제출된 이후에 수행된다. 예정
    # 종료시각을 기준으로 삼으면 종료 후 작성된 현재 리뷰가 60일 집계에서 빠져
    # 피드백 기반 트리거가 영구적으로 충족되지 않을 수 있다.
    return utc_now_naive()


def _string_value(value: Any, default: str) -> str:
    text = str(value or "").strip()
    return text if text else default


def _issue_pattern_key(issue: EventLiveIssue) -> tuple[str, str]:
    metadata = issue.metadata_json if isinstance(issue.metadata_json, dict) else {}
    issue_type = _string_value(metadata.get("issue_type") or metadata.get("type") or issue.category, "other").lower()
    target = _string_value(
        metadata.get("target")
        or metadata.get("target_id")
        or metadata.get("target_type")
        or metadata.get("rule_key")
        or metadata.get("location")
        or metadata.get("area"),
        "space",
    ).lower()
    return issue_type, target


def _issue_type(issue: EventLiveIssue) -> str:
    return _issue_pattern_key(issue)[0]


def _issue_is_high_risk(issue: EventLiveIssue) -> bool:
    metadata = issue.metadata_json if isinstance(issue.metadata_json, dict) else {}
    issue_type = _issue_type(issue)
    severity = str(metadata.get("severity") or metadata.get("risk_level") or "").strip().lower()
    if issue_type in RULE_CHANGE_HIGH_RISK_ISSUE_TYPES:
        return True
    if severity in {"high", "critical", "severe"}:
        return True
    return any(bool(metadata.get(key)) for key in ("high_risk", "safety", "legal", "civil_complaint", "facility_damage"))


def _issue_is_simple_resolved(issue: EventLiveIssue) -> bool:
    if _issue_is_high_risk(issue) or issue.status != "RESOLVED":
        return False
    metadata = issue.metadata_json if isinstance(issue.metadata_json, dict) else {}
    if metadata.get("resolution_result") not in {None, "FULLY_RESOLVED"}:
        return False
    evaluations = metadata.get("evaluations")
    if not isinstance(evaluations, dict):
        return True
    return not any(
        isinstance(value, dict) and value.get("result") == "NEEDS_IMPROVEMENT"
        for value in evaluations.values()
    )


def _issue_reporter_diversity(issue_rows: list[EventLiveIssue]) -> list[dict[str, Any]]:
    reporters_by_type: dict[str, set[int]] = defaultdict(set)
    for issue in issue_rows:
        if _issue_is_simple_resolved(issue):
            continue
        reporters_by_type[_issue_type(issue)].add(int(issue.reporter_user_id))
    return [
        {"issue_type": issue_type, "reporter_count": len(reporters)}
        for issue_type, reporters in sorted(reporters_by_type.items())
        if len(reporters) >= 2
    ]


def _negative_feedback_contexts(review: EventReview) -> list[str]:
    contexts: list[str] = []
    if str(review.space_suitability or "").lower() == "disappointing":
        contexts.append("space_suitability")
    if str(review.operation_adjustment_feedback or "").lower() in {"needed", "strongly_needed"}:
        contexts.append("operation_adjustment")
    rating_fields = {
        "overall_experience": review.overall_experience_rating,
        "space_rating": review.space_rating,
        "content_rating": review.content_rating,
        "operation_rating": review.operation_rating,
        "food_rating": review.food_rating,
    }
    for key, value in rating_fields.items():
        if value is not None and int(value) <= RULE_CHANGE_REVIEW_NEGATIVE_MAX_RATING:
            contexts.append(key)
    return sorted(set(contexts))


def _review_mentions_rule_confusion(review: EventReview) -> bool:
    text = " ".join(
        str(value or "")
        for value in (
            review.one_line_comment,
            review.additional_comments,
            review.operation_adjustment_feedback,
            review.final_open_comments,
        )
    )
    return any(keyword in text for keyword in RULE_CHANGE_CONFUSION_KEYWORDS)


def _peer_review_payload(opinion: EventDeliberationPeerOpinion) -> dict[str, Any]:
    for payload in (opinion.submitted_payload, opinion.draft_payload):
        if isinstance(payload, dict) and isinstance(payload.get("evidence_review"), dict):
            return payload["evidence_review"]
    return {}


def _learning_contexts_from_peer_opinion(opinion: EventDeliberationPeerOpinion) -> list[str]:
    review = _peer_review_payload(opinion)
    decision = str(review.get("decision") or "").upper()
    if decision not in RULE_CHANGE_LEARNING_DECISIONS:
        return []
    reason_tags = review.get("reason_tags")
    if isinstance(reason_tags, list):
        contexts = [str(tag).strip().lower() for tag in reason_tags if str(tag).strip()]
        if contexts:
            return sorted(set(contexts))
    return [decision.lower()]


def _proof_payload_success(payload: dict[str, Any] | None, key: str) -> bool:
    if not isinstance(payload, dict):
        return False
    result = payload.get(key)
    if not isinstance(result, dict):
        return False
    if result.get("success") is True:
        return True
    body = result.get("response_body")
    return isinstance(body, dict) and body.get("success") is True


def _adjustment_keys_from_deliberation(deliberation: EventDeliberation) -> list[str]:
    approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
    keys: list[str] = []
    light = approval_context.get("light_adjustment") if isinstance(approval_context.get("light_adjustment"), dict) else {}
    for source_key in ("applied_policy", "proposer_submission"):
        source = light.get(source_key) if isinstance(light.get(source_key), dict) else {}
        raw_adjustments = source.get("approved_adjustments") or source.get("proposed_adjustments")
        if isinstance(raw_adjustments, list):
            for item in raw_adjustments:
                if isinstance(item, dict):
                    key = item.get("field_key") or item.get("field") or item.get("key") or item.get("label") or item.get("title")
                    if key:
                        keys.append(str(key).strip().lower())
    deliberate = approval_context.get("api_and_d_deliberate") if isinstance(approval_context.get("api_and_d_deliberate"), dict) else {}
    body = deliberate.get("response_body") if isinstance(deliberate.get("response_body"), dict) else {}
    option_a = body.get("option_a") if isinstance(body.get("option_a"), dict) else {}
    raw_adjustments = option_a.get("adjustments") if isinstance(option_a.get("adjustments"), list) else []
    for item in raw_adjustments:
        if isinstance(item, dict):
            key = item.get("field_key") or item.get("field") or item.get("key") or item.get("label") or item.get("title")
            if key:
                keys.append(str(key).strip().lower())
    return sorted(set(key for key in keys if key))


def _proof_failure_contexts(attendance: EventAttendanceLog) -> list[str]:
    metadata = attendance.metadata_json if isinstance(attendance.metadata_json, dict) else {}
    checkout = metadata.get("checkout") if isinstance(metadata.get("checkout"), dict) else {}
    contexts: list[str] = []
    checklist = checkout.get("checklist") if isinstance(checkout.get("checklist"), dict) else {}
    for key, value in checklist.items():
        if value is False:
            contexts.append(f"checklist::{key}")
    images = checkout.get("images") if isinstance(checkout.get("images"), list) else []
    if checkout and not images:
        contexts.append("proof_image_missing")
    # Post-use image AI review is advisory-only. Its result or a temporary
    # APIND failure must not become a rule-change signal.
    return sorted(set(contexts))


def _counter_items(counter: Counter, min_count: int) -> list[dict[str, Any]]:
    return [
        {"key": "::".join(key) if isinstance(key, tuple) else str(key), "count": count}
        for key, count in counter.most_common()
        if count >= min_count
    ]


async def build_rule_change_trigger_context(session: AsyncSession, event: Event) -> dict[str, Any]:
    """Evaluate Policy 2.0 rule-adjustment trigger gates for a single space.

    The policy document defines conceptual fields like IssueLog.target,
    context_tag, HostReflection, and PeerConfirmation. Current DML data does
    not have one-to-one columns for all of them, so this evaluator uses stable
    derived keys from the existing issue, review, and peer evidence records.
    """

    reference_at = _event_reference_at(event)
    window_start = reference_at - timedelta(days=RULE_CHANGE_TRIGGER_WINDOW_DAYS)

    issue_rows = list(
        (
            await session.execute(
                select(EventLiveIssue)
                .join(Event, Event.id == EventLiveIssue.event_id)
                .where(
                    Event.space_id == event.space_id,
                    Event.deleted_at.is_(None),
                    EventLiveIssue.deleted_at.is_(None),
                    EventLiveIssue.reported_at >= window_start,
                    EventLiveIssue.reported_at <= reference_at,
                )
            )
        )
        .scalars()
        .all()
    )
    review_rows = list(
        (
            await session.execute(
                select(EventReview)
                .join(Event, Event.id == EventReview.event_id)
                .where(
                    Event.space_id == event.space_id,
                    Event.deleted_at.is_(None),
                    EventReview.deleted_at.is_(None),
                    EventReview.created_at >= window_start,
                    EventReview.created_at <= reference_at,
                )
            )
        )
        .scalars()
        .all()
    )
    peer_rows = list(
        (
            await session.execute(
                select(EventDeliberationPeerOpinion)
                .join(EventDeliberation, EventDeliberation.id == EventDeliberationPeerOpinion.deliberation_id)
                .where(
                    EventDeliberation.space_id == event.space_id,
                    EventDeliberation.deleted_at.is_(None),
                    EventDeliberationPeerOpinion.deleted_at.is_(None),
                    EventDeliberationPeerOpinion.submitted_at.is_not(None),
                    EventDeliberationPeerOpinion.submitted_at >= window_start,
                    EventDeliberationPeerOpinion.submitted_at <= reference_at,
                )
            )
        )
        .scalars()
        .all()
    )
    deliberation_rows = list(
        (
            await session.execute(
                select(EventDeliberation).where(
                    EventDeliberation.space_id == event.space_id,
                    EventDeliberation.deleted_at.is_(None),
                    EventDeliberation.updated_at >= window_start,
                    EventDeliberation.updated_at <= reference_at,
                )
            )
        )
        .scalars()
        .all()
    )
    attendance_rows = list(
        (
            await session.execute(
                select(EventAttendanceLog)
                .join(Event, Event.id == EventAttendanceLog.event_id)
                .where(
                    Event.space_id == event.space_id,
                    Event.deleted_at.is_(None),
                    EventAttendanceLog.deleted_at.is_(None),
                    EventAttendanceLog.checked_out_at.is_not(None),
                    EventAttendanceLog.checked_out_at >= window_start,
                    EventAttendanceLog.checked_out_at <= reference_at,
                )
            )
        )
        .scalars()
        .all()
    )
    payment_rows = list(
        (
            await session.execute(
                select(EventPayment)
                .join(Event, Event.id == EventPayment.event_id)
                .where(
                    Event.space_id == event.space_id,
                    Event.deleted_at.is_(None),
                    EventPayment.deleted_at.is_(None),
                    EventPayment.status == "COMPLETED",
                    EventPayment.updated_at >= window_start,
                    EventPayment.updated_at <= reference_at,
                )
            )
        )
        .scalars()
        .all()
    )

    weighted_issue_rows = [issue for issue in issue_rows if not _issue_is_simple_resolved(issue)]
    issue_counter: Counter[tuple[str, str]] = Counter(_issue_pattern_key(issue) for issue in weighted_issue_rows)
    issue_type_counter: Counter[str] = Counter(_issue_type(issue) for issue in weighted_issue_rows)
    feedback_counter: Counter[str] = Counter(
        context
        for review in review_rows
        for context in _negative_feedback_contexts(review)
    )
    rule_confusion_counter: Counter[str] = Counter(
        "rule_confusion"
        for review in review_rows
        if _review_mentions_rule_confusion(review)
    )
    learning_counter: Counter[str] = Counter(
        context
        for opinion in peer_rows
        for context in _learning_contexts_from_peer_opinion(opinion)
    )
    adjustment_counter: Counter[str] = Counter(
        key
        for deliberation in deliberation_rows
        for key in _adjustment_keys_from_deliberation(deliberation)
    )
    proof_failure_counter: Counter[str] = Counter(
        context
        for attendance in attendance_rows
        for context in _proof_failure_contexts(attendance)
    )

    issue_patterns = _counter_items(issue_counter, RULE_CHANGE_TRIGGER_MIN_REPEAT)
    repeated_issue_queue_patterns = _counter_items(issue_type_counter, RULE_REVIEW_QUEUE_REPEATED_ISSUE_MIN_COUNT)
    feedback_patterns = _counter_items(feedback_counter, RULE_CHANGE_TRIGGER_MIN_REPEAT)
    rule_confusion_patterns = _counter_items(rule_confusion_counter, RULE_CHANGE_TRIGGER_MIN_REPEAT)
    learning_patterns = _counter_items(learning_counter, RULE_CHANGE_TRIGGER_MIN_REPEAT)
    repeated_adjustment_patterns = _counter_items(adjustment_counter, RULE_CHANGE_TRIGGER_MIN_REPEAT)
    proof_failure_patterns = _counter_items(proof_failure_counter, RULE_CHANGE_TRIGGER_MIN_REPEAT)
    high_risk_issues = [
        {"issue_id": issue.id, "issue_type": _issue_type(issue), "category": issue.category, "title": issue.title}
        for issue in weighted_issue_rows
        if _issue_is_high_risk(issue)
    ]
    reporter_diversity = _issue_reporter_diversity(weighted_issue_rows)

    completed_peer_verifications = sum(
        1
        for opinion in peer_rows
        if str(_peer_review_payload(opinion).get("decision") or "").upper() in RULE_CHANGE_COMPLETED_PEER_DECISIONS
    )
    completed_usage_proofs = sum(
        1
        for payment in payment_rows
        if _proof_payload_success(payment.external_payment_payload, "did_usage_proof")
        or _proof_payload_success(payment.external_payment_payload, "did_contract")
    )
    reliability_count = completed_peer_verifications + completed_usage_proofs

    companion_signal_count = sum(feedback_counter.values()) + sum(learning_counter.values())
    triggers: list[dict[str, Any]] = []
    if issue_patterns and companion_signal_count > 0:
        triggers.append(
            {
                "name": "Issue_pattern_trigger",
                "reason": "동일 space_id + issue_type + target 2회 이상이며 feedback/peer 신호가 동반됨",
                "patterns": issue_patterns,
            }
        )
    if feedback_patterns:
        triggers.append(
            {
                "name": "Feedback_signal_trigger",
                "reason": "동일 context_tag에서 부정/불편 피드백 2회 이상",
                "patterns": feedback_patterns,
            }
        )
    if learning_patterns:
        triggers.append(
            {
                "name": "Learning_flag_trigger",
                "reason": "피어 확인 결과 일부 보완/추가 확인 필요가 동일 맥락에서 2회 이상",
                "patterns": learning_patterns,
            }
        )

    queue_triggers: list[dict[str, Any]] = []
    if repeated_issue_queue_patterns:
        queue_triggers.append(
            {
                "name": "repeated_issue",
                "reason": "최근 60일 내 동일 space_id + issue_type 3회 이상",
                "patterns": repeated_issue_queue_patterns,
            }
        )
    if reporter_diversity:
        queue_triggers.append(
            {
                "name": "diverse_reporters",
                "reason": "서로 다른 사용자 2명 이상이 유사한 문제를 제기",
                "patterns": reporter_diversity,
            }
        )
    if high_risk_issues:
        queue_triggers.append(
            {
                "name": "high_risk_issue",
                "reason": "안전, 법적 책임, 민원, 시설 훼손 등 고위험 이슈 1회 이상",
                "items": high_risk_issues,
            }
        )
    if repeated_adjustment_patterns:
        queue_triggers.append(
            {
                "name": "repeated_adjustment",
                "reason": "동일한 조건 조정이 2회 이상 반복",
                "patterns": repeated_adjustment_patterns,
            }
        )
    if rule_confusion_patterns:
        queue_triggers.append(
            {
                "name": "rule_confusion",
                "reason": "사용자가 동일한 규칙을 반복적으로 오해하거나 문의",
                "patterns": rule_confusion_patterns,
            }
        )
    if proof_failure_patterns:
        queue_triggers.append(
            {
                "name": "proof_failure",
                "reason": "ProofPackage 누락, 사진 불충분, 체크리스트 미완료가 반복",
                "patterns": proof_failure_patterns,
            }
        )
    if learning_patterns:
        queue_triggers.append(
            {
                "name": "peer_confirmation_failure",
                "reason": "Peer Confirmation에서 추가 증거 요청 또는 미해결 판단이 반복",
                "patterns": learning_patterns,
            }
        )

    blocked_reasons: list[str] = []
    if issue_patterns and companion_signal_count == 0:
        blocked_reasons.append("issue_pattern_without_feedback_or_peer_signal")
    if not triggers and not queue_triggers:
        blocked_reasons.append("repeat_threshold_not_met")
    if reliability_count < 1:
        blocked_reasons.append("proof_or_peer_verification_not_completed")
    queue_registered = bool(queue_triggers) and reliability_count >= 1

    return {
        "triggered": (bool(triggers) or bool(queue_triggers)) and reliability_count >= 1,
        "policy_version": "2.0+2.5",
        "scope": "single_space",
        "space_id": event.space_id,
        "event_id": event.id,
        "window": {
            "days": RULE_CHANGE_TRIGGER_WINDOW_DAYS,
            "from": f"{window_start.isoformat()}Z",
            "to": f"{reference_at.isoformat()}Z",
        },
        "criteria": {
            "repeat_min_count": RULE_CHANGE_TRIGGER_MIN_REPEAT,
            "queue_repeated_issue_min_count": RULE_REVIEW_QUEUE_REPEATED_ISSUE_MIN_COUNT,
            "requires_feedback_or_peer_companion_for_issue": True,
            "requires_proof_or_peer_verification": True,
            "simple_fully_resolved_issues_count_as_low_weight": True,
        },
        "triggers": triggers,
        "rule_review_queue": {
            "registered": queue_registered,
            "item_type": "RuleReviewQueueItem" if queue_registered else None,
            "rule_change_level": "Space-level Rule Change",
            "candidate_type": "RuleReviewCandidate" if queue_registered else None,
            "triggers": queue_triggers,
            "evidence_snapshot_sources": [
                "IssueLog(EventLiveIssue)",
                "ProofPackage(EventAttendanceLog.checkout)",
                "PeerConfirmation(EventDeliberationPeerOpinion.evidence_review)",
                "DeliberationSummary(EventDeliberation.approval_context)",
                "ParticipantFeedback(EventReview)",
            ],
        },
        "effective_policy": {
            "default_application": "Next Event / Pending Proposal",
            "applies_to_existing_bookings": False,
            "requires_reconsent": False,
            "emergency_override": bool(high_risk_issues),
            "rollback_available": True,
            "ai_role": "draft_only",
            "final_approval_required": True,
        },
        "blocked_reasons": blocked_reasons,
        "signal_counts": {
            "issue_log_count": len(issue_rows),
            "weighted_issue_log_count": len(weighted_issue_rows),
            "simple_resolved_issue_count": len(issue_rows) - len(weighted_issue_rows),
            "negative_feedback_count": sum(feedback_counter.values()),
            "rule_confusion_count": sum(rule_confusion_counter.values()),
            "peer_learning_flag_count": sum(learning_counter.values()),
            "repeated_adjustment_count": sum(adjustment_counter.values()),
            "proof_failure_count": sum(proof_failure_counter.values()),
            "completed_peer_verification_count": completed_peer_verifications,
            "completed_usage_proof_count": completed_usage_proofs,
        },
        "derived_patterns": {
            "issue_patterns": _counter_items(issue_counter, 1),
            "issue_type_patterns": _counter_items(issue_type_counter, 1),
            "feedback_patterns": _counter_items(feedback_counter, 1),
            "rule_confusion_patterns": _counter_items(rule_confusion_counter, 1),
            "learning_patterns": _counter_items(learning_counter, 1),
            "adjustment_patterns": _counter_items(adjustment_counter, 1),
            "proof_failure_patterns": _counter_items(proof_failure_counter, 1),
        },
    }


async def build_rule_change_signal_payload(session: AsyncSession, event_id: int) -> dict[str, Any] | None:
    stmt = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(selectinload(Event.space), selectinload(Event.deliberation))
    )
    event = (await session.execute(stmt)).scalar_one_or_none()
    if event is None:
        return None

    space = event.space
    if space is None:
        return None

    issues = list(
        (
            await session.execute(
                select(EventLiveIssue)
                .where(EventLiveIssue.event_id == event.id, EventLiveIssue.deleted_at.is_(None))
                .order_by(EventLiveIssue.reported_at.asc(), EventLiveIssue.id.asc())
            )
        )
        .scalars()
        .all()
    )
    reviews = list(
        (
            await session.execute(
                select(EventReview)
                .where(EventReview.event_id == event.id, EventReview.deleted_at.is_(None))
                .order_by(EventReview.created_at.asc(), EventReview.id.asc())
            )
        )
        .scalars()
        .all()
    )
    deliberation = event.deliberation

    trigger_context = await build_rule_change_trigger_context(session, event)

    return {
        "space_id": str(space.space_id),
        "event_id": event.id,
        "approval_type": _approval_type(event),
        "dml_space_id": event.space_id,
        "rule_change_trigger": trigger_context,
        "event_original": _event_original_payload(event, space),
        "approval_context": deliberation.approval_context if isinstance(deliberation, EventDeliberation) else None,
        "live_feedback": [_live_issue_payload(issue) for issue in issues],
        "event_reviews": [_review_payload(review) for review in reviews],
        "review_context_policy": {
            "window_days": RULE_CHANGE_TRIGGER_WINDOW_DAYS,
            "repeat_min_count": RULE_CHANGE_TRIGGER_MIN_REPEAT,
            "minimum_confidence": RULE_CHANGE_CONTEXT_MIN_CONFIDENCE,
            "aggregation_key": ["space_id", "context_tag", "direction"],
            "count_same_review_once": True,
        },
    }


async def _rule_change_signal_prerequisites(session: AsyncSession, event_id: int) -> tuple[Event | None, str | None]:
    from app.models.operating_history import OperatingCase
    from app.services.operating_history_service import now
    event = await session.get(Event, event_id)
    if event is None or event.deleted_at is not None:
        return None, "event_or_space_not_found"
    if event.lifecycle_status != "EVENT_COMPLETED":
        return event, "event_not_completed"
    case = (await session.execute(select(OperatingCase).where(OperatingCase.event_id == event_id,
        OperatingCase.expires_at > now()))).scalar_one_or_none()
    if case is None or case.facts["outcome"] == "INSUFFICIENT" or not case.facts.get("approved") or not case.facts.get("rule_verified"):
        return event, "operating_confirmation_required"
    return event, None


async def submit_rule_change_signal_for_event(session: AsyncSession, event_id: int) -> dict[str, Any]:
    # All three approval routes use owner-confirmed operating facts. Raw review
    # text/photos are not copied into indefinite signal/workflow log payloads.
    from app.services.operating_history_service import enqueue_operating_signal
    return await enqueue_operating_signal(session, event_id)


def _extract_current_items(body: Any) -> list[dict[str, Any]]:
    if not isinstance(body, dict):
        return []
    items = body.get("items")
    if isinstance(items, list):
        return [item for item in items if isinstance(item, dict)]
    return []


def _proposal_status_from_apind_item(item: dict[str, Any]) -> str:
    return str(item.get("proposal_status") or item.get("status") or "PROPOSED").strip().upper()


async def _enqueue_rule_change_proposal_notification(
    session: AsyncSession, *, space: Space, proposal: ApindRuleChangeProposal | None = None,
    local_deliberation_id: int | None = None,
) -> None:
    # Legacy deliberation candidates keep their existing path. APIND arrival is
    # independent of DML's evidence/approval gates, with one notice per source ID.
    if proposal is None or proposal.decision_status != "pending" or proposal.proposal_status != "PROPOSED" or not proposal.proposed_changes:
        return
    from sqlalchemy.dialects.postgresql import insert
    from app.schemas.notifications import PushNotificationType
    from app.services.push_notification_service import enqueue_push_notification

    user_id = _space_owner_user_id(space)
    if user_id is None:
        return
    delivery_id = (await session.execute(insert(RuleChangeNotificationDelivery).values(
        apind_proposal_id=proposal.apind_proposal_id, dml_proposal_id=proposal.dml_proposal_id,
        space_id=space.id, user_id=user_id,
    ).on_conflict_do_nothing(constraint="uq_rule_change_notification_delivery")
        .returning(RuleChangeNotificationDelivery.id))).scalar_one_or_none()
    if delivery_id is None:
        return
    notification = await enqueue_push_notification(session, user_id=user_id,
        notification_type=PushNotificationType.RULE_CHANGE_PROPOSAL_CREATED, category="rule_change",
        action_code="RULE_CHANGE_PROPOSAL_CREATED", title="공간 규칙 변경 제안",
        body="운영 사례에 따른 변경 근거를 확인해주세요.",
        target_endpoint=f"/api/spaces/{space.id}/rule-change/proposals/{proposal.dml_proposal_id}",
        target_params={"space_id": space.id, "proposal_id": proposal.dml_proposal_id},
        payload={"kind": "rule_change_proposal", "space_id": space.id,
            "proposal_id": proposal.dml_proposal_id, "apind_proposal_id": proposal.apind_proposal_id})
    await session.execute(RuleChangeNotificationDelivery.__table__.update()
        .where(RuleChangeNotificationDelivery.id == delivery_id).values(notification_id=notification.id))


async def enqueue_local_rule_change_proposal_notification(session: AsyncSession, *, deliberation: EventDeliberation, space: Space) -> None:
    # Reuse the same comparison that makes the proposal visible in the rule UI.
    from app.routes.spaces import _extract_rule_change_comparison
    context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
    decision = context.get("space_rule_change") if isinstance(context.get("space_rule_change"), dict) else {}
    if deliberation.status != "COMPLETED" or decision.get("decision") in {"APPLY", "KEEP", "REWORK_REQUESTED"}:
        return
    active = next((r for r in space.space_rule_sets if r.is_active and r.deleted_at is None), None)
    admin_rules = active.admin_rules if active and isinstance(active.admin_rules, dict) else {}
    _, comparison = _extract_rule_change_comparison(deliberation, admin_rules)
    if comparison:
        await _enqueue_rule_change_proposal_notification(session, space=space, local_deliberation_id=int(deliberation.id))


async def _upsert_current_items(
    session: AsyncSession,
    *,
    space: Space,
    response_body: Any,
) -> list[ApindRuleChangeProposal]:
    stored: list[ApindRuleChangeProposal] = []
    notification_candidates: list[ApindRuleChangeProposal] = []
    for item in _extract_current_items(response_body):
        apind_proposal_id = str(item.get("proposal_id") or "").strip()
        if not apind_proposal_id:
            continue

        existing = (
            await session.execute(
                select(ApindRuleChangeProposal).where(
                    ApindRuleChangeProposal.apind_proposal_id == apind_proposal_id,
                    ApindRuleChangeProposal.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()

        if existing is not None and existing.space_id != space.id:
            raise ValueError("APIND_PROPOSAL_SPACE_MISMATCH")

        proposal_status = _proposal_status_from_apind_item(item)
        if proposal_status in APIND_WITHDRAWN_PROPOSAL_STATUSES:
            # APIND sends a terminal status with the same proposal ID when a
            # review edit invalidates the evidence. Keep the raw event for
            # audit, but remove it from DML's pending approval queue.
            if existing is not None:
                existing.proposal_status = proposal_status
                existing.decision_status = "withdrawn"
                existing.summary = item.get("summary") or existing.summary
                existing.proposed_changes = []
                if isinstance(item.get("evidence_summary"), dict):
                    existing.evidence_summary = item["evidence_summary"]
                existing.raw_response = item
                stored.append(existing)
                await add_rule_change_workflow_log(
                    session,
                    workflow_step="PROPOSAL_WITHDRAWN",
                    status="SUCCESS",
                    space_id=space.id,
                    apind_space_id=str(space.space_id),
                    apind_proposal_id=existing.apind_proposal_id,
                    dml_proposal_id=existing.dml_proposal_id,
                    payload={"proposal_status": proposal_status},
                    response=item,
                )
            continue

        proposed_changes = item.get("proposed_changes") if isinstance(item.get("proposed_changes"), list) else []
        if proposal_status != "PROPOSED" or not proposed_changes:
            continue

        # A stale current response must not reopen a locally completed decision
        # while its callback is being retried.
        if existing is not None and existing.decision_status in {"applied", "kept", "rework_requested"}:
            continue

        if existing is not None:
            from app.models.operating_history import OperatingRuleProposal
            review = (await session.execute(select(OperatingRuleProposal).where(
                OperatingRuleProposal.apind_proposal_id == apind_proposal_id))).scalar_one_or_none()
            if review is not None and any(i["status"] in {"APPLIED", "REJECTED"} for i in review.items):
                # current may return only the remaining items after a partial decision.
                # Keep the original item order/snapshot so its mapping stays stable.
                original = Counter(json.dumps(i, sort_keys=True, ensure_ascii=False) for i in existing.proposed_changes)
                incoming = Counter(json.dumps(i, sort_keys=True, ensure_ascii=False) for i in proposed_changes)
                if incoming <= original:
                    proposed_changes = existing.proposed_changes

        is_new = existing is None
        was_pending = is_new or existing.decision_status == "pending"
        if is_new:
            existing = ApindRuleChangeProposal(
                space_id=space.id,
                apind_space_id=str(space.space_id),
                apind_proposal_id=apind_proposal_id,
                dml_proposal_id=dml_proposal_id_from_apind(apind_proposal_id),
            )
            session.add(existing)

        existing.space_id = space.id
        existing.apind_space_id = str(space.space_id)
        existing.proposal_status = proposal_status
        existing.decision_status = "pending"
        existing.summary = item.get("summary")
        existing.proposed_changes = proposed_changes
        existing.evidence_summary = item.get("evidence_summary") if isinstance(item.get("evidence_summary"), dict) else None
        existing.raw_response = item
        stored.append(existing)
        if was_pending:
            notification_candidates.append(existing)
        await add_rule_change_workflow_log(
            session,
            workflow_step="PROPOSAL_STORED",
            status="SUCCESS",
            space_id=space.id,
            apind_space_id=str(space.space_id),
            apind_proposal_id=existing.apind_proposal_id,
            dml_proposal_id=existing.dml_proposal_id,
            payload={"proposal_status": proposal_status, "proposed_change_count": len(proposed_changes)},
            response=item,
        )

    if stored:
        await session.flush()
    for proposal in notification_candidates:
        # The delivery table's unique key makes this safe for retried syncs and
        # backfills pending proposals that were created before notifications.
        await _enqueue_rule_change_proposal_notification(session, space=space, proposal=proposal)
    return stored


async def fetch_and_store_current_for_space(session: AsyncSession, space: Space) -> list[ApindRuleChangeProposal]:
    status_code, body = await api_and_d_client.get_current_rule_change_proposals(str(space.space_id))
    ok = 200 <= int(status_code or 0) < 300
    await add_rule_change_workflow_log(
        session,
        workflow_step="CURRENT_FETCHED",
        status=_workflow_status(ok),
        space_id=space.id,
        apind_space_id=str(space.space_id),
        payload={"method": "GET", "path": f"/api/rule-change-proposals/current/{space.space_id}"},
        response={"status_code": status_code, "body": body},
    )
    if not (200 <= int(status_code or 0) < 300):
        logger.warning("APIND current proposals fetch failed: space_id=%s status=%s body=%s", space.id, status_code, body)
        return []
    return await _upsert_current_items(session, space=space, response_body=body)


async def fetch_and_store_current_for_spaces(session: AsyncSession, spaces: list[Space]) -> list[ApindRuleChangeProposal]:
    # Backfill pending local candidates independently of APIND availability.
    space_by_id = {space.id: space for space in spaces}
    if space_by_id:
        delivered = select(RuleChangeNotificationDelivery.id).where(
            RuleChangeNotificationDelivery.dml_proposal_id == "deliberation-" + cast(EventDeliberation.id, String),
            RuleChangeNotificationDelivery.space_id == EventDeliberation.space_id,
        ).exists()
        pending = (await session.execute(select(EventDeliberation).where(
            EventDeliberation.space_id.in_(space_by_id), EventDeliberation.deleted_at.is_(None),
            EventDeliberation.status == "COMPLETED", ~delivered,
        ))).scalars().all()
        for deliberation in pending:
            await enqueue_local_rule_change_proposal_notification(session, deliberation=deliberation, space=space_by_id[deliberation.space_id])
    space_by_external_id = {str(space.space_id): space for space in spaces if space.space_id}
    if not space_by_external_id:
        return []

    status_code, body = await api_and_d_client.get_current_rule_change_proposals_bulk(list(space_by_external_id.keys()))
    ok = 200 <= int(status_code or 0) < 300
    for space in space_by_external_id.values():
        await add_rule_change_workflow_log(
            session,
            workflow_step="CURRENT_FETCHED",
            status=_workflow_status(ok),
            space_id=space.id,
            apind_space_id=str(space.space_id),
            payload={"method": "POST", "path": "/api/rule-change-proposals/current/bulk"},
            response={"status_code": status_code, "body": body},
        )
    if not (200 <= int(status_code or 0) < 300):
        logger.warning("APIND bulk current proposals fetch failed: status=%s body=%s", status_code, body)
        return []
    if not isinstance(body, dict) or not isinstance(body.get("items"), list):
        return []

    stored: list[ApindRuleChangeProposal] = []
    for group in body.get("items") or []:
        if not isinstance(group, dict):
            continue
        space = space_by_external_id.get(str(group.get("space_id")))
        if space is None:
            continue
        stored.extend(await _upsert_current_items(session, space=space, response_body={"items": group.get("items")}))
    return stored


async def send_decision_callback(
    session: AsyncSession,
    proposal: ApindRuleChangeProposal,
    decision: str,
) -> bool:
    proposal.callback_status = "PENDING"
    proposal.callback_last_attempt_at = datetime.utcnow()
    proposal.callback_retry_count = int(proposal.callback_retry_count or 0) + 1
    await session.flush()

    status_code, body = await api_and_d_client.send_rule_change_decision(proposal.apind_proposal_id, decision)
    ok = 200 <= int(status_code or 0) < 300
    if ok:
        proposal.callback_status = "SYNCED"
        proposal.callback_last_success_at = datetime.utcnow()
        proposal.callback_last_error = None
    else:
        proposal.callback_status = "FAILED"
        proposal.callback_last_error = str(body)[:2000]
        logger.warning(
            "APIND rule-change decision callback failed: proposal_id=%s decision=%s status=%s body=%s",
            proposal.apind_proposal_id,
            decision,
            status_code,
            body,
        )
    await add_rule_change_workflow_log(
        session,
        workflow_step="CALLBACK_SYNCED" if ok else "CALLBACK_FAILED",
        status=_workflow_status(ok),
        space_id=proposal.space_id,
        apind_space_id=proposal.apind_space_id,
        apind_proposal_id=proposal.apind_proposal_id,
        dml_proposal_id=proposal.dml_proposal_id,
        payload={"decision": decision},
        response={"status_code": status_code, "body": body},
    )
    await session.flush()
    return ok
