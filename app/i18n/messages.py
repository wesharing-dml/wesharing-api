from __future__ import annotations

import re
from typing import Any


DEFAULT_LOCALE = "ko"
SUPPORTED_LOCALES = {"ko", "en"}


MESSAGES: dict[str, dict[str, str]] = {
    "notification.rule_change_proposal_created.title": {
        "ko": "공간 규칙 변경 제안",
        "en": "Space rule change proposal",
    },
    "notification.rule_change_proposal_created.body": {
        "ko": "운영 사례에 따른 변경 근거를 확인해주세요.",
        "en": "Please review the operating evidence supporting the proposed changes.",
    },
    "notification.space_rule_updated.title": {
        "ko": "공간 규칙 변경 완료",
        "en": "Space rules updated",
    },
    "notification.space_rule_updated.body": {
        "ko": "선택한 항목의 실제 적용 내용을 확인해주세요.",
        "en": "Please review the changes applied to the selected items.",
    },
    "notification.event_auto_approved.title": {
        "ko": "자동 허가가 승인되었습니다",
        "en": "Automatic approval has been granted",
    },
    "notification.event_auto_approved.body": {
        "ko": "{event_title} 이벤트가 자동 허가 조건에 부합하여 승인되었습니다.",
        "en": "{event_title} meets the automatic approval requirements and has been approved.",
    },
    "notification.event_payment_completed.title": {
        "ko": "결제가 완료되어 공간이 확정되었습니다",
        "en": "Payment completed and space confirmed",
    },
    "notification.event_payment_completed.body": {
        "ko": "{event_title} 결제가 완료되어 공간 이용이 확정되었습니다.",
        "en": "Payment for {event_title} is complete, and the space reservation is confirmed.",
    },
    "notification.space_usage_completed_review_ready.title": {
        "ko": "공간 사용이 완료 되었어요",
        "en": "Space use has been completed",
    },
    "notification.space_usage_completed_review_ready.body": {
        "ko": "{event_title} 리뷰가 작성되었습니다. 리뷰 검토 및 공간 사용 완료 확인을 진행해 주세요.",
        "en": "A review for {event_title} has been submitted. Please review it and confirm completion of space use.",
    },
    "notification.space_usage_completion_supplement_required.title": {
        "ko": "공간 사용 확인에 보완이 필요합니다",
        "en": "Space-use confirmation needs supplementation",
    },
    "notification.space_usage_completion_supplement_required.body": {
        "ko": "{event_title} 공간 사용 확인 결과 일부 보완이 필요합니다. 사유를 확인해 주세요.",
        "en": "Supplementation is required for the space-use confirmation of {event_title}. Please review the reason.",
    },
    "notification.space_usage_completion_additional_review_required.title": {
        "ko": "공간 사용 추가 확인이 필요합니다",
        "en": "Additional space-use review is required",
    },
    "notification.space_usage_completion_additional_review_required.body": {
        "ko": "{event_title} 공간 사용 확인에 추가 확인이 필요합니다. 사유를 확인해 주세요.",
        "en": "Additional review is required for the space-use confirmation of {event_title}. Please review the reason.",
    },
    "notification.space_usage_completion_supplement_submitted.title": {
        "ko": "공간 사용 보완이 제출되었습니다",
        "en": "Space-use supplementation has been submitted",
    },
    "notification.space_usage_completion_supplement_submitted.body": {
        "ko": "{event_title} 공간 사용 보완 자료가 제출되었습니다. 다시 확인해 주세요.",
        "en": "Supplemental space-use materials for {event_title} have been submitted. Please review them again.",
    },
    "notification.participant_checked_out.title": {
        "ko": "참여자가 체크아웃 했습니다",
        "en": "A participant has checked out",
    },
    "notification.participant_checked_out.body": {
        "ko": "{event_title} 참여자가 체크아웃했습니다.",
        "en": "A participant has checked out from {event_title}.",
    },
    "notification.peer_evidence_review_request.title": {
        "ko": "피어 확인 요청됨",
        "en": "Peer evidence review requested",
    },
    "notification.peer_evidence_review_request.body": {
        "ko": "{event_title} 증빙 패키지를 확인해 주세요.",
        "en": "Please review the evidence package for {event_title}.",
    },
    "notification.badge_earned.title": {
        "ko": "새 뱃지를 획득했습니다",
        "en": "You earned a new badge",
    },
    "notification.badge_earned.body": {
        "ko": "{badge_code} 배지를 획득했습니다. 프로필에서 확인해 보세요.",
        "en": "You earned the {badge_code} badge. Check it on your profile.",
    },
    "notification.peer_invite_accept_required.title": {
        "ko": "피어그룹 초대가 도착했습니다",
        "en": "You have been invited to a peer group",
    },
    "notification.peer_invite_accept_required.body": {
        "ko": "{group_name} 그룹에서 멤버로 초대했습니다.",
        "en": "You have been invited to join {group_name} as a member.",
    },
    "notification.peer_group_application_available.title": {
        "ko": "새 피어그룹 가입 신청",
        "en": "New peer group join request",
    },
    "notification.peer_group_application_available.body": {
        "ko": "{group_name} 그룹에 신규 가입 신청이 접수되었습니다.",
        "en": "A new join request has been submitted for {group_name}.",
    },
    "notification.peer_group_application_result.title": {
        "ko": "피어그룹 가입 신청 결과",
        "en": "Peer group join request result",
    },
    "notification.peer_group_application_result.body": {
        "ko": "가입 신청이 {decision_label}되었습니다.",
        "en": "Your peer group join request has been processed.",
    },
    "notification.peer_group_invitation_response.title": {
        "ko": "피어그룹 초대 응답",
        "en": "Peer group invitation response",
    },
    "notification.peer_group_invitation_response.body": {
        "ko": "{group_name} 초대 응답이 업데이트되었습니다.",
        "en": "The invitation response for {group_name} has been updated.",
    },
    "notification.event_checkin_host.title": {
        "ko": "이벤트가 시작되었습니다",
        "en": "The event has started",
    },
    "notification.event_checkin_host.body": {
        "ko": "{event_title} 체크인 현황을 확인해 주세요.",
        "en": "Please check the check-in status for {event_title}.",
    },
    "notification.event_checkin_required.title": {
        "ko": "이벤트가 시작되었습니다",
        "en": "The event has started",
    },
    "notification.event_checkin_required.body": {
        "ko": "{event_title} 이용 시간이 시작되었습니다. 체크인을 진행해 주세요.",
        "en": "The scheduled time for {event_title} has started. Please check in.",
    },
    "notification.event_review_required.title": {
        "ko": "이벤트가 종료되었습니다",
        "en": "The event has ended",
    },
    "notification.event_review_required.body": {
        "ko": "{event_title}이 종료되었습니다. 전체 평가를 남겨주세요!",
        "en": "{event_title} has ended. Please submit your overall review.",
    },
    "notification.proposer_space_review_required.title": {
        "ko": "공간 이용 후기를 작성해 주세요",
        "en": "Please review the space use",
    },
    "notification.proposer_space_review_required.body": {
        "ko": "{event_title}이 종료되었습니다. 공간 이용 및 활동 후기를 작성해 주세요.",
        "en": "{event_title} has ended. Please submit your space-use and activity review.",
    },
    "notification.issue_resolved.title": {
        "ko": "조치가 완료되었습니다",
        "en": "Action completed",
    },
    "notification.issue_resolved.body": {
        "ko": "[{issue_title}] 조치가 완료되었습니다. 평가를 남겨주세요.",
        "en": "Action for [{issue_title}] has been completed. Please leave your evaluation.",
    },
    "notification.issue_unresolvable.title": {
        "ko": "조치가 완료되지 않았습니다",
        "en": "Action could not be completed",
    },
    "notification.issue_unresolvable.body": {
        "ko": "[{issue_title}] 조치가 어렵습니다. 상세 사유를 확인해 주세요.",
        "en": "Action for [{issue_title}] could not be completed. Please check the details.",
    },
    "notification.issue_status_updated.title": {
        "ko": "실시간 피드백 상태가 업데이트되었습니다",
        "en": "Feedback status updated",
    },
    "notification.issue_status_updated.body": {
        "ko": "[{issue_title}] 상태가 업데이트되었습니다.",
        "en": "[{issue_title}] status changed to {status_label}.",
    },
    "notification.event_entry_notice.title": {
        "ko": "이벤트 출입 안내가 도착했습니다",
        "en": "Event entry instructions are available",
    },
    "notification.event_entry_notice.body": {
        "ko": "{event_title} 출입 안내: {notice}",
        "en": "Entry instructions for {event_title}: {notice}",
    },
    "notification.event_application_received.title": {
        "ko": "신청 접수 — 새로운 참여 신청이 들어왔어요",
        "en": "New participation request received",
    },
    "notification.event_application_received.body": {
        "ko": "{requester_name}님이 {event_title} 이벤트 참여를 {requested_count}명으로 신청했습니다.",
        "en": "{requester_name} requested to join {event_title} for {requested_count} participant(s).",
    },
    "notification.event_application_submitted.title": {
        "ko": "신청 완료 — 신청이 접수됐어요",
        "en": "Application submitted",
    },
    "notification.event_application_submitted.body": {
        "ko": "{event_title} 참여 신청이 접수되었습니다.",
        "en": "Your participation request for {event_title} has been submitted.",
    },
    "notification.event_full.title": {
        "ko": "이벤트 마감 — 정원이 모두 찼어요",
        "en": "Event is full",
    },
    "notification.event_full.body": {
        "ko": "{event_title} 이벤트가 정원 {expected_participants}명으로 마감되었습니다.",
        "en": "{event_title} has reached its capacity of {expected_participants} participant(s).",
    },
    "notification.event_cancelled.title": {
        "ko": "이벤트 취소 — 이벤트가 취소됐어요",
        "en": "Event cancelled",
    },
    "notification.event_cancelled.body": {
        "ko": "{event_title} 이벤트가 취소되었습니다.",
        "en": "{event_title} has been cancelled.",
    },
    "notification.event_space_usage_rejected.title": {
        "ko": "공간 사용이 거절되었습니다",
        "en": "Space use was declined",
    },
    "notification.event_space_usage_rejected.body": {
        "ko": "{event_title}의 공간 사용이 거절되었습니다.",
        "en": "Space use for {event_title} was declined.",
    },
    "notification.event_participation_cancelled.title": {
        "ko": "참여 취소 — 참여자가 신청을 취소했어요",
        "en": "Participation cancelled",
    },
    "notification.event_participation_cancelled.body": {
        "ko": "{event_title} 참여 신청이 취소되었습니다.",
        "en": "A participation request for {event_title} has been cancelled.",
    },
    "notification.checkout_evidence_required.title": {
        "ko": "추가 증빙 요청",
        "en": "Additional evidence requested",
    },
    "notification.checkout_evidence_required.body": {
        "ko": "{event_title} 체크아웃 사진 확인이 필요합니다. 추가 증빙을 제출해 주세요.",
        "en": "Checkout photos for {event_title} need review. Please submit additional evidence.",
    },
    "notification.feedback_received.title": {
        "ko": "새로운 피드백이 접수되었습니다",
        "en": "New feedback received",
    },
    "notification.feedback_received.body": {
        "ko": "{issue_title} 관련 피드백이 접수되었습니다. 확인이 필요합니다.",
        "en": "Feedback related to {issue_title} has been submitted and needs review.",
    },
    "notification.participant_evaluation_received.title": {
        "ko": "참가자 평가가 도착했습니다",
        "en": "Participant evaluation received",
    },
    "notification.participant_evaluation_received.body": {
        "ko": "{event_title} 참가자 평가가 도착했습니다.",
        "en": "A participant evaluation for {event_title} has arrived.",
    },
    "notification.light_review_required.title": {
        "ko": "간단 조정 검토가 필요합니다",
        "en": "Light adjustment review is required",
    },
    "notification.light_review_required.body": {
        "ko": "{event_title} 이벤트 조정안이 제출되었습니다.",
        "en": "A light adjustment proposal has been submitted for {event_title}.",
    },
    "notification.light_review_approved.title": {
        "ko": "간단 조정이 승인되었습니다",
        "en": "Light adjustment approved",
    },
    "notification.light_review_approved.body": {
        "ko": "{event_title} 이벤트가 승인되어 다음 단계로 진행할 수 있습니다.",
        "en": "{event_title} has been approved and can proceed to the next step.",
    },
    "notification.light_review_rework_required.title": {
        "ko": "간단 조정 보완이 필요합니다",
        "en": "Light adjustment needs revision",
    },
    "notification.light_review_rework_required.body": {
        "ko": "{event_title} 이벤트 조정안에 보완이 필요합니다.",
        "en": "The light adjustment proposal for {event_title} needs revision.",
    },
    "notification.peer_support_request.title": {
        "ko": "{proposer_name}님의 공간 예약 지지 요청",
        "en": "{proposer_name} requested support for a space booking",
    },
    "notification.peer_support_request.body": {
        "ko": "{event_title} 이벤트 지지 여부를 확인해 주세요.",
        "en": "Please review whether you support {event_title}.",
    },
    "notification.proposer_evidence_review_result.title": {
        "ko": "추가 증빙 요청 (피어 요청)",
        "en": "Additional evidence requested by peers",
    },
    "notification.proposer_evidence_review_result.body": {
        "ko": "피어 의견이 도착했습니다. 조정 제안서 요약과 옵션 A/B를 확인해 주세요.",
        "en": "Peer feedback has arrived. Please review the proposal summary and Options A/B.",
    },
    "notification.peer_evidence_package_submitted.title": {
        "ko": "피어 확인 (재)요청됨",
        "en": "Peer review requested again",
    },
    "notification.peer_evidence_package_submitted.body": {
        "ko": "{event_title} 추가 자료가 제출되었습니다. 다시 확인해 주세요.",
        "en": "Additional materials for {event_title} have been submitted. Please review them again.",
    },
    "notification.rule_vote_required.title": {
        "ko": "새로운 규칙 검토 안건이 도착했습니다",
        "en": "New rule review item received",
    },
    "notification.rule_vote_required.body": {
        "ko": "제안자가 {selected_option} 옵션을 선택했습니다. 결과를 확인해 주세요.",
        "en": "The proposer selected option {selected_option}. Please review the result.",
    },
    "notification.space_verification_required.title": {
        "ko": "공간 진위 여부 검증 요청",
        "en": "Space verification requested",
    },
    "notification.space_verification_required.body": {
        "ko": "24시간내에 공간 진위 여부 검증을 진행해주세요",
        "en": "Please complete the space verification within 24 hours.",
    },
    "notification.space_verification_failed.title": {
        "ko": "공간 진위 여부 검증이 되지 않았습니다",
        "en": "Space verification was not approved",
    },
    "notification.space_verification_failed.body": {
        "ko": "공간 검증 기준을 충족하지 못했습니다. 제출한 서류를 확인한 뒤 다시 요청해 주세요.",
        "en": "The space did not meet the verification requirements. Please review the submitted documents and try again.",
    },
    "notification.space_verification_approved.title": {
        "ko": "공간이 검증 완료 되었습니다.",
        "en": "Space verification completed",
    },
    "notification.space_verification_approved.body": {
        "ko": "{space_name} 공간이 검증 완료 되었습니다.",
        "en": "{space_name} has been verified.",
    },
    "notification.talent_verification_approved.title": {
        "ko": "재능이 검증 완료 되었습니다.",
        "en": "Talent verification completed",
    },
    "notification.talent_verification_approved.body": {
        "ko": "재능이 검증 완료 되었습니다.",
        "en": "Your talent has been verified.",
    },
    "notification.talent_verification_failed.title": {
        "ko": "재능 검증이 반려되었습니다.",
        "en": "Talent verification was not approved",
    },
    "notification.talent_verification_failed.body": {
        "ko": "재능 검증 기준을 충족하지 못했습니다. 제출한 서류를 확인한 뒤 다시 요청해 주세요.",
        "en": "The talent did not meet the verification requirements. Please review the submitted documents and try again.",
    },
    "notification.peer_group_member_invite_nudge.title": {
        "ko": "피어 그룹에 초대해보세요",
        "en": "Invite members to your peer group",
    },
    "notification.peer_group_member_invite_nudge.body": {
        "ko": "{space_name} 공간에 참여자가 늘고 있어요. 함께 운영할 피어 그룹을 만들어보세요.",
        "en": "Participation is growing at {space_name}. Build a peer group to operate it together.",
    },
    "notification.role_space_discovery_nudge.title": {
        "ko": "새로운 역할이 열렸어요",
        "en": "A new role is available",
    },
    "notification.role_space_discovery_nudge.body": {
        "ko": "{space_name}에서의 운영 경험을 바탕으로 새로운 공간을 발견하고 연결해보세요.",
        "en": "Use your operating experience at {space_name} to discover and connect with new spaces.",
    },
    "proof.SPACE_APPROVAL_RECEIPT.title": {
        "ko": "공간 등록 승인 완료 내역",
        "en": "Space Registration Approval Record",
    },
    "proof.SPACE_APPROVAL_RECEIPT.description": {
        "ko": "공간 등록 승인 상태와 운영 가능 상태 기록",
        "en": "Record of space registration approval status and operational availability.",
    },
    "proof.EVENT_PERMIT_RECEIPT.title": {
        "ko": "이벤트 공간 이용/활동 허가서",
        "en": "Event Space Use / Activity Permit",
    },
    "proof.EVENT_PERMIT_RECEIPT.description": {
        "ko": "이벤트 허가 방식, 이용 일시, 이용수칙 기록",
        "en": "Record of the event approval method, usage schedule, and space rules.",
    },
    "proof.PARTICIPATION_CONFIRMATION_RECEIPT.title": {
        "ko": "참여 신청 확인서",
        "en": "Participation Application Confirmation",
    },
    "proof.PARTICIPATION_CONFIRMATION_RECEIPT.description": {
        "ko": "참여 신청 완료 상태와 수칙 확인 기록",
        "en": "Record of participation application status and rule acknowledgement.",
    },
    "proof.PAYMENT_RESERVATION_RECEIPT.title": {
        "ko": "결제/환불/예약 확정 내역",
        "en": "Payment / Refund / Reservation Confirmation",
    },
    "proof.PAYMENT_RESERVATION_RECEIPT.description": {
        "ko": "결제 상태, 최종 금액, 환불 기준, 예약 확정 상태",
        "en": "Record of payment status, final amount, refund terms, and reservation confirmation.",
    },
    "proof.LIGHT_DELIBERATION_RESULT_RECEIPT.title": {
        "ko": "간단조정 결과 기록",
        "en": "Light Adjustment Result Record",
    },
    "proof.LIGHT_DELIBERATION_RESULT_RECEIPT.description": {
        "ko": "간단조정 전/후 조건, 결정 결과, 결정자 기록",
        "en": "Record of light adjustment conditions, result, and decision maker.",
    },
    "proof.GENERAL_DELIBERATION_RESULT_RECEIPT.title": {
        "ko": "함께조정 결과 기록",
        "en": "Peer Adjustment Result Record",
    },
    "proof.GENERAL_DELIBERATION_RESULT_RECEIPT.description": {
        "ko": "피어 검토 참여와 최종 조정 결정 기록",
        "en": "Record of peer review participation and the final adjustment decision.",
    },
    "proof.ATTENDANCE_COMPLETION_RECEIPT.title": {
        "ko": "체크인·체크아웃 완료 내역",
        "en": "Check-in / Check-out Completion Record",
    },
    "proof.ATTENDANCE_COMPLETION_RECEIPT.description": {
        "ko": "체크인/체크아웃 시간과 이용 완료 상태 기록",
        "en": "Record of check-in, check-out, and usage completion status.",
    },
    "proof.SPACE_REVIEW_RECEIPT.title": {
        "ko": "공간 리뷰 내역",
        "en": "Space Review Record",
    },
    "proof.SPACE_REVIEW_RECEIPT.description": {
        "ko": "공간 이용 후 공간 대상 리뷰 기록",
        "en": "Record of a review submitted for the space after use.",
    },
    "proof.EVENT_REVIEW_RECEIPT.title": {
        "ko": "이벤트 리뷰 내역",
        "en": "Event Review Record",
    },
    "proof.EVENT_ISSUE_RECEIPT.title": {"ko": "이슈·피드백 요청 및 조치 내역", "en": "Live Issue and Feedback Record"},
    "proof.EVENT_ISSUE_RECEIPT.description": {"ko": "모임 진행 중 불편 요청, 조치 내용과 요청자의 평가 기록", "en": "Record of a live issue request, actions taken and the reporter's evaluation."},
    "proof.EVENT_REVIEW_RECEIPT.description": {
        "ko": "이벤트 참여 후 이벤트 대상 리뷰 기록",
        "en": "Record of a review submitted for the event after participation.",
    },
    "proof.CONTRACT_CLOSURE_RECEIPT.title": {
        "ko": "활동/계약 종료 확인서",
        "en": "Activity / Contract Closure Confirmation",
    },
    "proof.CONTRACT_CLOSURE_RECEIPT.description": {
        "ko": "증명 패키지와 연결된 계약 종료 및 정산 상태 기록",
        "en": "Record of activity, reservation, contract closure, and settlement status.",
    },
    "did.verify_request_incomplete": {
        "ko": "발급 응답 vcType 또는 proofItem을 구성할 수 없어 검증을 건너뜁니다.",
        "en": "Verification was skipped because the issued vcType or proofItem could not be built.",
    },
    "did.source_holder_missing.revoke": {
        "ko": "source holder DID가 없어 증명 폐기를 수행할 수 없습니다.",
        "en": "Proof revocation cannot be performed because the source holder DID is missing.",
    },
    "did.space_owner_missing.ownership": {
        "ko": "공간 소유자 DID가 없어 소유증명을 발급할 수 없습니다.",
        "en": "Ownership proof cannot be issued because the space owner DID is missing.",
    },
    "did.proposer_missing.usage_proof": {
        "ko": "제안자 DID가 없어 사용증명을 발급할 수 없습니다.",
        "en": "Usage proof cannot be issued because the proposer DID is missing.",
    },
    "did.proposer_missing.contract": {
        "ko": "제안자 DID가 없어 계약을 생성할 수 없습니다.",
        "en": "The contract cannot be created because the proposer DID is missing.",
    },
    "did.proposer_missing.revoke": {
        "ko": "제안자 DID가 없어 증명 폐기를 수행할 수 없습니다.",
        "en": "Proof revocation cannot be performed because the proposer DID is missing.",
    },
    "auth.verification_code_sent": {
        "ko": "인증코드가 발송되었습니다",
        "en": "A verification code has been sent.",
    },
    "auth.email_send_failed": {
        "ko": "이메일 발송에 실패했습니다",
        "en": "Failed to send the email.",
    },
    "auth.email_already_registered": {
        "ko": "이미 가입된 이메일입니다. 로그인을 시도해주세요.",
        "en": "This email is already registered. Please try signing in.",
    },
    "auth.email_not_found": {
        "ko": "회원가입 정보가 없습니다. 회원가입을 해주시거나, 이메일을 다시 확인해주세요.",
        "en": "No account is registered for this email. Please sign up or check the email address again.",
    },
    "auth.signin_completed": {
        "ko": "로그인이 완료되었습니다.",
        "en": "Sign-in completed.",
    },
    "auth.verification_completed": {
        "ko": "인증이 완료되었습니다.",
        "en": "Verification completed.",
    },
}


NOTIFICATION_ACTION_MESSAGE_KEYS: dict[str, tuple[str, str]] = {
    "RULE_CHANGE_PROPOSAL_CREATED": (
        "notification.rule_change_proposal_created.title",
        "notification.rule_change_proposal_created.body",
    ),
    "SPACE_RULE_UPDATED": (
        "notification.space_rule_updated.title",
        "notification.space_rule_updated.body",
    ),
    "PEER_INVITE_ACCEPT_REQUIRED": (
        "notification.peer_invite_accept_required.title",
        "notification.peer_invite_accept_required.body",
    ),
    "PEER_GROUP_APPLICATION_AVAILABLE": (
        "notification.peer_group_application_available.title",
        "notification.peer_group_application_available.body",
    ),
    "PEER_GROUP_APPLICATION_RESULT": (
        "notification.peer_group_application_result.title",
        "notification.peer_group_application_result.body",
    ),
    "PEER_GROUP_INVITATION_RESPONSE": (
        "notification.peer_group_invitation_response.title",
        "notification.peer_group_invitation_response.body",
    ),
    "EVENT_AUTO_APPROVED": ("notification.event_auto_approved.title", "notification.event_auto_approved.body"),
    "EVENT_PAYMENT_COMPLETED": (
        "notification.event_payment_completed.title",
        "notification.event_payment_completed.body",
    ),
    "SPACE_USAGE_COMPLETED_REVIEW_READY": (
        "notification.space_usage_completed_review_ready.title",
        "notification.space_usage_completed_review_ready.body",
    ),
    "SPACE_USAGE_COMPLETION_SUPPLEMENT_REQUIRED": (
        "notification.space_usage_completion_supplement_required.title",
        "notification.space_usage_completion_supplement_required.body",
    ),
    "SPACE_USAGE_COMPLETION_ADDITIONAL_REVIEW_REQUIRED": (
        "notification.space_usage_completion_additional_review_required.title",
        "notification.space_usage_completion_additional_review_required.body",
    ),
    "SPACE_USAGE_COMPLETION_SUPPLEMENT_SUBMITTED": (
        "notification.space_usage_completion_supplement_submitted.title",
        "notification.space_usage_completion_supplement_submitted.body",
    ),
    "PARTICIPANT_CHECKED_OUT": (
        "notification.participant_checked_out.title",
        "notification.participant_checked_out.body",
    ),
    "PEER_EVIDENCE_REVIEW_REQUEST": (
        "notification.peer_evidence_review_request.title",
        "notification.peer_evidence_review_request.body",
    ),
    "BADGE_EARNED": ("notification.badge_earned.title", "notification.badge_earned.body"),
    "EVENT_CHECKIN_HOST": ("notification.event_checkin_host.title", "notification.event_checkin_host.body"),
    "EVENT_CHECKIN_REQUIRED": (
        "notification.event_checkin_required.title",
        "notification.event_checkin_required.body",
    ),
    "EVENT_REVIEW_REQUIRED": (
        "notification.event_review_required.title",
        "notification.event_review_required.body",
    ),
    "PROPOSER_SPACE_REVIEW_REQUIRED": (
        "notification.proposer_space_review_required.title",
        "notification.proposer_space_review_required.body",
    ),
    "EVENT_COMPLETED": ("notification.event_review_required.title", "notification.event_review_required.body"),
    "EVENT_ENTRY_NOTICE": ("notification.event_entry_notice.title", "notification.event_entry_notice.body"),
    "EVENT_CANCELLED": ("notification.event_cancelled.title", "notification.event_cancelled.body"),
    "EVENT_SPACE_USAGE_REJECTED": (
        "notification.event_space_usage_rejected.title",
        "notification.event_space_usage_rejected.body",
    ),
    "EVENT_PARTICIPATION_CANCELLED": (
        "notification.event_participation_cancelled.title",
        "notification.event_participation_cancelled.body",
    ),
    "CHECKOUT_EVIDENCE_REQUIRED": (
        "notification.checkout_evidence_required.title",
        "notification.checkout_evidence_required.body",
    ),
    "LIGHT_REVIEW_REQUIRED": ("notification.light_review_required.title", "notification.light_review_required.body"),
    "LIGHT_REVIEW_APPROVED": ("notification.light_review_approved.title", "notification.light_review_approved.body"),
    "LIGHT_REVIEW_REWORK_REQUIRED": (
        "notification.light_review_rework_required.title",
        "notification.light_review_rework_required.body",
    ),
    "PEER_SUPPORT_REQUEST": ("notification.peer_support_request.title", "notification.peer_support_request.body"),
    "PROPOSER_OPTION_SELECTION_REQUIRED": (
        "notification.proposer_evidence_review_result.title",
        "notification.proposer_evidence_review_result.body",
    ),
    "PROPOSER_EVIDENCE_REVIEW_RESULT": (
        "notification.proposer_evidence_review_result.title",
        "notification.proposer_evidence_review_result.body",
    ),
    "PEER_EVIDENCE_PACKAGE_SUBMITTED": (
        "notification.peer_evidence_package_submitted.title",
        "notification.peer_evidence_package_submitted.body",
    ),
    "RULE_VOTE_REQUIRED": ("notification.rule_vote_required.title", "notification.rule_vote_required.body"),
    "SPACE_VERIFICATION_REQUIRED": (
        "notification.space_verification_required.title",
        "notification.space_verification_required.body",
    ),
    "SPACE_VERIFICATION_FAILED": (
        "notification.space_verification_failed.title",
        "notification.space_verification_failed.body",
    ),
    "SPACE_VERIFICATION_APPROVED": (
        "notification.space_verification_approved.title",
        "notification.space_verification_approved.body",
    ),
    "TALENT_VERIFICATION_APPROVED": (
        "notification.talent_verification_approved.title",
        "notification.talent_verification_approved.body",
    ),
    "TALENT_VERIFICATION_FAILED": (
        "notification.talent_verification_failed.title",
        "notification.talent_verification_failed.body",
    ),
    "PEER_GROUP_MEMBER_INVITE_NUDGE": (
        "notification.peer_group_member_invite_nudge.title",
        "notification.peer_group_member_invite_nudge.body",
    ),
    "ROLE_SPACE_DISCOVERY_NUDGE": (
        "notification.role_space_discovery_nudge.title",
        "notification.role_space_discovery_nudge.body",
    ),
    "EVENT_APPLICATION_RECEIVED": (
        "notification.event_application_received.title",
        "notification.event_application_received.body",
    ),
    "EVENT_APPLICATION_SUBMITTED": (
        "notification.event_application_submitted.title",
        "notification.event_application_submitted.body",
    ),
    "EVENT_FULL": ("notification.event_full.title", "notification.event_full.body"),
    "FEEDBACK_RECEIVED": ("notification.feedback_received.title", "notification.feedback_received.body"),
    "PARTICIPANT_EVALUATION_RECEIVED": (
        "notification.participant_evaluation_received.title",
        "notification.participant_evaluation_received.body",
    ),
    "ISSUE_RESOLVED": ("notification.issue_resolved.title", "notification.issue_resolved.body"),
    "ISSUE_UNRESOLVABLE": ("notification.issue_unresolvable.title", "notification.issue_unresolvable.body"),
    "ISSUE_STATUS_UPDATED": (
        "notification.issue_status_updated.title",
        "notification.issue_status_updated.body",
    ),
}


NOTIFICATION_TITLE_ACTION_HINTS: dict[str, str] = {
    "신청 접수 — 새로운 참여 신청이 들어왔어요": "EVENT_APPLICATION_RECEIVED",
    "신청 완료 — 신청이 접수됐어요": "EVENT_APPLICATION_SUBMITTED",
    "이벤트 마감 — 정원이 모두 찼어요": "EVENT_FULL",
    "새로운 피드백이 접수되었습니다": "FEEDBACK_RECEIVED",
    "참가자 평가가 도착했습니다": "PARTICIPANT_EVALUATION_RECEIVED",
    "공간 이용 후기를 작성해 주세요": "PROPOSER_SPACE_REVIEW_REQUIRED",
    "피어그룹 가입 신청 결과": "PEER_GROUP_APPLICATION_RESULT",
    "피어그룹 초대 응답": "PEER_GROUP_INVITATION_RESPONSE",
    "조치가 완료되었습니다": "ISSUE_RESOLVED",
    "조치가 완료되지 않았습니다": "ISSUE_UNRESOLVABLE",
    "실시간 피드백 상태가 업데이트되었습니다": "ISSUE_STATUS_UPDATED",
}


def _first_text(*values: Any) -> str | None:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _strip_known_body_suffix(body: str, suffixes: tuple[str, ...]) -> str | None:
    text = str(body or "").strip()
    for suffix in suffixes:
        if text.endswith(suffix):
            return text[: -len(suffix)].strip()
    return None


def _notification_template_args(
    *,
    action_code: str,
    title: str | None,
    body: str | None,
    payload: dict[str, Any] | None,
    target_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data = {}
    if isinstance(target_params, dict):
        data.update(target_params)
    if isinstance(payload, dict):
        data.update(payload)
    text_body = str(body or "")
    text_title = str(title or "")

    event_title = _first_text(data.get("event_title"), data.get("title"))
    if event_title is None:
        event_title = _strip_known_body_suffix(
            text_body,
            (
                " 이벤트가 자동 허가 조건에 부합하여 승인되었습니다.",
                " 결제가 완료되어 공간 이용이 확정되었습니다.",
                " 리뷰가 작성되었습니다. 리뷰 검토 및 공간 사용 완료 확인을 진행해 주세요.",
                " 참여자가 체크아웃했습니다.",
                " 증빙 패키지를 확인해 주세요.",
                " 체크인 현황을 확인해 주세요.",
                " 이용 시간이 시작되었습니다. 체크인을 진행해 주세요.",
                "이 종료되었습니다. 전체 평가를 남겨주세요!",
                "이 종료되었습니다. 공간 이용 및 활동 후기를 작성해 주세요.",
                " 이벤트가 취소되었습니다.",
                " 참여 신청이 접수되었습니다.",
                " 참여 신청이 취소되었습니다.",
                " 체크아웃 사진 확인이 필요합니다. 추가 증빙을 제출해 주세요.",
                " 이벤트 조정안이 제출되었습니다.",
                " 이벤트가 승인되어 다음 단계로 진행할 수 있습니다.",
                " 이벤트 조정안에 보완이 필요합니다.",
                " 추가 자료가 제출되었습니다. 다시 확인해 주세요.",
                " 참가자 평가가 도착했습니다.",
            ),
        )
    if event_title is None and " 출입 안내: " in text_body:
        event_title, notice = text_body.split(" 출입 안내: ", 1)
        data.setdefault("notice", notice)
    if event_title is not None:
        data["event_title"] = event_title

    if action_code == "EVENT_APPLICATION_RECEIVED":
        match = re.search(r"(?P<requester>.+?)님이 (?P<event>.+?) 이벤트 참여를 (?P<count>\d+)명으로 신청했습니다\.", text_body)
        if match:
            data.setdefault("requester_name", match.group("requester"))
            data.setdefault("event_title", match.group("event"))
            data.setdefault("requested_count", match.group("count"))
        else:
            match = re.search(r"(?P<requester>.+?)님이 (?P<event>.+?) 이벤트에 참여했습니다\.", text_body)
            if match:
                data.setdefault("requester_name", match.group("requester"))
                data.setdefault("event_title", match.group("event"))
                data.setdefault("requested_count", "1")
    if action_code == "EVENT_FULL":
        match = re.search(r"(?P<event>.+?) 이벤트가 정원 (?P<count>\d+)명으로 마감되었습니다\.", text_body)
        if match:
            data.setdefault("event_title", match.group("event"))
            data.setdefault("expected_participants", match.group("count"))
    if action_code == "PEER_INVITE_ACCEPT_REQUIRED":
        group_name = _first_text(data.get("group_name"))
        if group_name is None and text_body.endswith(" 그룹에서 멤버로 초대했습니다."):
            group_name = text_body[: -len(" 그룹에서 멤버로 초대했습니다.")].strip()
        data["group_name"] = group_name or "peer group"
    if action_code == "PEER_GROUP_APPLICATION_AVAILABLE":
        group_name = _first_text(data.get("group_name"))
        if group_name is None and text_body.endswith(" 그룹에 신규 가입 신청이 접수되었습니다."):
            group_name = text_body[: -len(" 그룹에 신규 가입 신청이 접수되었습니다.")].strip()
        data["group_name"] = group_name or "peer group"
    if action_code == "PEER_GROUP_APPLICATION_RESULT":
        decision_label = _first_text(data.get("decision_label"))
        if decision_label is None:
            if "승인" in text_body:
                decision_label = "승인"
            elif "반려" in text_body or "거절" in text_body:
                decision_label = "반려"
        data["decision_label"] = decision_label or "처리"
    if action_code == "PEER_GROUP_INVITATION_RESPONSE":
        group_name = _first_text(data.get("group_name"))
        decision_label = _first_text(data.get("decision_label"))
        if group_name is None:
            match = re.search(r"(?P<group>.+?) 피어그룹 초대가 (?P<decision>수락|거절|반려)되었습니다\.", text_body)
            if match:
                group_name = match.group("group")
                decision_label = decision_label or match.group("decision")
        if decision_label in {"수락", "승인"}:
            decision_label = "accepted"
        elif decision_label in {"거절", "반려"}:
            decision_label = "declined"
        data["group_name"] = group_name or "the peer group"
        data["decision_label"] = decision_label or "updated"
    if action_code == "PEER_SUPPORT_REQUEST":
        proposer_name = _first_text(data.get("proposer_name"))
        if proposer_name is None:
            suffix = "님의 공간 예약 지지 요청"
            proposer_name = text_title[: -len(suffix)] if text_title.endswith(suffix) else "A proposer"
        data["proposer_name"] = proposer_name
    if action_code == "RULE_VOTE_REQUIRED":
        data.setdefault("selected_option", _first_text(data.get("selected_option"), "A/B"))
    if action_code == "SPACE_VERIFICATION_APPROVED":
        data.setdefault("space_name", _first_text(data.get("space_name"), "The space"))
    if action_code == "BADGE_EARNED":
        data.setdefault("badge_code", _first_text(data.get("badge_code"), "badge"))
    if action_code == "EVENT_ENTRY_NOTICE":
        data.setdefault("notice", _first_text(data.get("entry_notice"), data.get("notice"), "See the event details."))
    if action_code == "FEEDBACK_RECEIVED":
        issue_title = _first_text(data.get("issue_title"), data.get("title"))
        if issue_title is None:
            match = re.search(r"^(?P<issue>.+?) 관련 피드백이 접수되었습니다\.", text_body)
            if match:
                issue_title = match.group("issue")
        data["issue_title"] = issue_title or "the issue"
    if action_code in {"ISSUE_RESOLVED", "ISSUE_UNRESOLVABLE", "ISSUE_STATUS_UPDATED"}:
        issue_title = _first_text(data.get("issue_title"), data.get("title"))
        match = re.search(r"^\[(?P<issue>.+?)\]", text_body)
        if issue_title is None and match:
            issue_title = match.group("issue")
        status_label = _first_text(data.get("status_label"))
        if status_label is None:
            status_match = re.search(r"상태가 '(.+?)'\(으\)로 변경되었습니다\.", text_body)
            if status_match:
                status_label = status_match.group(1)
        if status_label == "접수":
            status_label = "Received"
        elif status_label == "조치중":
            status_label = "In progress"
        elif status_label == "완료":
            status_label = "Completed"
        elif status_label == "조치 불가":
            status_label = "Unable to resolve"
        data["issue_title"] = issue_title or "the issue"
        data["status_label"] = status_label or "updated"
    data.setdefault("event_title", event_title or "The event")
    data.setdefault("requester_name", _first_text(data.get("requester_name"), "A user"))
    data.setdefault("requested_count", _first_text(data.get("requested_count"), data.get("participant_count"), "1"))
    data.setdefault("expected_participants", _first_text(data.get("expected_participants"), "the maximum"))
    data.setdefault("issue_title", _first_text(data.get("issue_title"), "the issue"))
    data.setdefault("space_name", _first_text(data.get("space_name"), "the space"))
    return data


def normalize_locale(locale: str | None) -> str:
    if not locale:
        return DEFAULT_LOCALE
    normalized = locale.strip().lower().replace("_", "-")
    if normalized.startswith("ko"):
        return "ko"
    if normalized.startswith("en"):
        return "en"
    return DEFAULT_LOCALE


def translate(message_key: str, locale: str | None = None, **kwargs: Any) -> str:
    normalized_locale = normalize_locale(locale)
    templates = MESSAGES.get(message_key, {})
    template = templates.get(normalized_locale) or templates.get(DEFAULT_LOCALE) or message_key
    try:
        return template.format(**kwargs)
    except Exception:
        return template


def translations(message_key: str, **kwargs: Any) -> dict[str, str]:
    return {locale: translate(message_key, locale, **kwargs) for locale in sorted(SUPPORTED_LOCALES)}


def notification_translations_for_action(
    *,
    action_code: str | None,
    title: str | None = None,
    body: str | None = None,
    payload: dict[str, Any] | None = None,
    target_params: dict[str, Any] | None = None,
) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    normalized_action = str(action_code or "").strip()
    if not normalized_action:
        normalized_action = NOTIFICATION_TITLE_ACTION_HINTS.get(str(title or "").strip(), "")
    if not normalized_action:
        normalized_title = str(title or "").strip()
        for candidate_action, candidate_keys in NOTIFICATION_ACTION_MESSAGE_KEYS.items():
            if MESSAGES.get(candidate_keys[0], {}).get("ko") == normalized_title:
                normalized_action = candidate_action
                break
    keys = NOTIFICATION_ACTION_MESSAGE_KEYS.get(normalized_action)
    if keys is None:
        return None, None
    args = _notification_template_args(
        action_code=normalized_action,
        title=title,
        body=body,
        payload=payload,
        target_params=target_params,
    )
    return translations(keys[0], **args), translations(keys[1], **args)
