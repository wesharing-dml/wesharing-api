"""Operating facts and rule decisions, policy v1.3 (2026-10-19).

No original review text, attachment bytes, URLs or AI quotations are copied here.
Counts use confirmed facts; missing historical approvals and S4 membership fail closed.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import JSON, and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_live_issues import EventLiveIssue
from app.models.event_reviews import EventReview
from app.models.apind_rule_change_proposals import ApindRuleChangeProposal
from app.models.events import Event
from app.models.operating_history import (
    OperatingCase, OperatingCaseRevision, OperatingDecision, OperatingEvaluation,
    OperatingFoodNotice, OperatingOutbox, OperatingRuleProposal,
)
from app.models.space_rule_set_histories import SpaceRuleSetHistory
from app.models.space_rule_sets import SpaceRuleSet
from app.models.space_verifications import SpaceVerificationRequest
from app.models.spaces import Space
from app.schemas.operating_history import OperatingCaseRequest

log = logging.getLogger(__name__)
POLICY = "operating-v1.3-20261019"
FOOD_LABEL = "간단한 다과·식사 허용"
FOOD_CODES = ("NO_FOOD_DRINK", "MEALS_ALLOWED")
ALCOHOL_CODES = ("NO_ALCOHOL", "LIMITED_ALCOHOL", "ALCOHOL_ALLOWED")
FIELDS = ("max_capacity", "operation_start", "operation_end", "food_policy_code", "alcohol_policy_code")
LABELS = dict(zip(FIELDS, ("최대 인원", "운영 시작", "운영 종료", "음식 반입", "음주")))
FOOD_VALUES = ("없음", "간단한 다과", "음식 조리")
ALCOHOL_VALUES = ("없음", "제한적 음주", "있음")
KST = ZoneInfo("Asia/Seoul")


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def iso(value):
    return utc(value).isoformat() + "Z"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def fail(code, message, status=409, **details):
    raise HTTPException(status, detail={"code": code, "content": message, **details})


def owner(space, user_id):
    if space.owner_id != f"u_{user_id}":
        fail("OPERATING_OWNER_REQUIRED", "공간 제공자만 확인·정정·승인할 수 있습니다.", 403)


async def active_account(db, user_id):
    from app.models.users import User
    user = await db.get(User, user_id)
    if user is None or user.deleted_at is not None or user.status != "ACTIVE":
        fail("OPERATING_ACTIVE_USER_REQUIRED", "활성 계정으로 이용해주세요.", 403)


def category_key(values):
    # Selected types must be identical. Order and duplicate selection are immaterial.
    return sorted(set(values or []))


def time_bin(start, end):
    start, end = utc(start), utc(end)
    if end <= start:
        raise ValueError("invalid interval")
    found = set()
    cursor = start
    while cursor < end:
        local = cursor.replace(tzinfo=timezone.utc).astimezone(KST)
        found.add("NIGHT" if local.hour < 6 or local.hour >= 22 else "EVENING" if local.hour >= 18 else "DAY")
        # Visit every hour boundary; an end exactly at a boundary never enters the next bin.
        cursor = min(end, cursor.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
    return next(value for value in ("NIGHT", "EVENING", "DAY") if value in found)


def event_conditions(event, values=None):
    from app.utils.timezone_utils import event_window_from_legacy_kst
    v = values or {key: getattr(event, key, None) for key in (
        "activity_date", "activity_end_date", "start_time", "end_time", "expected_participants",
        "categories", "food_policy", "alcohol_policy", "equipment_types",
    )}
    window = event_window_from_legacy_kst(v.get("activity_date"), v.get("start_time"), v.get("activity_end_date"), v.get("end_time"))
    if values is None and event.activity_start_at and event.activity_end_at:
        window = event.activity_start_at, event.activity_end_at
    equipment = v.get("equipment_types")
    amplified = None if equipment is None else any(
        any(word in str(item).lower() for word in ("마이크", "스피커", "음향", "앰프", "microphone", "speaker", "audio", "amp"))
        for item in equipment
    )
    return {
        "participants": v.get("expected_participants"), "categories": category_key(v.get("categories")),
        "start_at": iso(window[0]) if window else None, "end_at": iso(window[1]) if window else None,
        "food": v.get("food_policy"), "alcohol": v.get("alcohol_policy"), "amplified_audio": amplified,
    }


def approved_values_known(value):
    value = value or {}
    if type(value.get("participants")) is not int or value["participants"] < 1:
        return False
    if value.get("food") not in FOOD_VALUES or value.get("alcohol") not in ALCOHOL_VALUES or type(value.get("amplified_audio")) is not bool:
        return False
    try:
        return utc(value["end_at"]) > utc(value["start_at"])
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def structural_context(space):
    # Rule versions, titles and food text are deliberately absent from physical comparability.
    return {key: getattr(space, key, None) for key in ("space_type", "area_size", "building_condition", "safety_equipment_level", "fire_ventilation_level")}


def policy_code(rules, kind):
    codes = (*FOOD_CODES, "LIGHT_SNACKS_ALLOWED") if kind == "food" else ALCOHOL_CODES
    explicit = rules.get(f"{kind}_policy_code") or rules.get(f"{kind}PolicyCode")
    if explicit:
        return explicit if explicit in codes else None
    labels = {
        "food": {
            "반입 금지": "NO_FOOD_DRINK", "음식 반입 금지": "NO_FOOD_DRINK", "음식 및 음료 반입 금지": "NO_FOOD_DRINK",
            "물/음료 포함 모든 음식 섭취 불가": "NO_FOOD_DRINK",
            "간단한 다과 허용": "LIGHT_SNACKS_ALLOWED", "간단한 다과": "LIGHT_SNACKS_ALLOWED",
            "냄새가 나지 않는 음료 및 스낵 허용": "LIGHT_SNACKS_ALLOWED",
            "식사 허용": "MEALS_ALLOWED", "식사류 허용": "MEALS_ALLOWED", "배달 음식/도시락 등 식사 허용": "MEALS_ALLOWED",
            FOOD_LABEL: "MEALS_ALLOWED",
        },
        "alcohol": {
            "반입 금지": "NO_ALCOHOL", "음주 금지": "NO_ALCOHOL", "모든 음주 불가": "NO_ALCOHOL",
            "제한적 음주": "LIMITED_ALCOHOL", "제한적 음주 허용": "LIMITED_ALCOHOL",
            "음주 허용": "ALCOHOL_ALLOWED", "모든 음주 허용": "ALCOHOL_ALLOWED",
        },
    }
    value = rules.get(f"{kind}_policy")
    if value is None and kind == "food":
        value = rules.get("food_beverage_cost")
    if value in codes:
        return value
    return labels[kind].get(value) if isinstance(value, str) else None


def normalize_current_food(rules):
    code = policy_code(rules, "food")
    if code in {"LIGHT_SNACKS_ALLOWED", "MEALS_ALLOWED"}:
        rules.update(food_policy_code="MEALS_ALLOWED", food_policy=FOOD_LABEL)
        rules.pop("foodPolicyCode", None)
    elif code == "NO_FOOD_DRINK":
        rules.update(food_policy_code=code, food_policy="반입 금지")
    return rules


async def load_space(db, space_id, *, lock=False):
    from sqlalchemy.orm import selectinload
    from app.models.norms import SpaceNorm
    from app.models.outcome_affordances import SpaceOutcomeAffordance
    stmt = select(Space).where(Space.id == space_id, Space.deleted_at.is_(None)).options(
        selectinload(Space.space_rule_sets), selectinload(Space.space_images),
        selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
        selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
    )
    # Space precedes its rules in every writer, including owner edits.
    if lock:
        stmt = stmt.with_for_update()
    space = (await db.execute(stmt.execution_options(populate_existing=True))).scalar_one_or_none()
    if space is None:
        fail("SPACE_NOT_FOUND", "공간을 찾을 수 없습니다.", 404)
    rules = [r for r in space.space_rule_sets if r.deleted_at is None]
    rule = next((r for r in rules if r.is_active), None) or next(iter(rules), None)
    if rule is None:
        fail("SPACE_RULE_NOT_FOUND", "공간 규칙을 찾을 수 없습니다.", 404)
    if lock:
        # Reload rules after any wait on the space; never overwrite a concurrent edit.
        rule = (await db.execute(select(SpaceRuleSet).where(SpaceRuleSet.id == rule.id)
            .with_for_update().execution_options(populate_existing=True))).scalar_one()
    return space, rule


async def freeze_submission(db, event, space, *, historical=False):
    if event.submitted_rule_snapshot:
        return
    if not historical:
        space, _ = await load_space(db, space.id, lock=True)
    from app.routes.spaces import _current_rule_revision, _ensure_initial_rule_revision, _rule_set_snapshot
    rules = [r for r in space.space_rule_sets if r.deleted_at is None]
    rule = next((r for r in rules if r.is_active), None) or next(iter(rules), None)
    if rule is None:
        event.submitted_rule_snapshot = {"verified": False, "reason": "RULE_NOT_FOUND"}
        return
    revision = await _current_rule_revision(db, rule)
    snapshot = _rule_set_snapshot(rule)
    if not historical and revision["revision_id"] is None:
        await _ensure_initial_rule_revision(db, rule_set=rule, snapshot=snapshot, created_by_user_id=None)
        revision = await _current_rule_revision(db, rule)
    if historical:
        history = (await db.execute(select(SpaceRuleSetHistory).where(
            SpaceRuleSetHistory.space_rule_set_id == rule.id,
            SpaceRuleSetHistory.created_at <= event.created_at,
            SpaceRuleSetHistory.change_type.is_not(None),
            SpaceRuleSetHistory.deleted_at.is_(None),
        ).order_by(SpaceRuleSetHistory.created_at.desc(), SpaceRuleSetHistory.id.desc()).limit(1))).scalar_one_or_none()
        # A partial audit row is not an original rule snapshot. Never invent one from today's rules.
        if history is None or not isinstance(history.after, dict) or not isinstance(history.after.get("admin_rules"), dict):
            event.submitted_rule_snapshot = {"verified": False, "reason": "HISTORICAL_RULE_UNVERIFIABLE"}
            return
        from app.routes.spaces import _rule_revision_payload
        snapshot, revision = history.after, _rule_revision_payload(history)
    event.submitted_rule_snapshot = {
        "verified": True, "revision": revision, "rule_set": deepcopy(snapshot),
        "opening_hours": deepcopy(space.opening_hours) if not historical else None,
        "structural_context": structural_context(space) if not historical else None,
        "food_semantics": "LEGACY" if historical else POLICY,
        "submitted_at": iso(event.created_at or now()) if historical else iso(now()), "policy_version": POLICY,
        "weekly_operating_schedule": deepcopy(space.weekly_operating_schedule) if not historical else None,
        "norms": deepcopy(space.norms),
        "space_policy_context": {key: deepcopy(getattr(space, key, None)) for key in (
            "noise_settings", "management_settings", "operation_schedule", "pricing_settings", "outcome_affordances")},
    }
    if historical and space.updated_at > event.created_at and (space.norms or space.outcome_affordances or any(
        event.submitted_rule_snapshot["space_policy_context"].values()
    )):
        event.submitted_rule_snapshot = {**event.submitted_rule_snapshot, "verified": False, "reason": "HISTORICAL_CONTEXT_UNVERIFIABLE"}


def frozen_policy_space(event, space):
    snapshot = getattr(event, "submitted_rule_snapshot", None) or {}
    if not snapshot.get("verified"):
        if snapshot:
            fail("OPERATING_ORIGINAL_RULE_UNVERIFIABLE", "신청 당시 규칙을 확인할 수 없어 현재 규칙으로 재판정하지 않았습니다. 조건을 확인해 재제출해주세요.")
        return space
    data = {column.name: getattr(space, column.name) for column in space.__table__.columns}
    rules = deepcopy((snapshot.get("rule_set") or {}).get("admin_rules") or {})
    data.update(opening_hours=snapshot.get("opening_hours"), space_rule_sets=[SimpleNamespace(admin_rules=rules, is_active=True, deleted_at=None)])
    data["weekly_operating_schedule"] = snapshot.get("weekly_operating_schedule")
    for key in ("max_capacity", "min_capacity"):
        if rules.get(key) is not None:
            data[key] = rules[key]
    # evaluate_event_policy_checks reads these derived properties as well.
    data["norms"] = snapshot.get("norms") or []
    data.update(snapshot.get("space_policy_context") or {})
    # Existing mandatory safety checks continue to use current safety facts.
    data["safety_info"] = getattr(space, "safety_info", None)
    data["time_slots"] = getattr(space, "time_slots", None)
    if rules.get("operation_hours"):
        from app.routes.spaces import _apply_operation_period_to_space, _weekly_schedule_from_operation_hours
        view = SimpleNamespace(**data)
        _apply_operation_period_to_space(view, rules)
        for key in ("operation_period_type", "operation_start_date", "operation_end_date"):
            data[key] = getattr(view, key)
        try:
            projection = _weekly_schedule_from_operation_hours(view, rules)
        except ValueError:
            # Reject invalid stored schedules without guessing hours or falling back
            # to today's rules. Do not expose the raw rule value in the response.
            fail(
                "OPERATING_ORIGINAL_SCHEDULE_INVALID",
                "신청에 적용되는 공간 운영시간 또는 운영기간을 확인할 수 없습니다. 공간 제공자가 운영 규칙을 확인해야 합니다.",
            )
        if projection:
            data["weekly_operating_schedule"], data["opening_hours"] = projection
    return SimpleNamespace(**data)


def record_approved_conditions(event, deliberation=None):
    if not (getattr(event, "submitted_rule_snapshot", None) or {}).get("verified"):
        return
    if deliberation is None:
        conditions = event_conditions(event)
    else:
        from app.routes.events import _adjusted_event_values
        conditions = event_conditions(event, _adjusted_event_values(event, deliberation))
    approval_type = getattr(event, "proposal_check_status", None)
    if deliberation is not None and approval_type != "LIGHT_DELIBERATION":
        approval_type = "GENERAL_DELIBERATION"
    event.approved_operation_conditions = {**conditions, "confirmed_at": iso(now()),
        "approval_type": approval_type, "deliberation_id": deliberation.id if deliberation else None}


async def validate_refs(db, event_id, refs, *, allow_deleted=False):
    models = {"CHECKOUT": EventAttendanceLog, "REVIEW": EventReview, "ISSUE": EventLiveIssue}
    available = []
    for ref in refs:
        value = ref.model_dump() if hasattr(ref, "model_dump") else ref
        model = models[value["type"]]
        record = await db.get(model, value["id"])
        if record is None or record.event_id != event_id or (not allow_deleted and record.deleted_at is not None):
            fail("OPERATING_EVIDENCE_INVALID", "해당 모임의 유효한 근거만 연결할 수 있습니다.", 422)
        if value["type"] == "CHECKOUT" and record.checked_out_at is None:
            fail("OPERATING_CHECKOUT_REQUIRED", "종료 증빙이 제출된 체크아웃 기록이 필요합니다.", 422)
        available.append(value)
    return available


async def source_exists(db, event_id, ref):
    try:
        await validate_refs(db, event_id, [ref])
        return True
    except HTTPException:
        return False


async def save_case(db: AsyncSession, event, space, user_id, request: OperatingCaseRequest):
    space, _ = await load_space(db, space.id, lock=True)
    owner(space, user_id)
    await db.execute(select(Event.id).where(Event.id == event.id).with_for_update())
    scheduled_end = event_conditions(event).get("end_at")
    actual_end = getattr(event, "early_ended_at", None) or event.activity_end_at or scheduled_end
    window_end = utc(actual_end) if actual_end is not None else None
    if event.lifecycle_status != "EVENT_COMPLETED" or window_end is None or window_end > now():
        fail("OPERATING_EVENT_NOT_COMPLETED", "실제 운영·종료된 모임만 결과를 확인할 수 있습니다.")
    existing = (await db.execute(select(OperatingCase).where(OperatingCase.event_id == event.id).execution_options(populate_existing=True))).scalar_one_or_none()
    revision = existing.revision if existing else 0
    if request.expected_revision != revision:
        fail("OPERATING_REVISION_CHANGED", "운영 결과가 변경됐습니다. 최신 내용을 확인해주세요.", revision=revision)
    ended_at = utc(request.actual.end_at) if request.actual else existing.ended_at if existing else window_end
    if now() >= ended_at + timedelta(days=180):
        fail("OPERATING_RETENTION_EXPIRED", "모임 종료 후 180일 보관 기간이 지났습니다.", 410)
    refs = await validate_refs(db, event.id, request.evidence)
    if request.outcome != "INSUFFICIENT":
        # Reuse the existing completion/restoration evidence validation, not a new upload copy.
        from app.routes.events import _latest_completion_checkout_attendance, _attendance_metadata
        checkout = await _latest_completion_checkout_attendance(db, event=event)
        if checkout is None:
            fail("OPERATING_REQUIRED_EVIDENCE_MISSING", "필수 종료·복원 증빙을 먼저 제출해주세요.")
        metadata = _attendance_metadata(checkout)
        completion = metadata.get("completion_review") or {}
        if completion.get("decision") not in {"APPROVED", "REJECTED", "FACT_MATCHED", "SUPPLEMENT_REQUIRED", "ADDITIONAL_REVIEW_REQUIRED"}:
            fail("OPERATING_COMPLETION_CONFIRMATION_REQUIRED", "기존 종료·복원 증빙을 확인한 후 실제 운영 결과를 저장해주세요.")
        checkout_data = metadata.get("checkout") or {}
        proof_images = checkout_data.get("images") or []
        if checkout.source == "REVIEW_SUBMISSION":
            review_id = (metadata.get("review_checkout") or {}).get("review_id")
            source_review = await db.get(EventReview, review_id) if review_id else None
            proof_images = (source_review.review_images or []) if source_review and source_review.user_id == event.proposer_id and source_review.deleted_at is None else []
        if len(proof_images) < 2 or checkout.user_id != event.proposer_id:
            fail("OPERATING_REQUIRED_EVIDENCE_MISSING", "필수 종료·복원 증빙을 확인할 수 없습니다. 확인 부족으로 저장해주세요.")
        refs = list({(x["type"], x["id"]): x for x in [*refs, {"type": "CHECKOUT", "id": checkout.id}]}.values())
    for problem in request.problems:
        await validate_refs(db, event.id, [{"type": "ISSUE", "id": problem.issue_id}, *problem.evidence])
        if problem.affected_user_ids is not None:
            from app.models.event_participants import EventParticipant
            people = set((await db.execute(select(EventParticipant.user_id).where(EventParticipant.event_id == event.id))).scalars())
            people.add(event.proposer_id)
            if not set(problem.affected_user_ids).issubset(people):
                fail("OPERATING_AFFECTED_PERSON_INVALID", "영향 인원에는 확인된 해당 모임 관계자만 입력해주세요.", 422)
    for opinion in request.opinions:
        await validate_refs(db, event.id, [opinion.source])
    if request.actual and utc(request.actual.end_at) > now():
        fail("OPERATING_ACTUAL_IN_FUTURE", "미래의 운영 결과를 확정할 수 없습니다.", 422)
    facts = request.model_dump(mode="json", exclude={"expected_revision"})
    people = set()
    unknown_people = False
    for problem in facts["problems"]:
        identifiers = problem.pop("affected_user_ids", None)
        if identifiers is None:
            unknown_people = True
        else:
            people.update(identifiers)
        problem["affected_person_count"] = None if identifiers is None else len(set(identifiers))
    facts["affected_person_count"] = None if unknown_people else len(people)
    if not request.problems and existing and existing.facts.get("confirmed_problem_refs"):
        facts["affected_person_count"] = existing.facts.get("affected_person_count")
    facts.update(event_id=event.id, space_id=space.id, approved=deepcopy(event.approved_operation_conditions),
                 rule_snapshot=deepcopy(event.submitted_rule_snapshot), categories=category_key(event.categories),
                 confirmed_by=user_id, confirmed_at=iso(now()), revision=revision + 1)
    # Case facts retain only needed approval fields, not the full application/rule document.
    snapshot = facts.pop("rule_snapshot") or {}
    facts.update(rule_revision=snapshot.get("revision"), rule_verified=snapshot.get("verified", False),
                 structural_context=snapshot.get("structural_context"), food_semantics=snapshot.get("food_semantics"))
    retained_problems = (existing.facts.get("confirmed_problem_refs") or []) if existing else []
    problem_refs = {p["issue_id"]: p for p in retained_problems}
    for problem in request.problems:
        issue = await db.get(EventLiveIssue, problem.issue_id)
        problem_refs[problem.issue_id] = {"issue_id": problem.issue_id,
            "incident_id": str((issue.metadata_json or {}).get("incident_id") or problem.issue_id)}
    facts["confirmed_problem_refs"] = list(problem_refs.values())
    if request.actual:
        facts["actual"]["start_at"] = iso(request.actual.start_at)
        facts["actual"]["end_at"] = iso(request.actual.end_at)
    expiry = ended_at + timedelta(days=180)
    if existing is None:
        existing = OperatingCase(event_id=event.id, space_id=space.id, revision=revision + 1, facts=facts, ended_at=ended_at, expires_at=expiry)
        db.add(existing)
    else:
        existing.facts, existing.revision = facts, revision + 1
        existing.ended_at, existing.expires_at = ended_at, expiry
        await db.execute(update(OperatingCaseRevision).where(OperatingCaseRevision.event_id == event.id).values(expires_at=expiry))
    db.add(OperatingCaseRevision(event_id=event.id, revision=revision + 1, facts=facts, expires_at=expiry))
    await db.flush()
    reviews = (await db.execute(select(EventReview).where(EventReview.event_id == event.id, EventReview.deleted_at.is_(None),
        EventReview.apind_rule_change_analysis_status == "SUCCESS"))).scalars()
    for review in reviews:
        await sync_review_opinions(db, review)
    await enqueue_operating_signal(db, event.id)
    return existing.facts


def review_opinions(review):
    mapping = {
        ("capacity", "too_many"): ("max_capacity", "TIGHTEN"),
        ("capacity", "too_few"): ("max_capacity", "RELAX"),
        ("food", "too_restrictive"): ("food_policy_code", "RELAX"),
        ("food", "too_permissive"): ("food_policy_code", "TIGHTEN"),
        ("alcohol", "too_restrictive"): ("alcohol_policy_code", "RELAX"),
        ("alcohol", "too_permissive"): ("alcohol_policy_code", "TIGHTEN"),
        ("operation_start", "too_early"): ("operation_start", "TIGHTEN"),
        ("operation_start", "too_late"): ("operation_start", "RELAX"),
        ("operation_end", "too_early"): ("operation_end", "RELAX"),
        ("operation_end", "too_late"): ("operation_end", "TIGHTEN"),
    }
    if review.apind_rule_change_analysis_status != "SUCCESS":
        return []
    result = []
    for context in review.apind_rule_change_contexts or []:
        field_direction = mapping.get((context.get("context_tag"), context.get("direction")))
        try:
            confident = float(context.get("confidence") or 0) >= 0.8
        except (ValueError, TypeError):
            confident = False
        if field_direction and confident:
            result.append({"field": field_direction[0], "direction": field_direction[1],
                "source": {"type": "REVIEW", "id": review.id}})
    return result


async def sync_review_opinions(db, review):
    # Semantic review edits change pending evidence, never the provider's actual conditions/outcome.
    space_id = (await db.execute(select(OperatingCase.space_id).where(OperatingCase.event_id == review.event_id,
        OperatingCase.expires_at > now()))).scalar_one_or_none()
    if space_id is None:
        return
    await load_space(db, space_id, lock=True)
    case = (await db.execute(select(OperatingCase).where(OperatingCase.event_id == review.event_id,
        OperatingCase.expires_at > now()).with_for_update())).scalar_one_or_none()
    if case is None:
        return
    facts = deepcopy(case.facts)
    previous = facts.get("opinions", [])
    opinions = [p for p in previous if p["source"] != {"type": "REVIEW", "id": review.id}]
    opinions.extend(review_opinions(review))
    unique = {(p["field"], p["direction"], p["source"]["type"], p["source"]["id"]): p for p in opinions}
    opinions = list(unique.values())
    if digest(previous) == digest(opinions):
        return
    facts.update(opinions=opinions, revision=case.revision + 1, opinion_refreshed_at=iso(now()))
    case.facts, case.revision = facts, case.revision + 1
    db.add(OperatingCaseRevision(event_id=case.event_id, revision=case.revision, facts=facts, expires_at=case.expires_at))
    await db.flush()
    await enqueue_operating_signal(db, case.event_id)


async def enqueue_operating_signal(db, event_id):
    case = (await db.execute(select(OperatingCase).where(OperatingCase.event_id == event_id, OperatingCase.expires_at > now()))).scalar_one_or_none()
    if case is None or case.facts["outcome"] == "INSUFFICIENT" or not case.facts.get("approved") or not case.facts.get("rule_verified"):
        return {"submitted": False, "reason": "operating_confirmation_required"}
    if not approved_values_known(case.facts["approved"]) or not case.facts.get("actual") or case.facts.get("needs_reconfirmation"):
        return {"submitted": False, "reason": "operating_conditions_unverifiable"}
    if case.facts["approved"].get("approval_type") not in {"AUTO_PASS", "LIGHT_DELIBERATION", "GENERAL_DELIBERATION"}:
        return {"submitted": False, "reason": "approval_flow_unverifiable"}
    key = f"signal:{event_id}:{case.revision}"
    if (await db.execute(select(OperatingOutbox.id).where(OperatingOutbox.action_key == key))).scalar_one_or_none() is None:
        db.add(OperatingOutbox(action_key=key, payload={"kind": "SIGNAL", "event_id": event_id, "revision": case.revision, "space_id": case.space_id}))
    await db.flush()
    return {"submitted": False, "queued": True, "reason": "confirmed_operating_signal_queued"}


async def valid_review_opinions(db, event_id, opinions):
    """Only a live review of this event can support a rule-change opinion."""
    review_ids = {o["source"]["id"] for o in opinions if o["source"]["type"] == "REVIEW"}
    if not review_ids:
        return []
    valid = set((await db.execute(select(EventReview.id).where(
        EventReview.id.in_(review_ids), EventReview.event_id == event_id, EventReview.deleted_at.is_(None),
    ))).scalars())
    return [o for o in opinions if o["source"]["type"] == "REVIEW" and o["source"]["id"] in valid]


async def case_rows(db, space_id, days=180):
    rows = list((await db.execute(select(OperatingCase).where(
        OperatingCase.space_id == space_id, OperatingCase.ended_at >= now() - timedelta(days=days),
        OperatingCase.expires_at > now(), OperatingCase.deleted_at.is_(None),
    ).order_by(OperatingCase.ended_at.desc(), OperatingCase.event_id.asc()))).scalars())
    result = []
    for row in rows:
        facts = deepcopy(row.facts)
        confirmed = []
        for ref in facts.get("confirmed_problem_refs", []):
            issue = await db.get(EventLiveIssue, ref["issue_id"])
            if issue is None or not (issue.metadata_json or {}).get("operating_fact_status", {}).get("cancelled"):
                confirmed.append(ref)
        if confirmed:
            facts["outcome"] = "PROBLEM"
            facts["effective_problem_refs"] = confirmed
        elif facts.get("confirmed_problem_refs") and facts["outcome"] == "PROBLEM":
            facts["needs_reconfirmation"] = True
        facts["opinions"] = await valid_review_opinions(db, row.event_id, facts.get("opinions", []))
        result.append(SimpleNamespace(event_id=row.event_id, revision=row.revision, ended_at=row.ended_at, facts=facts))
    return result


def comparable(facts, target, context, *, score=True):
    actual, approved = facts.get("actual") or {}, facts.get("approved") or {}
    required = ("participants", "start_at", "end_at", "food", "alcohol", "amplified_audio")
    if not facts.get("rule_verified") or not facts.get("rule_revision") or not approved_values_known(approved):
        return "APPROVAL_OR_RULE_UNVERIFIABLE"
    if facts.get("needs_reconfirmation"):
        return "EVIDENCE_RECONFIRMATION_REQUIRED"
    if facts.get("structural_context") != context:
        return "SPACE_STRUCTURE_CHANGED"
    if not facts.get("categories") or category_key(facts["categories"]) != category_key(target.get("categories")):
        return "ACTIVITY_TYPES_DIFFER"
    if not actual:
        return "ACTUAL_CONDITIONS_MISSING"
    if actual.get("participants", 0) <= 0:
        return "EVENT_NOT_OPERATED"
    if any(actual.get(k) is None or target.get(k) is None for k in required):
        return "CONDITIONS_MISSING"
    if time_bin(actual["start_at"], actual["end_at"]) != time_bin(target["start_at"], target["end_at"]):
        return "TIME_BIN_DIFFERS"
    if any(actual.get(k) != target.get(k) for k in ("food", "alcohol", "amplified_audio")):
        return "OPERATING_CONDITIONS_DIFFER"
    if score:
        if not Decimal(str(actual["participants"])) * Decimal("0.8") <= Decimal(str(target["participants"])) <= Decimal(str(actual["participants"])) * Decimal("1.2"):
            return "PARTICIPANTS_OUTSIDE_20_PERCENT"
        def duration(v):
            return (utc(v["end_at"]) - utc(v["start_at"])).total_seconds()
        if abs(duration(actual) - duration(target)) > 3600:
            return "DURATION_DIFFERS_OVER_60_MIN"
    return None


def reference_result(base, selected, excluded, s4_incident_ids=None):
    normal, duplicate, separate, unknown = 0, 0, 0, 0
    for facts in selected:
        if facts["outcome"] == "INSUFFICIENT":
            continue
        if facts["outcome"] == "NORMAL":
            normal += 1
            continue
        ids = {str(p.get("incident_id") or p["issue_id"]) for p in facts.get("effective_problem_refs", facts.get("problems", []))}
        if s4_incident_ids is None or not ids:
            unknown += 1
        elif ids.issubset(set(map(str, s4_incident_ids))):
            duplicate += 1
        else:
            separate += 1
    insufficient = sum(f["outcome"] == "INSUFFICIENT" for f in selected)
    adjustment = 5 if separate >= 2 else 2 if separate else 0 if duplicate else -5 if normal >= 3 else -2 if normal else 0
    if unknown:
        adjustment = 0
    status = "BASE_SCORE_UNAVAILABLE" if base is None else "HOLD" if unknown else "NO_CASES" if not selected else "INSUFFICIENT" if insufficient == len(selected) else "APPLIED"
    reference = None if base is None else round(min(100, max(0, base - adjustment)), 1)
    return {
        "policy_version": POLICY, "status": status, "base_safety_score": base,
        "reference_safety_score": reference, "risk_adjustment": adjustment,
        "displayed_delta": round(reference - base, 1) if base is not None else 0,
        "counts": {"selected": len(selected), "normal": normal, "problem": duplicate + separate + unknown,
                   "s4_duplicate": duplicate, "separate_problem": separate, "s4_unknown": unknown, "insufficient": insufficient},
        "evaluated_at": iso(now()), "expires_at": iso(now() + timedelta(days=180)),
        "cases": excluded + [{"event_id": f["event_id"], "revision": f["revision"], "rule_revision": f.get("rule_revision"),
                              "reason": "INSUFFICIENT" if f["outcome"] == "INSUFFICIENT" else "INCLUDED"} for f in selected],
        "affects_approval_or_payment": False,
    }


async def evaluate_reference(db, event, space):
    await db.execute(select(Event.id).where(Event.id == event.id).with_for_update())
    candidates = await case_rows(db, space.id)
    selected, excluded = [], []
    target = event_conditions(event)
    context = structural_context(space)
    for row in candidates:
        if row.event_id == event.id:
            continue
        facts_for_selection = row.facts
        if row.facts["outcome"] == "INSUFFICIENT" and not row.facts.get("actual"):
            # Reserve its place in the latest-five window using known approval
            # bounds only. Never treat these bounds as confirmed actual values;
            # the insufficient case contributes no adjustment and is not refilled.
            facts_for_selection = {**row.facts, "actual": row.facts.get("approved")}
        reason = comparable(facts_for_selection, target, context)
        if reason is None and len(selected) < 5:
            selected.append(row.facts)
        else:
            excluded.append({"event_id": row.event_id, "revision": row.revision, "reason": reason or "OUTSIDE_LATEST_FIVE"})
    risk = event.risk_assess_result or {}
    base = risk.get("safety_score")
    try:
        base = float(base) if base is not None else 100 - float(risk["risk_score"])
        if not math.isfinite(base) or not 0 <= base <= 100:
            base = None
    except (ValueError, TypeError, KeyError):
        base = None
    fingerprint = digest({"policy": POLICY, "target": target, "context": context, "cases": [r.facts for r in candidates], "risk": risk})
    evaluation = (await db.execute(select(OperatingEvaluation).where(
        OperatingEvaluation.event_id == event.id, OperatingEvaluation.fingerprint == fingerprint,
        OperatingEvaluation.expires_at > now(),
    ))).scalar_one_or_none()
    if evaluation is None:
        result = reference_result(base, selected, excluded, risk.get("s4_incident_ids"))
        evaluation = OperatingEvaluation(event_id=event.id, fingerprint=fingerprint, result=result, expires_at=now() + timedelta(days=180))
        db.add(evaluation)
        await db.flush()
    # Read collection progress separately from the immutable score cache. An
    # unrecorded result is neither a successful operation nor INSUFFICIENT.
    current_time = now()
    completed, recorded = (await db.execute(select(func.count(Event.id), func.count(OperatingCase.id))
        .select_from(Event).outerjoin(OperatingCase, and_(
            OperatingCase.event_id == Event.id, OperatingCase.deleted_at.is_(None), OperatingCase.expires_at > current_time,
        )).where(Event.space_id == space.id, Event.id != event.id, Event.deleted_at.is_(None),
            Event.lifecycle_status == "EVENT_COMPLETED", Event.activity_end_at >= current_time - timedelta(days=180),
            Event.activity_end_at <= current_time))).one()
    pending = completed - recorded
    collection = {"completed_event_count": completed, "recorded_result_count": recorded, "pending_result_count": pending,
        "message": f"같은 공간의 종료된 모임 {pending}건은 제공자의 실제 운영 결과 확인·저장이 필요합니다." if pending else None}
    return {**evaluation.result, "evaluation_id": evaluation.id, "collection": collection}


def clock(value):
    hour, minute = map(int, value.split(":"))
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("invalid clock")
    return hour * 60 + minute


def hhmm(value):
    value %= 1440
    return f"{value // 60:02d}:{value % 60:02d}"


def current_values(rule, space=None):
    rules = rule.admin_rules or {}
    hours = rules.get("operation_hours") or (getattr(space, "opening_hours", None) if space else None)
    # A weekday map is edited one common boundary at a time; closed days remain closed.
    ranges = [str(v) for v in hours.values() if v and str(v) not in {"휴무", "closed"}] if isinstance(hours, dict) else [str(hours or "")]
    parsed = []
    for value in ranges:
        try:
            start, end = value.replace(" ", "").replace("~", "-").split("-")
            clock(start), clock(end)
            parsed.append((start, end))
        except (ValueError, TypeError):
            pass
    common_start = parsed[0][0] if parsed and all(p[0] == parsed[0][0] for p in parsed) else None
    common_end = parsed[0][1] if parsed and all(p[1] == parsed[0][1] for p in parsed) else None
    return {
        "max_capacity": rules.get("max_capacity") or getattr(space, "max_capacity", None), "operation_start": common_start, "operation_end": common_end,
        "food_policy_code": policy_code(rules, "food"), "alcohol_policy_code": policy_code(rules, "alcohol"),
    }


def default_value(field, current, direction):
    relax = direction == "RELAX"
    if field == "max_capacity" and isinstance(current, int):
        step = max(1, int((Decimal(current) * Decimal("0.05")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)))
        return current + step if relax else max(1, current - step)
    if field in {"operation_start", "operation_end"} and current:
        delta = -30 if (field == "operation_start") == relax else 30
        minutes = clock(current) + delta
        return hhmm(minutes) if 0 <= minutes < 1440 else None
    codes = FOOD_CODES if field == "food_policy_code" else ALCOHOL_CODES
    if field in {"food_policy_code", "alcohol_policy_code"} and current in codes:
        step = codes.index(current) + (1 if relax else -1)
        return codes[step] if 0 <= step < len(codes) else None
    return None


def authorized_actual(facts):
    actual, approved = facts.get("actual") or {}, facts.get("approved") or {}
    try:
        return (
            actual["participants"] <= approved["participants"]
            and utc(actual["start_at"]) >= utc(approved["start_at"])
            and utc(actual["end_at"]) <= utc(approved["end_at"])
            and FOOD_VALUES.index(actual["food"]) <= FOOD_VALUES.index(approved["food"])
            and ALCOHOL_VALUES.index(actual["alcohol"]) <= ALCOHOL_VALUES.index(approved["alcohol"])
        )
    except (KeyError, ValueError, TypeError):
        return False


def direct_evidence(facts, field, value):
    if facts["outcome"] != "NORMAL" or not authorized_actual(facts):
        return False
    actual, approved = facts["actual"], facts["approved"]
    if field == "max_capacity":
        return actual["participants"] >= value and approved["participants"] >= value
    if field == "food_policy_code":
        return value == "MEALS_ALLOWED" and facts.get("food_semantics") == POLICY and actual["food"] == "간단한 다과" and approved["food"] == "간단한 다과"
    if field == "alcohol_policy_code":
        return ALCOHOL_VALUES.index(actual["alcohol"]) == ALCOHOL_CODES.index(value) and ALCOHOL_VALUES.index(approved["alcohol"]) >= ALCOHOL_CODES.index(value)
    key = "start_at" if field == "operation_start" else "end_at"
    actual_clock = utc(actual[key]).replace(tzinfo=timezone.utc).astimezone(KST).strftime("%H:%M")
    approved_clock = utc(approved[key]).replace(tzinfo=timezone.utc).astimezone(KST).strftime("%H:%M")
    return (clock(actual_clock) <= clock(value) and clock(approved_clock) <= clock(value)) if field == "operation_start" else (clock(actual_clock) >= clock(value) and clock(approved_clock) >= clock(value))


async def unresolved_serious_issues(db, space_id):
    issues = (await db.execute(select(EventLiveIssue).join(Event, Event.id == EventLiveIssue.event_id).where(
        Event.space_id == space_id,
    ))).scalars()
    # A hidden/deleted source or a generic RESOLVED flag cannot silently clear a safety block.
    return [issue.id for issue in issues if (issue.metadata_json or {}).get("operating_serious_issue", {}).get("confirmed")
            and not (issue.metadata_json or {}).get("operating_serious_issue", {}).get("remediation_completed")]


def value_errors(field, current, value, direction, limits, *, minimum=1):
    errors = []
    if field == "max_capacity":
        if type(value) is not int or value < minimum:
            return ["INVALID_CAPACITY"]
        is_relax = value > current if isinstance(current, int) else None
    elif field in {"food_policy_code", "alcohol_policy_code"}:
        codes = FOOD_CODES if field == "food_policy_code" else ALCOHOL_CODES
        if current not in codes or value not in codes or abs(codes.index(value) - codes.index(current)) != 1:
            return ["ONLY_ADJACENT_POLICY_STEP_ALLOWED"]
        is_relax = codes.index(value) > codes.index(current)
        if field == "alcohol_policy_code" and is_relax:
            if limits.get("alcohol_max") not in codes or codes.index(value) > codes.index(limits["alcohol_max"]):
                errors.append("ALCOHOL_LIMIT_UNCONFIRMED_OR_EXCEEDED")
    elif field in {"operation_start", "operation_end"}:
        try:
            old, new = clock(current), clock(value)
        except (ValueError, AttributeError, TypeError):
            return ["OPERATING_TIME_UNCONFIRMED"]
        is_relax = new < old if field == "operation_start" else new > old
        if is_relax:
            bound = limits.get("earliest_start" if field == "operation_start" else "latest_end")
            if not bound or (new < clock(bound) if field == "operation_start" else new > clock(bound)):
                errors.append("OPERATING_TIME_LIMIT_UNCONFIRMED_OR_EXCEEDED")
    else:
        return ["FIELD_OUTSIDE_POLICY_SCOPE"]
    if current == value:
        errors.append("NO_VALUE_CHANGE")
    if is_relax is None or is_relax != (direction == "RELAX"):
        errors.append("DIRECTION_CHANGED")
    return errors


def opinion_group(facts):
    actual = facts.get("actual") or {}
    return {
        "categories": category_key(facts.get("categories")),
        "time_bin": time_bin(actual["start_at"], actual["end_at"]),
        "food": actual["food"], "alcohol": actual["alcohol"], "amplified_audio": actual["amplified_audio"],
    }


async def build_items(db, space, rule, rows, group, *, consumed=None):
    current = current_values(rule, space)
    limits = (space.space_infos or {}).get("operating_limits") or {}
    serious = await unresolved_serious_issues(db, space.id)
    relevant = [r for r in rows if r.facts.get("actual") and opinion_group(r.facts) == group]
    consumed = consumed or []
    items = []
    for field in FIELDS:
        for direction in ("RELAX", "TIGHTEN"):
            opinions, sources, event_ids = [], set(), set()
            cutoff = max((utc(d.created_at) for d in consumed if any(v["field"] == field for v in d.consumed_opinions)), default=datetime.min)
            for row in relevant:
                facts = row.facts
                if facts["outcome"] == "INSUFFICIENT" or comparable(facts, {**facts["actual"], "categories": facts["categories"]}, structural_context(space), score=False):
                    continue
                if row.ended_at <= cutoff:
                    continue
                for opinion in facts.get("opinions", []):
                    if opinion["source"]["type"] == "REVIEW" and opinion["field"] == field and opinion["direction"] == direction:
                        event_ids.add(row.event_id)
                        sources.add("REVIEW")
                        opinions.append({"event_id": row.event_id, "field": field, "direction": direction,
                                         "source": opinion["source"], "revision": row.revision})
            if not opinions:
                continue
            value = default_value(field, current[field], direction)
            eligible, exclusions = [], []
            for row in relevant:
                facts = row.facts
                reason = comparable(facts, {**facts["actual"], "categories": facts["categories"]}, structural_context(space), score=False)
                if facts["outcome"] == "INSUFFICIENT":
                    reason = "INSUFFICIENT"
                elif direction == "RELAX" and not authorized_actual(facts):
                    reason = "UNAPPROVED_OPERATING_CONDITION"
                if reason:
                    exclusions.append({"event_id": row.event_id, "reason": reason})
                else:
                    eligible.append(facts)
            direct = [f["event_id"] for f in eligible if value is not None and direct_evidence(f, field, value)]
            errors = ["CURRENT_VALUE_UNVERIFIABLE"] if value is None else value_errors(field, current[field], value, direction, limits, minimum=space.min_capacity or 1)
            if len(event_ids) < (4 if field == "alcohol_policy_code" and direction == "RELAX" else 2):
                errors.append("MORE_DISTINCT_OPINION_EVENTS_REQUIRED")
            if direction == "RELAX":
                if len(eligible) < 5:
                    errors.append("FIVE_COMPARABLE_OPERATIONS_REQUIRED")
                if not direct:
                    errors.append("DIRECT_ITEM_EVIDENCE_REQUIRED")
                if serious:
                    errors.append("UNRESOLVED_SERIOUS_ISSUE")
            # A case can have several issue records; count its confirmed problem only once.
            problems = [f for f in eligible if f["outcome"] == "PROBLEM"]
            affected = []
            unknown_affected = False
            for facts in problems:
                count = facts.get("affected_person_count")
                if count is None:
                    unknown_affected = True
                else:
                    affected.append(count)
            items.append({
                "item_id": f"{field}:{direction}", "field_key": field, "label": LABELS[field],
                "direction": direction, "current_value": current[field], "proposed_value": value,
                "status": "READY" if not errors else "EVIDENCE_NEEDED", "applicable": not errors,
                "reason": "확인된 운영 사례와 항목별 근거에 따른 제안입니다.", "source": "OPERATING_HISTORY",
                "evidence": {"comparable_operation_count": len(eligible), "opinion_event_count": len(event_ids),
                    "problem_event_count": len(problems), "affected_person_count": None if unknown_affected else sum(affected),
                    "source_types": sorted(sources), "direct_event_ids": direct, "opinions": opinions,
                    "used_cases": [{"event_id": f["event_id"], "revision": f["revision"], "rule_revision": f.get("rule_revision")} for f in eligible],
                    "excluded_cases": exclusions, "blocking_issue_ids": serious if direction == "RELAX" else []},
                "validation_errors": errors,
            })
    return items


async def refresh_proposals(db, space, rule, *, rebase_id=None):
    from app.routes.spaces import _current_rule_revision, _ensure_initial_rule_revision, _rule_set_snapshot
    # Serialize generation, evidence refresh and decisions for one space.
    space, rule = await load_space(db, space.id, lock=True)
    revision = await _current_rule_revision(db, rule)
    if revision["revision_id"] is None:
        await _ensure_initial_rule_revision(db, rule_set=rule, snapshot=_rule_set_snapshot(rule), created_by_user_id=None)
        revision = await _current_rule_revision(db, rule)
    rows = await case_rows(db, space.id, 60)
    groups = {digest(opinion_group(r.facts)): opinion_group(r.facts) for r in rows if r.facts.get("actual") and r.facts.get("opinions")}
    existing = list((await db.execute(select(OperatingRuleProposal).where(OperatingRuleProposal.space_id == space.id,
        OperatingRuleProposal.apind_proposal_id.is_(None)).execution_options(populate_existing=True))).scalars())
    decisions = list((await db.execute(select(OperatingDecision).where(OperatingDecision.space_id == space.id))).scalars())
    # Keep open proposals visible when supporting facts expire; they become unapprovable.
    for proposal in existing:
        if proposal.status == "OPEN" and proposal.group_key not in groups:
            revised = deepcopy(proposal.items)
            for item in revised:
                if item["status"] not in {"APPLIED", "REJECTED"}:
                    item.update(status="EVIDENCE_NEEDED", applicable=False, validation_errors=["OPERATING_EVIDENCE_EXPIRED"], evidence={})
            proposal.items, proposal.evidence_version = revised, digest(revised)
    for key, group in groups.items():
        items = await build_items(db, space, rule, rows, group, consumed=decisions)
        proposal = next((p for p in existing if p.status == "OPEN" and p.group_key == key), None)
        if not items and proposal is None:
            continue
        if proposal is None:
            proposal = OperatingRuleProposal(proposal_id="operating-" + uuid4().hex, space_id=space.id, group_key=key,
                baseline_revision_id=revision["revision_id"], status="OPEN", items=[], evidence_version="")
            db.add(proposal)
            existing.append(proposal)
        retained = {item["item_id"]: item for item in proposal.items}
        merged = []
        for item in items:
            old = retained.pop(item["item_id"], None)
            if old and old["status"] in {"APPLIED", "REJECTED"} and item["status"] != "READY":
                merged.append(old)
            else:
                merged.append(item)
        for old in retained.values():
            if old["status"] not in {"APPLIED", "REJECTED"}:
                old.update(status="EVIDENCE_NEEDED", applicable=False, validation_errors=["NEW_OPINION_EVENTS_REQUIRED"], evidence={})
            merged.append(old)
        if proposal.baseline_revision_id != revision["revision_id"]:
            if rebase_id == proposal.proposal_id:
                proposal.baseline_revision_id = revision["revision_id"]
            else:
                for item in merged:
                    if item["status"] not in {"APPLIED", "REJECTED"}:
                        item.update(status="NEEDS_REVIEW", applicable=False)
        proposal.items, proposal.evidence_version = merged, digest({"baseline": proposal.baseline_revision_id, "items": merged,
            "limits": (space.space_infos or {}).get("operating_limits")})
        # Arrival is distinct from permission to apply; evidence-needed proposals are visible too.
        if proposal.notified_at is None and any(i["status"] in {"READY", "EVIDENCE_NEEDED", "NEEDS_REVIEW"} for i in merged):
            db.add(OperatingOutbox(action_key="proposal:" + proposal.proposal_id, payload={"kind": "PROPOSAL", "space_id": space.id, "proposal_id": proposal.proposal_id}))
            proposal.notified_at = now()
    await db.flush()
    return existing


async def get_apind_review(db, space_id, source_id, user_id, *, rebase=False):
    """Build an explicitly linked review of one cached APIND proposal, never guess its origin."""
    from app.routes.spaces import _comparison_item_from_adjustment, _current_rule_revision
    await active_account(db, user_id)
    space, rule = await load_space(db, space_id, lock=True)
    owner(space, user_id)
    source = (await db.execute(select(ApindRuleChangeProposal).where(
        ApindRuleChangeProposal.space_id == space_id, ApindRuleChangeProposal.deleted_at.is_(None),
        or_(ApindRuleChangeProposal.apind_proposal_id == source_id, ApindRuleChangeProposal.dml_proposal_id == source_id),
    ).with_for_update())).scalar_one_or_none()
    if source is None:
        fail("SPACE_RULE_CHANGE_PROPOSAL_NOT_FOUND", "원본 AI 제안을 찾을 수 없습니다.", 404)
    policies = await refresh_proposals(db, space, rule)
    revision = await _current_rule_revision(db, rule)
    review = (await db.execute(select(OperatingRuleProposal).where(
        OperatingRuleProposal.apind_proposal_id == source.apind_proposal_id))).scalar_one_or_none()
    if review is not None and review.space_id != space_id:
        fail("OPERATING_APIND_SOURCE_MISMATCH", "원본 제안의 공간 연결이 일치하지 않습니다.")
    if review is None:
        review = OperatingRuleProposal(proposal_id="operating-" + uuid4().hex, apind_proposal_id=source.apind_proposal_id,
            space_id=space_id, group_key=digest({"apind_proposal_id": source.apind_proposal_id}),
            baseline_revision_id=revision["revision_id"], status="OPEN", items=[], evidence_version="")
        db.add(review)
    current = current_values(rule, space)
    source_hash = digest(source.proposed_changes)
    retained = {i["item_id"]: i for i in review.items}
    source_changed = any(i.get("source_fingerprint") != source_hash and i["status"] in {"APPLIED", "REJECTED"} for i in review.items)
    changes = []
    for index, raw in enumerate(source.proposed_changes or []):
        item = _comparison_item_from_adjustment(raw, current_admin_rules=rule.admin_rules or {}, source="APIND_CURRENT")
        if item is None:
            changes.append((f"unsupported_{index}", None, index))
            continue
        field, value = item.field_key, item.proposed_value
        if field in {"food_policy", "alcohol_policy"}:
            codes = FOOD_CODES if field == "food_policy" else ALCOHOL_CODES
            value = value if value in codes else policy_code({field: value}, field.removesuffix("_policy"))
            field += "_code"
        if field == "operation_hours":
            try:
                a, b = str(value).replace("~", "-").replace(" ", "").split("-")
                clock(a), clock(b)
                boundaries = [("operation_start", a), ("operation_end", b)]
                selected_boundaries = [(key, v, index) for key, v in boundaries if current[key] != v
                    or any(old["field_key"] == key and old.get("apind_change_index") == index for old in retained.values())]
                changes.extend(selected_boundaries)
                if not selected_boundaries:
                    changes.append(("operation_start", a, index))
                continue
            except (ValueError, TypeError):
                pass
        changes.append((field, value, index))
    if not changes:
        changes = [("unsupported_empty", None, 0)]
    changes = [(field, value, index) if field in FIELDS else (f"unsupported_{index}", None, index)
        for field, value, index in changes]
    rows = await case_rows(db, space_id, 60)
    limits = (space.space_infos or {}).get("operating_limits") or {}
    threshold_errors = {"CURRENT_VALUE_UNVERIFIABLE", "MORE_DISTINCT_OPINION_EVENTS_REQUIRED",
        "FIVE_COMPARABLE_OPERATIONS_REQUIRED", "UNRESOLVED_SERIOUS_ISSUE", "OPERATING_EVIDENCE_EXPIRED", "NEW_OPINION_EVENTS_REQUIRED"}
    limit_errors = {"OPERATING_TIME_LIMIT_UNCONFIRMED_OR_EXCEEDED", "ALCOHOL_LIMIT_UNCONFIRMED_OR_EXCEEDED"}
    items = []
    for field, value, index in changes:
        errors = value_errors(field, current.get(field), value, "RELAX", limits, minimum=space.min_capacity or 1)
        old_source_item = next((i for i in retained.values() if i["field_key"] == field and i.get("apind_change_index") == index), None)
        direction = old_source_item["direction"] if old_source_item else "TIGHTEN" if "DIRECTION_CHANGED" in errors else "RELAX"
        errors = value_errors(field, current.get(field), value, direction, limits, minimum=space.min_capacity or 1)
        item_id = f"{field}:{direction}"
        if sum(key == field for key, _, _ in changes) > 1:
            item_id += f":{index}"
            errors.append("APIND_DUPLICATE_FIELD")
        choices = [i for p in policies for i in p.items if i["field_key"] == field and i["direction"] == direction
            and i["status"] not in {"APPLIED", "REJECTED"}]
        def validated(candidate):
            candidate = deepcopy(candidate)
            problems = [e for e in candidate["validation_errors"] if e in threshold_errors] + errors
            ids = {v["event_id"] for v in candidate["evidence"].get("used_cases", [])}
            # Time/alcohol limits block approval, not the existence of direct operating evidence.
            comparable_value = field in FIELDS and not (set(errors) - limit_errors)
            direct = [r.event_id for r in rows if r.event_id in ids and direct_evidence(r.facts, field, value)] if comparable_value else []
            candidate["evidence"]["direct_event_ids"] = direct
            if direction == "RELAX" and not direct:
                problems.append("DIRECT_ITEM_EVIDENCE_REQUIRED")
            candidate["validation_errors"] = sorted(set(problems))
            return candidate
        candidates = [validated(c) for c in choices]
        candidate = min(candidates, key=lambda c: (len(c["validation_errors"]), -c["evidence"].get("comparable_operation_count", 0), digest(c["evidence"]))) if candidates else {
            "evidence": {}, "validation_errors": sorted(set(errors + ["OPERATING_EVIDENCE_REQUIRED"]))}
        candidate.update(item_id=item_id, field_key=field, label=LABELS.get(field, "검토 필요 항목"), direction=direction,
            current_value=current.get(field), proposed_value=value, source="APIND_OPERATING_REVIEW",
            reason="AI 원본 제안에 대해 확인된 운영 근거를 검증합니다.", source_fingerprint=source_hash,
            apind_change_index=index)
        if source_changed:
            candidate["validation_errors"].append("APIND_SOURCE_CHANGED_AFTER_PARTIAL_DECISION")
        if source.decision_status == "withdrawn" or source.proposal_status in {"WITHDRAWN", "CANCELLED", "REVOKED"}:
            candidate["validation_errors"].append("APIND_SOURCE_WITHDRAWN")
        old = retained.get(item_id)
        if old and old["status"] in {"APPLIED", "REJECTED"}:
            candidate = old
        else:
            candidate.update(status="EVIDENCE_NEEDED" if candidate["validation_errors"] else "READY",
                applicable=not candidate["validation_errors"])
            if review.baseline_revision_id != revision["revision_id"] and not rebase:
                candidate.update(status="NEEDS_REVIEW", applicable=False)
        items.append(candidate)
    # Decided source items remain in the immutable decision trail even if upstream changes its body.
    items.extend(i for key, i in retained.items() if key not in {v["item_id"] for v in items} and i["status"] in {"APPLIED", "REJECTED"})
    if rebase:
        review.baseline_revision_id = revision["revision_id"]
    review.items = items
    review.status = "CLOSED" if all(i["status"] in {"APPLIED", "REJECTED"} for i in items) else "OPEN"
    review.evidence_version = digest({"items": items, "source": source_hash, "baseline": review.baseline_revision_id, "limits": limits})
    await db.flush()
    return space, rule, review, proposal_detail(review, rule, revision)


def proposal_detail(proposal, rule, revision):
    from app.routes.spaces import _proposed_rule_revision
    from app.schemas.spaces import SpaceRuleChangeProposalDetailResponse
    open_items = [i for i in proposal.items if i["status"] not in {"APPLIED", "REJECTED"}]
    statuses = {i["status"] for i in proposal.items}
    status = "pending" if open_items else "applied" if "APPLIED" in statuses else "kept"
    summary = {"proposal_id": proposal.proposal_id, "apind_proposal_id": proposal.apind_proposal_id,
        "source": "APIND_OPERATING_REVIEW" if proposal.apind_proposal_id else "OPERATING_HISTORY", "status": status,
        "title": "운영 사례 기반 공간 규칙 변경", "summary": " / ".join(dict.fromkeys(i["label"] for i in proposal.items)),
        "impact_counts": {"trust_signal_count": sum(i.get("evidence", {}).get("opinion_event_count", 0) for i in proposal.items)},
        "current_rule_revision": revision, "proposed_rule_revision": _proposed_rule_revision(revision, "SYSTEM_REVIEW"),
        "current_rule_version": "현재 " + revision["version"],
        "proposed_rule_version": "제안 " + _proposed_rule_revision(revision, "SYSTEM_REVIEW")["version"],
        "changed_fields": list(dict.fromkeys(i["label"] for i in proposal.items)), "created_at": proposal.created_at,
        "evidence_version": proposal.evidence_version, "baseline_revision_id": proposal.baseline_revision_id,
        "policy_version": POLICY}
    return SpaceRuleChangeProposalDetailResponse.model_validate({"proposal": summary,
        "current_version": {"admin_rules": rule.admin_rules, "revision": revision},
        "proposed_version": {"selected_items_required": True}, "comparison": proposal.items,
        "can_apply": any(i["status"] == "READY" for i in open_items),
        "evidence_version": proposal.evidence_version, "baseline_revision_id": proposal.baseline_revision_id})


async def get_proposal_detail(db, space_id, proposal_id, user_id, *, refresh=True, rebase=False):
    from app.routes.spaces import _current_rule_revision
    await active_account(db, user_id)
    space, rule = await load_space(db, space_id, lock=True)
    owner(space, user_id)
    proposal = (await db.execute(select(OperatingRuleProposal).where(OperatingRuleProposal.space_id == space_id, OperatingRuleProposal.proposal_id == proposal_id))).scalar_one_or_none()
    if proposal is None:
        fail("SPACE_RULE_CHANGE_PROPOSAL_NOT_FOUND", "룰 변경 제안을 찾을 수 없습니다.", 404)
    if proposal.apind_proposal_id:
        if proposal.space_id != space_id:
            fail("OPERATING_APIND_SOURCE_MISMATCH", "원본 제안의 공간 연결이 일치하지 않습니다.")
        return await get_apind_review(db, space_id, proposal.apind_proposal_id, user_id, rebase=rebase)
    if refresh:
        await refresh_proposals(db, space, rule, rebase_id=proposal_id if rebase else None)
    return space, rule, proposal, proposal_detail(proposal, rule, await _current_rule_revision(db, rule))


async def decide_proposal(db, space_id, proposal_id, user_id, request):
    from app.routes.spaces import (
        _apply_operation_hours_to_space, _current_rule_revision,
        _record_versioned_rule_change, _rule_revision_payload, _rule_set_snapshot,
    )
    await active_account(db, user_id)
    space, rule = await load_space(db, space_id, lock=True)
    owner(space, user_id)
    if request.request_id is None or not request.selected_items or request.baseline_revision_id is None or not request.evidence_version:
        fail("OPERATING_DECISION_FIELDS_REQUIRED", "요청 ID·선택 항목·최신 근거·기준 버전을 보내주세요.", 422)
    body = request.model_dump(mode="json")
    request_hash = digest({"proposal_id": proposal_id, "request": body})
    prior = (await db.execute(select(OperatingDecision).where(OperatingDecision.space_id == space_id,
        OperatingDecision.user_id == user_id, OperatingDecision.request_id == str(request.request_id)))).scalar_one_or_none()
    if prior:
        if prior.request_hash != request_hash:
            fail("IDEMPOTENCY_KEY_REUSED", "같은 요청 ID에 다른 내용을 사용할 수 없습니다.")
        return prior.result
    _, _, proposal, detail = await get_proposal_detail(db, space_id, proposal_id, user_id)
    source = None
    if proposal.apind_proposal_id:
        source = (await db.execute(select(ApindRuleChangeProposal).where(
            ApindRuleChangeProposal.apind_proposal_id == proposal.apind_proposal_id,
            ApindRuleChangeProposal.space_id == space_id, ApindRuleChangeProposal.deleted_at.is_(None),
        ))).scalar_one_or_none()
        if source is None or source.decision_status == "withdrawn" or source.proposal_status in {"WITHDRAWN", "CANCELLED", "REVOKED"}:
            fail("OPERATING_APIND_SOURCE_WITHDRAWN", "AI 원본 제안이 철회되어 결정할 수 없습니다.")
        if any("APIND_SOURCE_CHANGED_AFTER_PARTIAL_DECISION" in i.get("validation_errors", []) for i in proposal.items):
            fail("OPERATING_APIND_SOURCE_CHANGED", "부분 결정 이후 원본 제안이 변경됐습니다. 새로운 AI 제안으로 검토해주세요.")
    if request.baseline_revision_id != proposal.baseline_revision_id or request.baseline_revision_id != (await _current_rule_revision(db, rule))["revision_id"]:
        fail("OPERATING_BASELINE_CHANGED", "공간 규칙이 변경됐습니다. 최신 근거로 재검토해주세요.")
    if request.evidence_version != proposal.evidence_version:
        fail("OPERATING_EVIDENCE_CHANGED", "근거가 변경됐습니다. 상세를 다시 확인해주세요.", evidence_version=proposal.evidence_version)
    selected_ids = [i.item_id for i in request.selected_items]
    if len(set(selected_ids)) != len(selected_ids):
        fail("OPERATING_DUPLICATE_SELECTION", "같은 항목을 중복 선택할 수 없습니다.", 422)
    items = {item["item_id"]: deepcopy(item) for item in proposal.items}
    failures, selected, used_fields, consumed = [], [], set(), []
    values = current_values(rule, space)
    limits = (space.space_infos or {}).get("operating_limits") or {}
    rows = await case_rows(db, space_id, 60)
    for selection in request.selected_items:
        item = items.get(selection.item_id)
        errors = []
        if item is None:
            failures.append({"item_id": selection.item_id, "reasons": ["UNKNOWN_ITEM"]})
            continue
        field = item["field_key"]
        if field in used_fields:
            errors.append("OPPOSING_DIRECTIONS_SELECTED")
        used_fields.add(field)
        if item["status"] in {"APPLIED", "REJECTED"}:
            errors.append("ITEM_ALREADY_DECIDED")
        value = item["proposed_value"] if selection.value is None else selection.value
        if request.decision == "APPLY":
            errors.extend(item["validation_errors"])
            if item["status"] != "READY":
                errors.append("ITEM_NOT_READY")
            if field not in values:
                failures.append({"item_id": selection.item_id, "reasons": sorted(set(errors + ["UNSUPPORTED_FIELD"]))})
                continue
            errors.extend(value_errors(field, values[field], value, item["direction"], limits, minimum=space.min_capacity or 1))
            if selection.value is not None and selection.value != item["proposed_value"] and not (request.comment or "").strip():
                errors.append("EDIT_REASON_REQUIRED")
            if item["direction"] == "RELAX":
                ids = {v["event_id"] for v in item["evidence"]["used_cases"]}
                if not any(direct_evidence(r.facts, field, value) for r in rows if r.event_id in ids):
                    errors.append("DIRECT_ITEM_EVIDENCE_REQUIRED_FOR_EDITED_VALUE")
            values[field] = value
        elif not (request.comment or "").strip():
            errors.append("DECISION_REASON_REQUIRED")
        if errors:
            failures.append({"item_id": selection.item_id, "reasons": sorted(set(errors))})
        selected.append((item, value))
    if request.decision == "APPLY" and values.get("operation_start") and values.get("operation_end"):
        if clock(values["operation_start"]) >= clock(values["operation_end"]):
            failures.append({"item_id": "operation_hours", "reasons": ["INVALID_COMBINED_OPERATING_WINDOW"]})
    if failures:
        fail("OPERATING_SELECTION_INVALID", "선택 항목 검증에 실패해 전체 미적용했습니다.", item_errors=failures)
    history = None
    applied = {}
    revised = deepcopy(proposal.items)
    if request.decision == "APPLY":
        before = _rule_set_snapshot(rule)
        updated = deepcopy(rule.admin_rules or {})
        for item, value in selected:
            field = item["field_key"]
            applied[field] = value
            if field in {"operation_start", "operation_end"}:
                continue
            updated[field] = value
            if field == "food_policy_code":
                updated["food_policy"] = FOOD_LABEL if value == "MEALS_ALLOWED" else "반입 금지"
            if field == "alcohol_policy_code":
                updated["alcohol_policy"] = ("음주 금지", "제한적 음주", "음주 허용")[ALCOHOL_CODES.index(value)]
        if {"operation_start", "operation_end"} & used_fields:
            hours = updated.get("operation_hours")
            def adjusted_window(value):
                try:
                    a, b = str(value).replace("~", "-").replace(" ", "").split("-")
                    return f"{values['operation_start'] if 'operation_start' in used_fields else a}-{values['operation_end'] if 'operation_end' in used_fields else b}"
                except ValueError:
                    return value
            updated["operation_hours"] = {k: adjusted_window(v) for k, v in hours.items()} if isinstance(hours, dict) else adjusted_window(hours)
        rule.admin_rules = updated
        if "max_capacity" in applied:
            space.max_capacity = applied["max_capacity"]
        if {"operation_start", "operation_end"} & used_fields:
            _apply_operation_hours_to_space(space, updated)
        after = _rule_set_snapshot(rule)
        # Public trust history has only the applied fields/public reason, never private evidence.
        after["space_rule_change"] = {"proposal_id": proposal_id, "decision": "APPLY", "source": "OPERATING_HISTORY",
            "changed_fields": list(applied), "actual_applied_values": applied, "public_reason": request.comment,
            "decided_at": iso(now()), "decided_by": user_id, "request_id": str(request.request_id)}
        history = await _record_versioned_rule_change(db, rule_set=rule, change_type="SYSTEM_REVIEW",
            before_snapshot=before, after_snapshot=after, created_by_user_id=user_id)
    for item in revised:
        if item["item_id"] in selected_ids:
            if request.decision in {"APPLY", "KEEP"}:
                item["status"] = "APPLIED" if request.decision == "APPLY" else "REJECTED"
                consumed.extend({"field": v[0]["field_key"], "event_id": o["event_id"]} for v in selected if v[0]["item_id"] == item["item_id"] for o in v[0].get("evidence", {}).get("opinions", []))
            else:
                item["status"] = "NEEDS_REVIEW"
            item["applicable"] = False
            item["actual_applied_value"] = applied.get(item["field_key"])
        elif history and item["status"] not in {"APPLIED", "REJECTED"}:
            item.update(status="NEEDS_REVIEW", applicable=False)
    proposal.items = revised
    proposal.status = "CLOSED" if all(i["status"] in {"APPLIED", "REJECTED"} for i in revised) else "OPEN"
    proposal.evidence_version = digest(revised)
    summary = detail.proposal.model_dump(mode="json")
    summary["status"] = "pending" if proposal.status == "OPEN" else "applied" if any(i["status"] == "APPLIED" for i in revised) else "kept"
    summary["decided_at"] = iso(now())
    result = {"proposal": summary, "applied_history_id": history.id if history else None,
        "applied_rule_set_id": rule.id if history else None,
        "applied_rule_revision": _rule_revision_payload(history) if history else None,
        "selected_items": selected_ids, "actual_applied_values": applied, "apind_proposal_id": proposal.apind_proposal_id,
        "callback_status": "PENDING" if source else "SKIPPED_NO_APIND_PROPOSAL",
        "message": "선택 항목을 적용했습니다." if history else "선택 항목의 결정을 저장했습니다."}
    if source:
        source.decision_status = ("applied" if any(i["status"] == "APPLIED" for i in revised) else "kept") if proposal.status == "CLOSED" else "pending"
        source.callback_status = "PENDING"
        source.decided_at, source.decided_by_user_id, source.decision_comment = now(), user_id, request.comment
    db.add(OperatingDecision(space_id=space_id, user_id=user_id, request_id=str(request.request_id), request_hash=request_hash,
        proposal_id=proposal_id, result=result, consumed_opinions=list({(c["field"], c["event_id"]): c for c in consumed}.values())))
    db.add(OperatingOutbox(action_key=f"decision:{space_id}:{user_id}:{request.request_id}", payload={"kind": "DECISION", "space_id": space_id,
        "proposal_id": proposal_id, "apind_proposal_id": proposal.apind_proposal_id, "proposal_complete": proposal.status == "CLOSED",
        "source_items": [{"item_id": i["item_id"], "change_index": i["apind_change_index"], "field_key": i["field_key"]} for i, _ in selected] if source else [],
        "decision": request.decision, "selected_items": selected_ids,
        "actual_applied_values": applied, "history_id": history.id if history else None, "request_id": str(request.request_id)}))
    await db.flush()
    return result


async def confirm_limits(db, space, user_id, request):
    owner(space, user_id)
    verified = await db.get(SpaceVerificationRequest, request.verification_id)
    if verified is None or verified.space_id != space.id or verified.status != "APPROVED" or verified.deleted_at is not None:
        fail("OPERATING_LIMIT_EVIDENCE_REQUIRED", "해당 공간의 승인된 검증을 근거로 허용 한계를 확인해주세요.", 422)
    infos = deepcopy(space.space_infos or {})
    previous = infos.get("operating_limits")
    limits = request.model_dump(mode="json")
    limits.update(confirmed_by=user_id, confirmed_at=iso(now()))
    infos["operating_limits"] = limits
    history = infos.get("operating_limit_history") or []
    infos["operating_limit_history"] = [*history, {"before": previous, "after": limits}]
    space.space_infos = infos
    await db.flush()
    return limits


async def confirm_serious_issue(db, space, event, issue, user_id, request):
    space, _ = await load_space(db, space.id, lock=True)
    owner(space, user_id)
    await db.execute(select(EventLiveIssue.id).where(EventLiveIssue.id == issue.id).with_for_update())
    await db.refresh(issue)
    metadata = deepcopy(issue.metadata_json or {})
    previous = metadata.get("operating_serious_issue") or {}
    version = previous.get("version", 0)
    if request.expected_version != version:
        fail("OPERATING_SERIOUS_ISSUE_CHANGED", "중대 이슈 확인 내용이 변경됐습니다.", version=version)
    refs = await validate_refs(db, event.id, request.evidence)
    if request.remediation_completed and not previous.get("confirmed"):
        fail("OPERATING_SERIOUS_ISSUE_CONFIRM_FIRST", "사실·중대 여부를 확인한 다음 필요한 조치 완료를 별도로 확인해주세요.")
    if not request.fact_confirmed and request.remediation_completed:
        fail("OPERATING_SERIOUS_ISSUE_INVALID", "사실 확인 취소와 조치 완료는 구분해 제출해주세요.", 422)
    record = {"version": version + 1, "confirmed": request.fact_confirmed, "category": request.category,
        "remediation_completed": request.remediation_completed, "reason": request.reason,
        "evidence": refs, "confirmed_by": user_id, "confirmed_at": iso(now())}
    metadata["operating_serious_issue"] = record
    metadata["operating_serious_issue_history"] = [*(metadata.get("operating_serious_issue_history") or []), record]
    issue.metadata_json = metadata
    await db.flush()
    return record


async def transition_food_policy(db):
    """Run before serving the new image. Idempotent, current settings only, one DB transaction."""
    from sqlalchemy.orm import selectinload
    from app.routes.spaces import _record_versioned_rule_change, _rule_set_snapshot
    spaces = list((await db.execute(select(Space).where(Space.deleted_at.is_(None)).options(selectinload(Space.space_rule_sets)).order_by(Space.id))).scalars())
    totals = {"spaces_changed": 0, "applications_snapshotted": 0, "historical_unverifiable": 0}
    for space in spaces:
        rules = [r for r in space.space_rule_sets if r.deleted_at is None]
        rule = next((r for r in rules if r.is_active), None) or next(iter(rules), None)
        if rule is None:
            continue
        space, rule = await load_space(db, space.id, lock=True)
        # Freeze *all* existing submitted applications before changing any food rules.
        missing_snapshot = or_(Event.submitted_rule_snapshot.is_(None), Event.submitted_rule_snapshot == JSON.NULL)
        events = list((await db.execute(select(Event).where(Event.space_id == space.id, missing_snapshot))).scalars())
        for event in events:
            historical = SimpleNamespace(submitted_rule_snapshot=None, created_at=event.created_at)
            await freeze_submission(db, historical, space, historical=True)
            # Adding an audit snapshot is not a user edit. Keep original timestamps
            # so activity lists do not jump and duplicate-submission checks stay stable.
            await db.execute(update(Event).where(Event.id == event.id, missing_snapshot).values(
                submitted_rule_snapshot=historical.submitted_rule_snapshot, updated_at=Event.updated_at,
            ).execution_options(synchronize_session=False))
            totals["applications_snapshotted"] += 1
            if not historical.submitted_rule_snapshot.get("verified"):
                totals["historical_unverifiable"] += 1
        current = deepcopy(rule.admin_rules or {})
        code = policy_code(current, "food")
        if code not in {"LIGHT_SNACKS_ALLOWED", "MEALS_ALLOWED"}:
            continue
        if current.get("food_policy_code") == "MEALS_ALLOWED" and current.get("food_policy") == FOOD_LABEL:
            continue
        expanded = code == "LIGHT_SNACKS_ALLOWED"
        before = _rule_set_snapshot(rule)
        normalize_current_food(current)
        rule.admin_rules = current
        after = _rule_set_snapshot(rule)
        after["space_rule_change"] = {"decision": "POLICY_TRANSITION", "source": POLICY,
            "changed_fields": ["food_policy_code", "food_policy"], "actual_applied_values": {"food_policy_code": "MEALS_ALLOWED", "food_policy": FOOD_LABEL},
            "public_reason": "다과·준비된 식사 반입 기준 통합. 현장 조리는 신청별 별도 검토.", "applied_at": iso(now())}
        history = await _record_versioned_rule_change(db, rule_set=rule, change_type="SYSTEM_REVIEW", before_snapshot=before,
            after_snapshot=after, created_by_user_id=None)
        if expanded and (await db.execute(select(OperatingFoodNotice).where(OperatingFoodNotice.space_id == space.id))).scalar_one_or_none() is None:
            db.add(OperatingFoodNotice(space_id=space.id, history_id=history.id))
        db.add(OperatingOutbox(action_key=f"food-sync:{space.id}:{history.id}", payload={"kind": "SPACE_SYNC", "space_id": space.id}))
        totals["spaces_changed"] += 1
    await db.flush()
    return totals


async def purge_expired(db):
    totals = {}
    for model in (OperatingCase, OperatingCaseRevision, OperatingEvaluation):
        result = await db.execute(delete(model).where(model.expires_at <= now()))
        totals[model.__tablename__] = result.rowcount
    # Proposals hold IDs/counts, not copied actual conditions or evidence contents.
    # Rule/application/decision history and source-evidence retention are deliberately untouched.
    return totals


async def process_outbox(db, limit=20):
    from sqlalchemy import or_
    from app.schemas.notifications import PushNotificationType
    from app.services import api_and_d_client
    from app.services.push_notification_service import enqueue_push_notification
    from app.services.space_sync_service import sync_space_to_apind
    from app.services.rule_change_apind_service import _json_text
    older = OperatingOutbox.__table__.alias("older_operating_job")
    for _ in range(limit):
        row = (await db.execute(select(OperatingOutbox).where(
            OperatingOutbox.status != "SYNCED",
            or_(OperatingOutbox.attempts == 0, OperatingOutbox.updated_at <= now() - timedelta(minutes=5)),
            ~select(older.c.id).where(older.c.id < OperatingOutbox.id, older.c.status != "SYNCED",
                older.c.payload["kind"].astext == "DECISION", OperatingOutbox.payload["kind"].astext == "DECISION",
                older.c.payload["apind_proposal_id"].astext == OperatingOutbox.payload["apind_proposal_id"].astext).exists(),
        ).order_by(OperatingOutbox.created_at).limit(1).with_for_update(skip_locked=True))).scalar_one_or_none()
        if row is None:
            break
        p = row.payload
        try:
            if p["kind"] in {"PROPOSAL", "DECISION"}:
                space = await db.get(Space, p["space_id"])
                if space is None:
                    row.status = "SYNCED"
                    continue
            if p["kind"] == "PROPOSAL":
                await enqueue_push_notification(db, user_id=int(space.owner_id.removeprefix("u_")),
                    notification_type=PushNotificationType.RULE_CHANGE_PROPOSAL_CREATED, category="rule_change",
                    action_code="RULE_CHANGE_PROPOSAL_CREATED", title="공간 규칙 변경 제안", body="운영 사례에 따른 변경 근거를 확인해주세요.",
                    target_endpoint=f"/api/spaces/{space.id}/rule-change/proposals/{p['proposal_id']}", target_method="GET",
                    target_params={"space_id": space.id, "proposal_id": p["proposal_id"]}, payload={"kind": "rule_change_proposal", **p})
            elif p["kind"] == "SPACE_SYNC":
                sync = await sync_space_to_apind(p["space_id"], trigger="food_policy_transition")
                if isinstance(sync, dict) and sync.get("success") is False and sync.get("code") != "SPACE_SYNC_SKIPPED":
                    raise RuntimeError("SPACE_SYNC_FAILED")
            elif p["kind"] == "SIGNAL":
                case = (await db.execute(select(OperatingCase).where(OperatingCase.event_id == p["event_id"], OperatingCase.expires_at > now()))).scalar_one_or_none()
                if case is None or case.revision != p["revision"]:
                    row.status = "SYNCED"
                    await db.commit()
                    continue
                space = await db.get(Space, case.space_id)
                event = await db.get(Event, case.event_id)
                facts = case.facts
                approved = facts.get("approved") or {}
                payload = {"event_id": case.event_id, "space_id": space.space_id, "dml_space_id": space.id,
                    "approval_type": approved["approval_type"],
                    "event_original": {"activity_date": utc(approved["start_at"]).replace(tzinfo=timezone.utc).astimezone(KST).strftime("%Y-%m-%d"),
                        "start_time": utc(approved["start_at"]).replace(tzinfo=timezone.utc).astimezone(KST).strftime("%H:%M"),
                        "end_time": utc(approved["end_at"]).replace(tzinfo=timezone.utc).astimezone(KST).strftime("%H:%M"),
                        "title": event.title,
                        "categories": _json_text(facts["categories"]), "expected_participants": approved.get("participants"),
                        "activity_start_at": approved.get("start_at"), "activity_end_at": approved.get("end_at"),
                        "food_policy": approved.get("food"), "alcohol_policy": approved.get("alcohol")},
                    "approval_context": {"operating_history": {"policy_version": POLICY, "case_revision": case.revision,
                        "rule_revision": facts.get("rule_revision"), "approved_conditions": approved,
                        "actual_conditions": facts.get("actual"), "outcome": facts["outcome"],
                        "opinion_links": await valid_review_opinions(db, case.event_id, facts.get("opinions", [])),
                        "problem_links": facts.get("confirmed_problem_refs", [])}},
                    "event_reviews": [], "live_feedback": []}
                code, body = await api_and_d_client.submit_rule_change_signal(payload)
                if not upstream_accepted(code, body):
                    raise RuntimeError(f"AI_OPERATING_SIGNAL_HTTP_{int(code or 0)}")
            elif p["kind"] == "DECISION":
                if p.get("history_id") and not p.get("space_synced"):
                    sync = await sync_space_to_apind(space.id, trigger="operating_rule_apply")
                    if not sync.get("success"):
                        raise RuntimeError("SPACE_SYNC_FAILED")
                    p = {**p, "space_synced": True}
                    row.payload = p
                if not p.get("notification_saved") and p.get("history_id"):
                    await enqueue_push_notification(db, user_id=int(space.owner_id.removeprefix("u_")),
                        notification_type=PushNotificationType.SPACE_RULE_UPDATED, category="rule_change", action_code="SPACE_RULE_UPDATED",
                        title="공간 규칙 변경 완료", body="선택한 항목의 실제 적용 내용을 확인해주세요.",
                        target_endpoint=f"/api/spaces/{space.id}/rule-change/logs/{p['history_id']}", target_method="GET",
                        target_params={"space_id": space.id, "log_id": p["history_id"]}, payload={"actual_applied_values": p["actual_applied_values"], "history_id": p["history_id"]})
                    row.payload = {**p, "notification_saved": True}
                origin = p.get("apind_proposal_id")
                if not origin:
                    row.payload = {**row.payload, "callback_skipped_reason": "NO_APIND_SOURCE"}
                    row.status, row.last_error = "SYNCED", None
                    row.attempts += 1
                    await db.commit()
                    continue
                source = (await db.execute(select(ApindRuleChangeProposal).where(
                    ApindRuleChangeProposal.apind_proposal_id == origin, ApindRuleChangeProposal.space_id == p["space_id"],
                ))).scalar_one_or_none()
                review = (await db.execute(select(OperatingRuleProposal).where(OperatingRuleProposal.proposal_id == p["proposal_id"],
                    OperatingRuleProposal.apind_proposal_id == origin, OperatingRuleProposal.space_id == p["space_id"]))).scalar_one_or_none()
                if source is None or review is None:
                    raise RuntimeError("AI_DECISION_SOURCE_MISMATCH")
                code, body = await api_and_d_client.send_rule_change_decision(origin, p["decision"],
                    selected_items=p["selected_items"], actual_applied_values=p["actual_applied_values"], request_id=p["request_id"],
                    dml_proposal_id=p["proposal_id"], proposal_complete=p["proposal_complete"], source_items=p["source_items"])
                if not upstream_accepted(code, body):
                    raise RuntimeError(f"AI_DECISION_CALLBACK_HTTP_{int(code or 0)}")
                if not isinstance(body, dict) or body.get("proposal_id") != origin or body.get("proposal_complete") is not p["proposal_complete"] or body.get("request_id") != p["request_id"] or body.get("actual_applied_values") != p["actual_applied_values"] or body.get("selected_items") != p["selected_items"]:
                    raise RuntimeError("AI_DECISION_ACK_REQUIRED")
                pending = (await db.execute(select(OperatingOutbox.id).where(OperatingOutbox.id != row.id,
                    OperatingOutbox.status != "SYNCED", OperatingOutbox.payload["apind_proposal_id"].astext == origin))).first()
                source.callback_status = "PENDING" if pending else "SYNCED"
                source.callback_last_success_at, source.callback_last_error = now(), None
                source.callback_retry_count = (source.callback_retry_count or 0) + 1
                source.callback_last_attempt_at = now()
            row.status, row.last_error = "SYNCED", None
        except Exception as exc:
            message = str(exc)
            safe_reason = message if isinstance(exc, RuntimeError) and message.startswith(("AI_", "SPACE_SYNC_")) else type(exc).__name__
            row.status, row.last_error = "FAILED", safe_reason
            log.warning("operating_outbox_retry action=%s error_type=%s", p["kind"], type(exc).__name__)
        row.attempts += 1
        row.updated_at = now()
        await db.commit()


def upstream_accepted(code, body):
    return 200 <= int(code or 0) < 300 and not (isinstance(body, dict) and (
        body.get("success") is False or str(body.get("status") or "").upper() in {"FAILED", "ERROR", "FAILURE"}))


async def maintenance_loop():
    from app.config.db import AsyncSessionLocal
    while True:
        try:
            async with AsyncSessionLocal() as db:
                await purge_expired(db)
                await db.commit()
                await process_outbox(db)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.error("operating_maintenance_failed error_type=%s", type(exc).__name__)
        await asyncio.sleep(60)
