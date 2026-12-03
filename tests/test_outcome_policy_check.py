import unittest
from types import SimpleNamespace

from app.services.event_policy_check_service import (
    LEGACY_OUTCOME_FAIL_REASON,
    evaluate_event_policy_checks,
    with_policy_check_display_details,
)


def assessment(approval="IMMEDIATE", participants=3):
    space = SimpleNamespace(
        memory_narrative="지역주민 커뮤니티활성화를 위한 라운지 무료대관이 가능하며 지역살아보기를 위한 체류형 숙소",
        opening_hours={"daily": "11:00-18:00"},
        operation_period_type="ALWAYS", operation_start_date=None, operation_end_date=None,
        max_capacity=30,
        space_rule_sets=[SimpleNamespace(is_active=True, deleted_at=None, admin_rules={
            "approval_method": approval, "responsibility": "운영자 공동 역할 분담",
            "max_capacity": 30, "operation_hours": "11:00-18:00",
        })],
    )
    return with_policy_check_display_details(evaluate_event_policy_checks(space, {
        "title": "병영 동네 발견하기", "categories": ["회의"],
        "purpose": "동네를 돌아다니면서 흥미로운 공간을 매핑합니다",
        "activity_date": "2026-10-05", "start_time": "12:30", "end_time": "13:30",
        "participation_mode": "초대", "expected_participants": participants,
    }))


class OutcomePolicyCheckTests(unittest.TestCase):
    def test_unmatched_wording_is_confirmation_without_forced_adjustment(self):
        result = assessment()
        item = next(i for i in result["items"] if i["sequence"] == 10)
        self.assertEqual(result["review_result"]["status"], "AUTO_PASS")
        self.assertEqual(item["status"], "WARN")
        self.assertEqual(item["status_label"], "확인 필요")
        self.assertIn("문구 비교만으로", item["reason"])
        self.assertNotIn("함께조정", item["violation_summary"]["recommended_action"])

    def test_approval_policy_and_adjustment_labels_stay_in_force(self):
        for approval, status in (("CONDITIONAL_CHECK", "LIGHT_DELIBERATION"), ("DELIBERATION_REQUIRED", "GENERAL_DELIBERATION")):
            result = assessment(approval)
            self.assertEqual(result["review_result"]["status"], status)
            item = next(i for i in result["items"] if i["sequence"] == 10)
            self.assertEqual(item["status"], "WARN")
            self.assertEqual(item["violation_summary"]["status_label"], "조정 필요")

    def test_capacity_violation_remains_fail(self):
        result = assessment(participants=60)
        self.assertEqual(next(i for i in result["items"] if i["sequence"] == 4)["status"], "FAIL")
        self.assertEqual(result["review_result"]["status"], "LIGHT_DELIBERATION")

    def test_legacy_display_normalizes_only_known_word_matching_fail(self):
        original = {
            "items": [{"sequence": 10, "status": "FAIL", "reason": LEGACY_OUTCOME_FAIL_REASON, "details": {"space_outcome": "지역 커뮤니티", "event_activity": "사진 공유"}}],
            "warn_count": 0, "fail_count": 1, "mismatch_count": 1,
            "review_result": {"status": "LIGHT_DELIBERATION"},
        }
        result = with_policy_check_display_details(original)
        self.assertEqual(result["items"][0]["status"], "WARN")
        self.assertEqual((result["warn_count"], result["fail_count"]), (1, 0))
        self.assertEqual(result["review_result"], original["review_result"])
        self.assertEqual(original["items"][0]["status"], "FAIL")
        independent = {"items": [{"sequence": 10, "status": "FAIL", "reason": "명시적 목적 제한 위반", "details": {}}]}
        self.assertEqual(with_policy_check_display_details(independent)["items"][0]["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
