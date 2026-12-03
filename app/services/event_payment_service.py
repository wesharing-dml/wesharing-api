import math
import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.event_deliberations import EventDeliberation
from app.models.event_participants import EventParticipant
from app.models.event_payments import EventPayment
from app.models.events import Event
from app.models.spaces import Space
from app.models.users import User
from app.schemas.event_payments import EventPaymentResponse
from app.i18n.messages import normalize_locale
from app.utils.file_util import S3FileUtil
from app.config.base_config import config
from app.services.term_service import get_terms


EXTERNAL_PAYMENT_GUIDE = "외부 결제 단계에서 PG 승인 완료 시 결제 상태가 COMPLETED로 갱신됩니다."
EVENT_PAYMENT_TERM_TYPE = "EVENT_PAYMENT"


PAYMENT_DISPLAY_EN_TEXT = {
    "안전 조건 확인 완료": "Safety conditions confirmed",
    "검토 참여자 확인 완료": "Reviewer confirmation completed",
    "이용 인원 줄이기": "Reduce participant count",
    "이용 시간 바꾸기": "Adjust usage time",
    "위험 요소 줄이기": "Reduce risk factors",
    "위험 점수에 따른 할인": "Discount based on risk score",
    "자가 확인 / 점검": "Self check / inspection",
    "Peer 보증 완료 시": "When peer support is completed",
    "관리자 자동 반영": "Automatically reflected for managers",
    "커뮤니티 레벨 혜택": "Community level benefit",
    "리스크 추가요금": "Risk surcharge",
    "리스크 추가 요금": "Risk surcharge",
    "커뮤니티 운영비": "Community operation fee",
    "정책 v0.2 공식(기본요금, 레벨 할인, 14% 운영비, 초기 리스크 추가요금, 위험 점수에 따른 할인) 기준 견적입니다.": (
        "Estimate based on policy v0.2: base fee, level discount, 14% operation fee, initial risk surcharge, and risk reduction discount."
    ),
    "환불/취소 금액은 시작 24시간 전 전액 환불, 시작 24시간 이내 또는 시작 후 환불 불가 정책 기준으로 계산됩니다.": (
        "Refunds/cancellations are calculated under the policy of full refund until 24 hours before start, and no refund within 24 hours of start or after start."
    ),
    "외부 결제 단계에서 PG 승인 완료 시 결제 상태가 COMPLETED로 갱신됩니다.": (
        "The payment status is updated to COMPLETED when PG approval is completed in the external payment step."
    ),
    "외부 결제 연동 전까지는 러프 금액 산정과 서명/약관 저장까지 진행됩니다.": (
        "Until external payment is connected, this step calculates an estimated amount and stores signatures/terms agreement."
    ),
}


def _payment_text(value: Any, locale: str | None = None) -> Any:
    if not isinstance(value, str):
        return value
    value = value.replace("위험 줄임 할인", "위험 점수에 따른 할인").replace("리스크 스코어 낮춤", "위험 점수에 따른 할인")
    return PAYMENT_DISPLAY_EN_TEXT.get(value, value) if normalize_locale(locale) == "en" else value


def _localize_payment_quote(quote: dict[str, Any], locale: str | None = None) -> dict[str, Any]:
    localized = dict(quote)
    localized["note"] = _payment_text(localized.get("note"), locale)
    localized["refund_policy_summary"] = _payment_text(localized.get("refund_policy_summary"), locale)
    breakdown = localized.get("breakdown")
    if isinstance(breakdown, dict):
        breakdown = dict(breakdown)
        for key in ("expected_credit", "risk_reduction_discount"):
            item = breakdown.get(key)
            if isinstance(item, dict):
                item = dict(item)
                item["label"] = _payment_text(item.get("label"), locale)
                breakdown[key] = item
        risk_reduction = breakdown.get("risk_reduction")
        if isinstance(risk_reduction, dict) and "actions" in risk_reduction:
            risk_reduction = dict(risk_reduction)
            actions = []
            for action in risk_reduction.get("actions") or []:
                if isinstance(action, dict):
                    localized_action = dict(action)
                    localized_action["label"] = _payment_text(localized_action.get("label"), locale)
                    actions.append(localized_action)
                else:
                    actions.append(action)
            risk_reduction["actions"] = actions
            breakdown["risk_reduction"] = risk_reduction
        localized["breakdown"] = breakdown
    return localized


def _active_rule_pricing(space: Any | None) -> dict[str, Any]:
    rule_sets = getattr(space, "space_rule_sets", None) or []
    active_rule = None
    for rule_set in rule_sets:
        if getattr(rule_set, "deleted_at", None) is None and getattr(rule_set, "is_active", False):
            active_rule = rule_set
            break
    if active_rule is None and rule_sets:
        active_rule = rule_sets[0]

    admin_rules = getattr(active_rule, "admin_rules", None) if active_rule is not None else None
    if not isinstance(admin_rules, dict):
        return {}
    pricing = admin_rules.get("pricing")
    return pricing if isinstance(pricing, dict) else {}


def _first_present(*values: Any) -> Any:
    for value in values:
        if value is not None and value != "":
            return value
    return None


def _is_free_pricing_value(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return text in {"무료", "free", "no_fee", "none", "없음", "무상"}


def _to_float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _rate_ratio(rate: Any) -> float | None:
    numeric_rate = _to_float_or_none(rate)
    if numeric_rate is None:
        return None
    return round(numeric_rate / 100, 6)


def _rate_label(rate: Any) -> str | None:
    numeric_rate = _to_float_or_none(rate)
    if numeric_rate is None:
        return None
    return f"{numeric_rate:g}%"


def _rate_display_fields(rate: Any, *, ratio: Any = None, label: Any = None) -> dict[str, Any]:
    explicit_ratio = _to_float_or_none(ratio)
    rate_label = label if isinstance(label, str) and label else _rate_label(rate)
    return {
        "rate_ratio": explicit_ratio if explicit_ratio is not None else _rate_ratio(rate),
        "rate_label": rate_label,
    }


def _pricing_fields(space: Any | None) -> dict[str, Any]:
    pricing = _active_rule_pricing(space)
    fee_policy = getattr(space, "fee_policy", None) if space is not None else None
    fee_amount = getattr(space, "fee_amount", None) if space is not None else None
    fee_duration = getattr(space, "fee_duration", None) if space is not None else None
    fee_time_unit = getattr(space, "fee_time_unit", None) if space is not None else None

    pricing_fee_type = _first_present(pricing.get("fee_type"), pricing.get("feeType"))
    pricing_amount = _first_present(
        pricing.get("base_fee_per_hour"),
        pricing.get("baseFeePerHour"),
        pricing.get("usage_fee"),
    )
    pricing_amount_number = _to_float_or_none(pricing_amount)
    space_amount_number = _to_float_or_none(fee_amount)
    has_pricing_amount = pricing_amount is not None
    has_active_pricing = bool(pricing) and (
        pricing.get("is_free") is not None
        or pricing_fee_type is not None
        or has_pricing_amount
    )
    if has_active_pricing:
        if pricing.get("is_free") is True:
            fee_policy = "무료"
            fee_amount = 0
        elif pricing_amount_number is not None and pricing_amount_number > 0:
            fee_policy = "유료"
            fee_amount = pricing_amount
        elif _is_free_pricing_value(pricing_fee_type):
            fee_policy = "무료"
            fee_amount = 0
        else:
            fee_policy = "유료"
            fee_amount = _first_present(
                pricing.get("base_fee_per_hour"),
                pricing.get("baseFeePerHour"),
                pricing.get("usage_fee"),
                fee_amount,
            )
    elif _is_free_pricing_value(fee_policy) and not (space_amount_number is not None and space_amount_number > 0):
        fee_policy = "무료"
        fee_amount = 0
    else:
        fee_policy = _first_present(pricing_fee_type, fee_policy)

    if not _is_free_pricing_value(fee_policy):
        fee_amount = _first_present(
            pricing.get("base_fee_per_hour"),
            pricing.get("baseFeePerHour"),
            pricing.get("usage_fee"),
            fee_amount,
        )
    fee_duration = _first_present(pricing.get("fee_duration"), pricing.get("feeDuration"), fee_duration, 1)
    fee_time_unit = _first_present(pricing.get("fee_time_unit"), pricing.get("feeTimeUnit"), fee_time_unit, "hours")
    extra_person_base_count = _first_present(
        pricing.get("extra_person_base_count"),
        pricing.get("extraPersonBaseCount"),
        pricing.get("additional_person_base_count"),
        pricing.get("additionalPersonBaseCount"),
    )
    extra_person_fee = _first_present(
        pricing.get("extra_person_fee"),
        pricing.get("extraPersonFee"),
        pricing.get("additional_person_fee"),
        pricing.get("additionalPersonFee"),
    )

    return {
        "fee_policy": fee_policy,
        "fee_amount": fee_amount,
        "fee_duration": fee_duration,
        "fee_time_unit": fee_time_unit,
        "extra_person_base_count": extra_person_base_count,
        "extra_person_fee": extra_person_fee,
    }


def _is_space_free_policy(space: Any | None) -> bool:
    if space is None:
        return False
    fee_policy = str(_pricing_fields(space).get("fee_policy") or "").strip().lower()
    return _is_free_pricing_value(fee_policy)


def space_pricing_response_fields(space: Any) -> dict[str, Any]:
    """Use the same active-rule prices for space cards and payment quotes."""
    pricing = _pricing_fields(space)
    policy = pricing['fee_policy']
    return {
        **{key: pricing[key] for key in ('fee_policy', 'fee_amount', 'fee_duration', 'fee_time_unit')},
        'fee_type': policy,
        'fee_amount_unit': getattr(space, 'fee_amount_unit', None) or 'KRW',
        'is_free': _is_free_pricing_value(policy) if policy is not None else None,
    }


def _round_amount(value: float, *, currency: str = "KRW") -> float:
    quantum = Decimal("1") if str(currency or "").upper() == "KRW" else Decimal("0.01")
    return float(Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP))


def _parse_time_slot_hours(slot: str | None) -> float | None:
    pattern = re.compile(r"(\d{1,2}):(\d{2})\s*[~-]\s*(\d{1,2}):(\d{2})")
    match = pattern.search(slot or "")
    if not match:
        return None

    start_hour, start_minute, end_hour, end_minute = map(int, match.groups())
    start_total = start_hour * 60 + start_minute
    end_total = end_hour * 60 + end_minute
    if end_total <= start_total:
        end_total += 24 * 60
    return (end_total - start_total) / 60


def _estimate_duration_hours(time_slots: List[str] | None, *, start_time: str | None = None, end_time: str | None = None) -> float:
    if not time_slots:
        return max(_parse_time_slot_hours(f"{start_time or ''}~{end_time or ''}") or 1.0, 1.0)

    total_hours = 0.0
    for slot in time_slots:
        parsed_hours = _parse_time_slot_hours(slot)
        if parsed_hours is None:
            total_hours += 1.0
            continue
        total_hours += parsed_hours

    return max(total_hours, 1.0)


def _parse_event_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if value is None or value == "":
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def estimate_event_day_count(event: Any) -> int:
    start_date = _parse_event_date(getattr(event, "activity_date", None))
    end_date = _parse_event_date(getattr(event, "activity_end_date", None)) or start_date
    if start_date is None or end_date is None or end_date < start_date:
        return 1
    return max((end_date - start_date).days + 1, 1)


def estimate_event_duration_hours(event: Any) -> float:
    daily_hours = _estimate_duration_hours(
        getattr(event, "time_slots", None),
        start_time=getattr(event, "start_time", None),
        end_time=getattr(event, "end_time", None),
    )
    return max(daily_hours * estimate_event_day_count(event), 1.0)


def _estimate_space_base_amount(space: Any, duration_hours: float, expected_participants: int, *, snapshot: dict | None = None) -> float:
    if (snapshot.get("is_free") if snapshot else _is_space_free_policy(space)):
        return 0.0

    pricing = snapshot["pricing"] if snapshot else _pricing_fields(space)
    fee_amount = _to_float_or_none(pricing.get("fee_amount"))
    if fee_amount:
        fee_duration = float(_to_float_or_none(pricing.get("fee_duration")) or 1)
        fee_time_unit = str(pricing.get("fee_time_unit") or "hours").lower()

        if fee_time_unit in {"hour", "hours"}:
            unit_hours = fee_duration
        elif fee_time_unit in {"min", "mins", "minute", "minutes"}:
            unit_hours = max(fee_duration / 60, 0.5)
        elif fee_time_unit in {"day", "days"}:
            unit_hours = fee_duration * 24
        else:
            unit_hours = 1

        multiplier = max(math.ceil(duration_hours / max(unit_hours, 1)), 1)
        extra_person_base_count = _to_float_or_none(pricing.get("extra_person_base_count"))
        extra_person_fee = _to_float_or_none(pricing.get("extra_person_fee"))
        extra_person_amount = 0.0
        if extra_person_base_count is not None and extra_person_fee is not None and extra_person_fee > 0:
            extra_person_count = max(int(expected_participants or 0) - int(extra_person_base_count), 0)
            extra_person_amount = extra_person_count * extra_person_fee
        return (fee_amount * multiplier) + extra_person_amount

    participant_factor = max(expected_participants - 8, 0) * 500
    return max(duration_hours, 1) * 7000 + participant_factor


def _level_discount_rate(user: Any) -> float:
    level = int(getattr(user, "level", 1) or 1)
    if level >= 3:
        return 3.0
    if level >= 2:
        return 2.0
    return 0.0


def _risk_class_for_score(score: float | None) -> str | None:
    if score is None:
        return None
    if score <= 40:
        return "Low"
    if score <= 70:
        return "Medium"
    return "High"


def _risk_surcharge_rate_for_class(risk_class: str | None) -> float:
    if risk_class == "High":
        return 5.0
    if risk_class == "Medium":
        return 2.0
    return 0.0


def _risk_surcharge_rate(event: Any) -> tuple[float, str | None]:
    risk = getattr(event, "risk_assess_result", None) or {}
    decision = risk.get("decision")
    tier = risk.get("tier")
    risk_class = risk.get("risk_class")

    if risk_class == "High" or tier in {"고위험", "High"}:
        return 5.0, str(risk_class or tier or "High")
    if risk_class == "Medium" or tier in {"주의", "CAUTION", "Medium"}:
        return 2.0, str(risk_class or tier or "Medium")
    if decision == "NEEDS_DELIBERATION":
        return 5.0, str(risk_class or tier or "위험")

    if tier in {"주의", "CAUTION"}:
        return 2.0, str(tier)
    return 0.0, str(tier) if tier else None


def _loaded_event_deliberation(event: Any) -> Any | None:
    try:
        state = inspect(event)
        if "deliberation" in state.unloaded:
            return None
    except Exception:
        pass
    return getattr(event, "deliberation", None)


def _event_risk_score(event: Any, deliberation: Any | None = None) -> float | None:
    risk = getattr(event, "risk_assess_result", None) or {}
    if isinstance(risk, dict):
        for key in ("risk_score", "total_score", "score"):
            try:
                value = risk.get(key)
                if value is not None:
                    return float(value)
            except (TypeError, ValueError):
                continue
    deliberation = deliberation if deliberation is not None else _loaded_event_deliberation(event)
    try:
        value = getattr(deliberation, "risk_score", None)
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _numeric_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _approved_light_adjustments(event: Any, deliberation: Any | None = None) -> list[dict[str, Any]]:
    deliberation = deliberation if deliberation is not None else _loaded_event_deliberation(event)
    approval_context = getattr(deliberation, "approval_context", None)
    if not isinstance(approval_context, dict):
        return []
    light_adjustment = approval_context.get("light_adjustment")
    if not isinstance(light_adjustment, dict):
        return []
    applied_policy = light_adjustment.get("applied_policy")
    if isinstance(applied_policy, dict) and isinstance(applied_policy.get("approved_adjustments"), list):
        return [item for item in applied_policy["approved_adjustments"] if isinstance(item, dict)]
    owner_review = light_adjustment.get("owner_review")
    if not isinstance(owner_review, dict) or owner_review.get("decision") != "approve":
        return []
    proposer_submission = light_adjustment.get("proposer_submission")
    if isinstance(proposer_submission, dict) and isinstance(proposer_submission.get("proposed_adjustments"), list):
        return [item for item in proposer_submission["proposed_adjustments"] if isinstance(item, dict)]
    return []


def _risk_reduction_context(event: Any, credit_options: dict[str, bool], deliberation: Any | None = None) -> dict[str, Any]:
    actions: list[dict[str, Any]] = []
    if credit_options.get("self_assessment_credit_opt_in"):
        actions.append({"key": "self_assessment", "label": "안전 조건 확인 완료", "score_delta": -4})
    if credit_options.get("peer_verification_credit_opt_in"):
        actions.append({"key": "peer_verification", "label": "검토 참여자 확인 완료", "score_delta": -4})

    risky_adjustment_count = 0
    for item in _approved_light_adjustments(event, deliberation):
        field_key = str(item.get("field_key") or "")
        current_value = item.get("current_value")
        proposed_value = item.get("proposed_value")
        if field_key == "max_capacity":
            current_number = _numeric_or_none(current_value)
            proposed_number = _numeric_or_none(proposed_value)
            if current_number is not None and proposed_number is not None and proposed_number < current_number:
                actions.append({"key": "capacity_adjustment", "label": "이용 인원 줄이기", "score_delta": -6})
        elif field_key in {"opening_hours", "start_time", "end_time", "time_slots"} and current_value != proposed_value:
            actions.append({"key": "time_adjustment", "label": "이용 시간 바꾸기", "score_delta": -6})
        elif field_key in {"equipment_types", "food_policy", "alcohol_policy", "noise_level", "special_requests", "categories"}:
            if current_value != proposed_value:
                risky_adjustment_count += 1

    if risky_adjustment_count:
        actions.append(
            {
                "key": "risk_factor_reduction",
                "label": "위험 요소 줄이기",
                "score_delta": max(-10, risky_adjustment_count * -6),
            }
        )

    reduction_score = sum(int(action["score_delta"]) for action in actions)
    return {
        "actions": actions,
        "risk_reduction_score": reduction_score,
    }


def build_event_payment_quote(
    event: Any,
    user: Any,
    space: Any,
    *,
    credit_options_override: dict[str, bool] | None = None,
    deliberation: Any | None = None,
    locale: str | None = None,
) -> Dict[str, Any]:
    duration_hours = estimate_event_duration_hours(event)
    duration_days = estimate_event_day_count(event)
    snapshot = getattr(event, "reservation_pricing_snapshot", None)
    currency = (snapshot or {}).get("currency") or getattr(space, "fee_amount_unit", None) or "KRW"
    base_amount = _estimate_space_base_amount(space, duration_hours, int(event.expected_participants or 1), snapshot=snapshot)

    # New reservations have a frozen price basis. Round their line items before
    # summing so the charged total and provider ledger reconcile to the won.
    new_pricing = bool(snapshot and snapshot.get("pricing_policy_version") == "PROVIDER_V1")
    if new_pricing:
        base_amount = _round_amount(base_amount, currency=currency)
    level_discount_rate = _level_discount_rate(user)
    level_discount_amount = base_amount * (level_discount_rate / 100)

    risk_surcharge_rate, risk_label = _risk_surcharge_rate(event)
    risk_surcharge_amount = base_amount * (risk_surcharge_rate / 100)

    initial_risk_score = _event_risk_score(event, deliberation)
    initial_risk_level = _risk_class_for_score(initial_risk_score) or risk_label
    credit_options = credit_options_override if credit_options_override is not None else _event_credit_options(event)
    reduction_context = _risk_reduction_context(event, credit_options, deliberation)
    residual_risk_score = (
        max(0.0, min(100.0, initial_risk_score + float(reduction_context["risk_reduction_score"])))
        if initial_risk_score is not None
        else None
    )
    residual_risk_level = _risk_class_for_score(residual_risk_score) if residual_risk_score is not None else initial_risk_level
    residual_risk_surcharge_rate = _risk_surcharge_rate_for_class(residual_risk_level)
    residual_risk_surcharge_amount = base_amount * (residual_risk_surcharge_rate / 100)

    community_operation_fee_rate = 14.0 if base_amount > 0 else 0.0
    community_operation_fee_amount = base_amount * (community_operation_fee_rate / 100)
    expected_credit_amount = max(risk_surcharge_amount - residual_risk_surcharge_amount, 0.0)
    deposit_amount = 0.0
    final_amount = base_amount - level_discount_amount + risk_surcharge_amount + community_operation_fee_amount - expected_credit_amount

    base_amount = _round_amount(base_amount, currency=currency)
    level_discount_amount = _round_amount(level_discount_amount, currency=currency)
    risk_surcharge_amount = _round_amount(risk_surcharge_amount, currency=currency)
    residual_risk_surcharge_amount = _round_amount(residual_risk_surcharge_amount, currency=currency)
    community_operation_fee_amount = _round_amount(community_operation_fee_amount, currency=currency)
    expected_credit_amount = _round_amount(expected_credit_amount, currency=currency)
    deposit_amount = _round_amount(deposit_amount, currency=currency)
    final_amount = max(_round_amount(final_amount, currency=currency), 0.0)

    if new_pricing:
        final_amount = max(_round_amount(base_amount - level_discount_amount + risk_surcharge_amount + community_operation_fee_amount - expected_credit_amount, currency=currency), 0.0)
    operating_fee = _round_amount(base_amount * .10, currency=currency)
    community_fee = community_operation_fee_amount - operating_fee
    quote = {
        "base_amount": base_amount,
        "level_discount_rate": level_discount_rate,
        "level_discount_rate_ratio": _rate_ratio(level_discount_rate),
        "level_discount_rate_label": _rate_label(level_discount_rate),
        "level_discount_amount": level_discount_amount,
        "risk_surcharge_rate": risk_surcharge_rate,
        "risk_surcharge_rate_ratio": _rate_ratio(risk_surcharge_rate),
        "risk_surcharge_rate_label": _rate_label(risk_surcharge_rate),
        "risk_surcharge_amount": risk_surcharge_amount,
        "risk_reduction_discount_amount": expected_credit_amount,
        "community_operation_fee_rate": community_operation_fee_rate,
        "community_operation_fee_rate_ratio": _rate_ratio(community_operation_fee_rate),
        "community_operation_fee_rate_label": _rate_label(community_operation_fee_rate),
        "community_operation_fee_amount": community_operation_fee_amount,
        "expected_credit_amount": expected_credit_amount,
        "deposit_amount": deposit_amount,
        "final_amount": final_amount,
        "currency": currency,
        "risk_label": risk_label,
        "note": "정책 v0.2 공식(기본요금, 레벨 할인, 14% 운영비, 초기 리스크 추가요금, 위험 점수에 따른 할인) 기준 견적입니다.",
        "refund_policy_summary": "환불/취소 금액은 시작 24시간 전 전액 환불, 시작 24시간 이내 또는 시작 후 환불 불가 정책 기준으로 계산됩니다.",
        "breakdown": {
            "platform_operation_fee": {"rate": 10.0, "amount": operating_fee},
            "community_contribution": {"amount": community_fee},
            "duration_hours": duration_hours,
            "duration_days": duration_days,
            "expected_participants": int(event.expected_participants or 1),
            "level_discount": {
                "rate": level_discount_rate,
                **_rate_display_fields(level_discount_rate),
                "amount": -level_discount_amount,
            },
            "risk_surcharge": {
                "rate": risk_surcharge_rate,
                **_rate_display_fields(risk_surcharge_rate),
                "amount": risk_surcharge_amount,
                "label": risk_label,
                "initial_risk_level": initial_risk_level,
                "initial_risk_score": initial_risk_score,
            },
            "community_operation_fee": {
                "rate": community_operation_fee_rate,
                **_rate_display_fields(community_operation_fee_rate),
                "amount": community_operation_fee_amount,
            },
            "expected_credit": {
                "amount": -expected_credit_amount,
                "label": "위험 점수에 따른 할인",
                "status": "APPLIED" if expected_credit_amount > 0 else "NOT_APPLIED",
            },
            "risk_reduction_discount": {
                "amount": -expected_credit_amount,
                "label": "위험 점수에 따른 할인",
                "status": "APPLIED" if expected_credit_amount > 0 else "NOT_APPLIED",
            },
            "risk_reduction": {
                "initial_risk_score": initial_risk_score,
                "initial_risk_level": initial_risk_level,
                "initial_risk_surcharge_amount": risk_surcharge_amount,
                "risk_reduction_score": reduction_context["risk_reduction_score"],
                "residual_risk_score": residual_risk_score,
                "residual_risk_level": residual_risk_level,
                "residual_risk_surcharge_amount": residual_risk_surcharge_amount,
                "actions": reduction_context["actions"],
            },
            "deposit": {
                "amount": deposit_amount,
                "status": "NOT_APPLIED",
            },
            "final_amount": final_amount,
        },
    }
    return _localize_payment_quote(quote, locale)


def _event_credit_options(event: Any) -> dict[str, bool]:
    risk_result = getattr(event, "risk_assess_result", None)
    if not isinstance(risk_result, dict):
        return {
            "self_assessment_credit_opt_in": False,
            "peer_verification_credit_opt_in": False,
        }
    options = risk_result.get("credit_options") if isinstance(risk_result.get("credit_options"), dict) else {}
    return {
        "self_assessment_credit_opt_in": bool(options.get("self_assessment_credit_opt_in", False)),
        "peer_verification_credit_opt_in": bool(options.get("peer_verification_credit_opt_in", False)),
    }


async def get_active_terms(db: AsyncSession, term_type: str):
    return await get_terms(db, term_type=term_type)


def assert_payment_access_allowed(event: Event) -> None:
    lifecycle_status = str(getattr(event, "lifecycle_status", "") or "")
    if lifecycle_status == "EXPIRED_UNPAID":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "PAYMENT_WINDOW_EXPIRED",
                "content": "운영 종료 시각이 지나 결제를 진행할 수 없습니다. 새 이벤트를 제안해 주세요.",
            },
        )

    approved_lifecycle_statuses = {
        "APPROVED",
        "PAYMENT_PENDING",
        "PAYMENT_IN_PROGRESS",
        "PAYMENT_COMPLETED",
        "EVENT_IN_PROGRESS",
        "EVENT_COMPLETED",
    }
    if lifecycle_status in approved_lifecycle_statuses:
        return

    # 정책상 결제 진입 허용 상태:
    # 1) event.status가 risk_completed
    # 2) 정책 체크 결과가 AUTO_PASS + event.status가 중립/미확정 상태(레거시 데이터 보정 전용)
    #    - 주의: light_deliberation_required / need_deliberation 상태는 AUTO_PASS여도 결제 진입 불가
    policy_auto_pass = str(getattr(event, "proposal_check_status", "") or "").upper() == "AUTO_PASS"
    neutral_statuses = {"", "risk_pending", "proposed", "under_review", "deliberation_requested"}
    event_status = str(getattr(event, "status", "") or "")
    allow_legacy_auto_pass = policy_auto_pass and event_status in neutral_statuses
    if event_status != "risk_completed" and not allow_legacy_auto_pass:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "PAYMENT_NOT_AVAILABLE",
                "content": "정책상 승인 완료된 이벤트만 결제 페이지에 진입할 수 있습니다.",
            },
        )


def _build_public_file_url(file_key: str) -> str:
    if file_key.startswith("http://") or file_key.startswith("https://"):
        return file_key
    s3 = S3FileUtil()
    if config.AWS_S3_PUBLIC_BASE_URL:
        return f"{config.AWS_S3_PUBLIC_BASE_URL.rstrip('/')}/{file_key.lstrip('/')}"
    return s3.generate_download_presigned_url(file_key, expires_in=60 * 60 * 12)


def build_event_payment_summary(event: Event, space: Space) -> Dict[str, Any]:
    first_image = None
    image_assets: List[Dict[str, Any]] = []
    if getattr(space, "space_images", None):
        for image in space.space_images:
            if not getattr(image, "key", None):
                continue
            image_assets.append(
                {
                    "type": getattr(image, "type", "image") or "image",
                    "key": image.key,
                    "url": _build_public_file_url(image.key),
                }
            )
        first_image = image_assets[0]["key"] if image_assets else None

    return {
        "event_id": event.id,
        "title": event.title,
        "activity_date": event.activity_date,
        "time_slots": event.time_slots or [],
        "expected_participants": event.expected_participants,
        "space_id": space.id,
        "space_name": space.name,
        "space_address": space.address,
        "space_images": image_assets,
        "space_image": first_image,
    }


async def get_payment_context_by_participant_id(
    db: AsyncSession,
    event_participant_id: int,
    user_id: int,
) -> Tuple[Event, Space, EventParticipant, User]:
    def _participant_options():
        return (
            selectinload(EventParticipant.event).selectinload(Event.space).selectinload(Space.space_images),
            selectinload(EventParticipant.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
            selectinload(EventParticipant.event).selectinload(Event.deliberation),
        )

    stmt_participant = (
        select(EventParticipant)
        .where(
            EventParticipant.id == event_participant_id,
            EventParticipant.deleted_at.is_(None),
            EventParticipant.application_status != "CANCELLED",
        )
        .options(*_participant_options())
    )
    participant_result = await db.execute(stmt_participant)
    participant = participant_result.scalar_one_or_none()

    if participant is None or int(participant.user_id) != int(user_id):
        # FE historically called this legacy endpoint with event_id in the path.
        # Keep participant-id support, but also resolve the current user's participant row by event_id.
        stmt_participant_by_event = (
            select(EventParticipant)
            .where(
                EventParticipant.event_id == event_participant_id,
                EventParticipant.user_id == user_id,
                EventParticipant.deleted_at.is_(None),
                EventParticipant.application_status != "CANCELLED",
            )
            .options(*_participant_options())
        )
        participant_by_event_result = await db.execute(stmt_participant_by_event)
        participant_by_event = participant_by_event_result.scalar_one_or_none()
        if participant_by_event is not None:
            participant = participant_by_event

    if participant is None or participant.event is None or participant.event.space is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_PARTICIPANT_NOT_FOUND", "content": "이벤트 참여 정보를 찾을 수 없습니다."})

    if int(participant.user_id) != int(user_id):
        raise HTTPException(
            status_code=403,
            detail={"code": "NOT_EVENT_PARTICIPANT", "content": "본인 결제 건만 조회/수정할 수 있습니다."},
        )

    event = participant.event
    assert_payment_access_allowed(event)

    stmt_user = select(User).where(User.id == user_id, User.deleted_at.is_(None))
    user_result = await db.execute(stmt_user)
    user = user_result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "content": "사용자 정보를 찾을 수 없습니다."})

    return event, event.space, participant, user


async def get_payment_context_by_event_id(
    db: AsyncSession,
    event_id: int,
    user_id: int,
) -> Tuple[Event, Space, User]:
    stmt_event = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(
            selectinload(Event.space).selectinload(Space.space_images),
            selectinload(Event.space).selectinload(Space.space_rule_sets),
            selectinload(Event.deliberation),
        )
    )
    event_result = await db.execute(stmt_event)
    event = event_result.scalar_one_or_none()
    if event is None or event.space is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})

    if int(event.proposer_id) != int(user_id):
        raise HTTPException(
            status_code=403,
            detail={"code": "EVENT_HOST_ONLY", "content": "이벤트 제안자만 결제 정보를 조회/수정할 수 있습니다."},
        )

    assert_payment_access_allowed(event)

    stmt_user = select(User).where(User.id == user_id, User.deleted_at.is_(None))
    user_result = await db.execute(stmt_user)
    user = user_result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "content": "사용자 정보를 찾을 수 없습니다."})

    return event, event.space, user


async def get_payment_context_by_payment_id(
    db: AsyncSession,
    payment_id: int,
    user_id: int,
) -> Tuple[EventPayment, Event, Space, Optional[EventParticipant], User]:
    stmt_payment = (
        select(EventPayment)
        .where(EventPayment.id == payment_id, EventPayment.deleted_at.is_(None))
        .options(
            selectinload(EventPayment.event).selectinload(Event.space).selectinload(Space.space_images),
            selectinload(EventPayment.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
            selectinload(EventPayment.event).selectinload(Event.deliberation),
            selectinload(EventPayment.participant),
        )
    )
    payment_result = await db.execute(stmt_payment)
    payment = payment_result.scalar_one_or_none()
    if payment is None or payment.event is None or payment.event.space is None:
        raise HTTPException(status_code=404, detail={"code": "PAYMENT_NOT_FOUND", "content": "결제 정보를 찾을 수 없습니다."})

    if payment.user_id != user_id:
        raise HTTPException(status_code=403, detail={"code": "PAYMENT_FORBIDDEN", "content": "본인 결제 건만 조회/수정할 수 있습니다."})

    assert_payment_access_allowed(payment.event)

    stmt_user = select(User).where(User.id == user_id, User.deleted_at.is_(None))
    user_result = await db.execute(stmt_user)
    user = user_result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "content": "사용자 정보를 찾을 수 없습니다."})

    return payment, payment.event, payment.event.space, payment.participant, user


def apply_quote_to_payment(payment: EventPayment, quote: Dict[str, Any]) -> None:
    payment.base_amount = quote["base_amount"]
    payment.level_discount_rate = quote["level_discount_rate"]
    payment.level_discount_amount = quote["level_discount_amount"]
    payment.risk_surcharge_rate = quote["risk_surcharge_rate"]
    payment.risk_surcharge_amount = quote["risk_surcharge_amount"]
    payment.community_operation_fee_rate = quote["community_operation_fee_rate"]
    payment.community_operation_fee_amount = quote["community_operation_fee_amount"]
    payment.expected_credit_amount = quote["expected_credit_amount"]
    payment.deposit_amount = quote["deposit_amount"]
    payment.final_amount = quote["final_amount"]
    payment.currency = quote["currency"]
    payment.fee_breakdown = quote["breakdown"]


async def create_event_payment(
    db: AsyncSession,
    event: Event,
    user: User,
    participant: Optional[EventParticipant] = None,
) -> EventPayment:
    stmt_payment = select(EventPayment).where(
        EventPayment.event_id == event.id,
        EventPayment.user_id == user.id,
        EventPayment.deleted_at.is_(None),
    )
    payment_result = await db.execute(stmt_payment)
    existing = payment_result.scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail={"code": "PAYMENT_ALREADY_EXISTS", "content": "해당 이벤트의 결제는 이미 생성되어 있습니다."},
        )

    stmt_deliberation = select(EventDeliberation).where(
        EventDeliberation.event_id == event.id,
        EventDeliberation.deleted_at.is_(None),
    )
    deliberation_result = await db.execute(stmt_deliberation)
    deliberation = deliberation_result.scalar_one_or_none()

    from app.services.provider_management_service import assert_paid_reservation_allowed, pricing_snapshot
    await assert_paid_reservation_allowed(db, event, event.space)
    if not event.reservation_pricing_snapshot:
        event.reservation_pricing_snapshot = pricing_snapshot(event.space)
    quote = build_event_payment_quote(event, user, event.space, deliberation=deliberation)
    event_credit_options = _event_credit_options(event)
    payment = EventPayment(
        event_id=event.id,
        event_participant_id=participant.id if participant is not None else None,
        user_id=user.id,
        payment_reference=f"EVP-{event.id}-{user.id}",
        self_assessment_credit_opt_in=event_credit_options["self_assessment_credit_opt_in"],
        peer_verification_credit_opt_in=event_credit_options["peer_verification_credit_opt_in"],
        operation_checks=[],
        agreed_term_ids=[],
    )
    apply_quote_to_payment(payment, quote)
    db.add(payment)
    await db.flush()
    return payment


async def get_payment_by_participant(
    db: AsyncSession,
    participant_id: int,
) -> EventPayment | None:
    stmt_payment = select(EventPayment).where(
        EventPayment.event_participant_id == participant_id,
        EventPayment.deleted_at.is_(None),
    )
    payment_result = await db.execute(stmt_payment)
    return payment_result.scalar_one_or_none()


async def get_payment_by_event(
    db: AsyncSession,
    event_id: int,
    user_id: int,
) -> EventPayment | None:
    stmt_payment = select(EventPayment).where(
        EventPayment.event_id == event_id,
        EventPayment.user_id == user_id,
        EventPayment.deleted_at.is_(None),
    )
    payment_result = await db.execute(stmt_payment)
    return payment_result.scalar_one_or_none()


def payment_to_response(payment: EventPayment, event: Event, space: Space, *, locale: str | None = None) -> EventPaymentResponse:
    raw_breakdown = payment.fee_breakdown if isinstance(payment.fee_breakdown, dict) else {}

    duration_hours = raw_breakdown.get("duration_hours")
    if duration_hours is None:
        duration_hours = estimate_event_duration_hours(event)

    duration_days = raw_breakdown.get("duration_days")
    if duration_days is None:
        duration_days = estimate_event_day_count(event)

    expected_participants = raw_breakdown.get("expected_participants")
    if expected_participants is None:
        expected_participants = int(getattr(event, "expected_participants", 1) or 1)

    level_discount_raw = raw_breakdown.get("level_discount") if isinstance(raw_breakdown.get("level_discount"), dict) else {}
    risk_surcharge_raw = raw_breakdown.get("risk_surcharge") if isinstance(raw_breakdown.get("risk_surcharge"), dict) else {}
    community_fee_raw = (
        raw_breakdown.get("community_operation_fee") if isinstance(raw_breakdown.get("community_operation_fee"), dict) else {}
    )
    expected_credit_raw = raw_breakdown.get("expected_credit") if isinstance(raw_breakdown.get("expected_credit"), dict) else {}
    risk_reduction_discount_raw = (
        raw_breakdown.get("risk_reduction_discount")
        if isinstance(raw_breakdown.get("risk_reduction_discount"), dict)
        else expected_credit_raw
    )
    deposit_raw = raw_breakdown.get("deposit") if isinstance(raw_breakdown.get("deposit"), dict) else {}

    def _breakdown_rate_fields(raw_item: dict[str, Any], fallback_rate: Any = None) -> dict[str, Any]:
        rate = raw_item.get("rate", fallback_rate)
        return _rate_display_fields(rate, ratio=raw_item.get("rate_ratio"), label=raw_item.get("rate_label"))

    operating_fee = min(_round_amount(float(payment.base_amount or 0) * .10, currency=payment.currency), float(payment.community_operation_fee_amount or 0))
    normalized_breakdown = {
        "platform_operation_fee": {"rate": 10.0, "amount": operating_fee},
        "community_contribution": {"amount": float(payment.community_operation_fee_amount or 0) - operating_fee},
        "duration_hours": float(duration_hours),
        "duration_days": int(duration_days),
        "expected_participants": int(expected_participants),
        "level_discount": {
            "rate": float(level_discount_raw.get("rate", payment.level_discount_rate)),
            **_breakdown_rate_fields(level_discount_raw, payment.level_discount_rate),
            "amount": float(level_discount_raw.get("amount", -(float(payment.level_discount_amount or 0)))),
            "label": level_discount_raw.get("label"),
            "status": level_discount_raw.get("status"),
        },
        "risk_surcharge": {
            "rate": float(risk_surcharge_raw.get("rate", payment.risk_surcharge_rate)),
            **_breakdown_rate_fields(risk_surcharge_raw, payment.risk_surcharge_rate),
            "amount": float(risk_surcharge_raw.get("amount", payment.risk_surcharge_amount)),
            "label": risk_surcharge_raw.get("label"),
            "status": risk_surcharge_raw.get("status"),
        },
        "community_operation_fee": {
            "rate": float(community_fee_raw.get("rate", payment.community_operation_fee_rate)),
            **_breakdown_rate_fields(community_fee_raw, payment.community_operation_fee_rate),
            "amount": float(community_fee_raw.get("amount", payment.community_operation_fee_amount)),
            "label": community_fee_raw.get("label"),
            "status": community_fee_raw.get("status"),
        },
        "expected_credit": {
            "rate": expected_credit_raw.get("rate"),
            **_breakdown_rate_fields(expected_credit_raw),
            "amount": float(expected_credit_raw.get("amount", -(float(payment.expected_credit_amount or 0)))),
            "label": expected_credit_raw.get("label", "위험 점수에 따른 할인"),
            "status": expected_credit_raw.get("status", "NOT_APPLIED"),
        },
        "risk_reduction_discount": {
            "rate": risk_reduction_discount_raw.get("rate"),
            **_breakdown_rate_fields(risk_reduction_discount_raw),
            "amount": float(risk_reduction_discount_raw.get("amount", -(float(payment.expected_credit_amount or 0)))),
            "label": risk_reduction_discount_raw.get("label", "위험 점수에 따른 할인"),
            "status": risk_reduction_discount_raw.get("status", expected_credit_raw.get("status", "NOT_APPLIED")),
        },
        "risk_reduction": raw_breakdown.get("risk_reduction") if isinstance(raw_breakdown.get("risk_reduction"), dict) else None,
        "deposit": {
            "rate": deposit_raw.get("rate"),
            **_breakdown_rate_fields(deposit_raw),
            "amount": float(deposit_raw.get("amount", payment.deposit_amount)),
            "label": deposit_raw.get("label"),
            "status": deposit_raw.get("status", "NOT_APPLIED"),
        },
        "final_amount": float(raw_breakdown.get("final_amount", payment.final_amount)),
    }

    quote = {
        "base_amount": float(payment.base_amount),
        "level_discount_rate": float(payment.level_discount_rate),
        "level_discount_rate_ratio": _rate_ratio(payment.level_discount_rate),
        "level_discount_rate_label": _rate_label(payment.level_discount_rate),
        "level_discount_amount": float(payment.level_discount_amount),
        "risk_surcharge_rate": float(payment.risk_surcharge_rate),
        "risk_surcharge_rate_ratio": _rate_ratio(payment.risk_surcharge_rate),
        "risk_surcharge_rate_label": _rate_label(payment.risk_surcharge_rate),
        "risk_surcharge_amount": float(payment.risk_surcharge_amount),
        "risk_reduction_discount_amount": float(payment.expected_credit_amount),
        "community_operation_fee_rate": float(payment.community_operation_fee_rate),
        "community_operation_fee_rate_ratio": _rate_ratio(payment.community_operation_fee_rate),
        "community_operation_fee_rate_label": _rate_label(payment.community_operation_fee_rate),
        "community_operation_fee_amount": float(payment.community_operation_fee_amount),
        "expected_credit_amount": float(payment.expected_credit_amount),
        "deposit_amount": float(payment.deposit_amount),
        "final_amount": float(payment.final_amount),
        "currency": payment.currency,
        "risk_label": normalized_breakdown["risk_surcharge"].get("label"),
        "note": "외부 결제 연동 전까지는 러프 금액 산정과 서명/약관 저장까지 진행됩니다.",
        "refund_policy_summary": "환불/취소 금액은 시작 24시간 전 전액 환불, 시작 24시간 이내 또는 시작 후 환불 불가 정책 기준으로 계산됩니다.",
        "breakdown": normalized_breakdown,
    }
    quote = _localize_payment_quote(quote, locale)

    return EventPaymentResponse(
        id=payment.id,
        event_id=payment.event_id,
        event_participant_id=payment.event_participant_id,
        user_id=payment.user_id,
        payment_reference=payment.payment_reference,
        status=payment.status,
        current_step=payment.current_step,
        currency=payment.currency,
        quote=quote,
        self_assessment_credit_opt_in=payment.self_assessment_credit_opt_in,
        peer_verification_credit_opt_in=payment.peer_verification_credit_opt_in,
        operation_checks=payment.operation_checks or [],
        agreed_term_ids=payment.agreed_term_ids or [],
        signature_file_key=payment.signature_file_key,
        external_payment_code=payment.external_payment_code,
        external_payment_guide=EXTERNAL_PAYMENT_GUIDE if payment.status != "COMPLETED" else None,
        external_payment_todo=EXTERNAL_PAYMENT_GUIDE if payment.status != "COMPLETED" else None,
        completed_at=payment.updated_at if payment.status == "COMPLETED" else None,
        event_summary=build_event_payment_summary(event, space),
        created_at=payment.created_at,
        updated_at=payment.updated_at,
    )


def validate_payment_step(step: str | None) -> None:
    if step and step not in {
        "payment_review",
        "operation_checklist",
        "breakdown_review",
        "covenant_signature",
        "external_payment",
        "payment_detail",
    }:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_PAYMENT_STEP",
                "content": "current_step은 payment_review, operation_checklist, breakdown_review, covenant_signature, external_payment, payment_detail 중 하나여야 합니다.",
            },
        )


async def validate_and_normalize_operation_checks(db: AsyncSession, operation_checks: List[dict] | None) -> List[dict] | None:
    if operation_checks is None:
        return None
    term_rows = await get_active_terms(db, EVENT_PAYMENT_TERM_TYPE)
    term_map = {term.id: term for term in term_rows if term.category == "OPERATION_CHECKLIST"}
    invalid_term_ids = [item["term_id"] for item in operation_checks if item["term_id"] not in term_map]
    if invalid_term_ids:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_OPERATION_TERM_IDS", "content": f"유효하지 않은 운영 준비 점검 term_id가 포함되어 있습니다: {invalid_term_ids}"},
        )
    return [
        {
            "term_id": item["term_id"],
            "term_key": term_map[item["term_id"]].term_key,
            "title": term_map[item["term_id"]].title,
            "checked": item["checked"],
        }
        for item in operation_checks
    ]


async def validate_covenant_term_ids(db: AsyncSession, agreed_term_ids: List[int] | None) -> None:
    if agreed_term_ids is None:
        return
    term_rows = await get_active_terms(db, EVENT_PAYMENT_TERM_TYPE)
    covenant_term_ids = {term.id for term in term_rows if term.category == "EVENT_COVENANT"}
    invalid_term_ids = [term_id for term_id in agreed_term_ids if term_id not in covenant_term_ids]
    if invalid_term_ids:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_COVENANT_TERM_IDS", "content": f"유효하지 않은 약속/서약 term_id가 포함되어 있습니다: {invalid_term_ids}"},
        )


def validate_payment_submission(payment: EventPayment) -> None:
    if not payment.signature_file_key:
        raise HTTPException(
            status_code=422,
            detail={"code": "SIGNATURE_REQUIRED", "content": "외부 결제 단계로 넘어가기 전에 서명이미지를 먼저 저장해야 합니다."},
        )
