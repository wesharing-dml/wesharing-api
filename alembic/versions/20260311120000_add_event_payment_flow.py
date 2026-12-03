"""add event payment flow tables

Revision ID: 20260311120000
Revises: 20260310200000
Create Date: 2026-03-11 12:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260311120000"
down_revision: Union[str, Sequence[str], None] = "20260310200000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "bookings",
        sa.Column(
            "conditional_term_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="terms 테이블 참조용 조건부 허가 term ID 목록 (원문 스냅샷은 conditional_terms 유지)",
        ),
    )
    op.add_column(
        "contracts",
        sa.Column(
            "contract_term_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="terms 테이블 참조용 계약 term ID 목록 (계약 시점 스냅샷은 contract_terms 유지)",
        ),
    )

    op.create_table(
        "terms",
        sa.Column("term_key", sa.String(length=100), nullable=False, comment="고정 term key"),
        sa.Column("term_type", sa.String(length=50), nullable=False, comment="약관 묶음 종류 e.g. EVENT_PAYMENT"),
        sa.Column("category", sa.String(length=50), nullable=False, comment="PRICING_INFO | OPERATION_CHECKLIST | EVENT_COVENANT"),
        sa.Column("title", sa.String(length=200), nullable=False, comment="항목 제목"),
        sa.Column("content", sa.Text(), nullable=False, comment="화면에 보여줄 본문"),
        sa.Column("is_required", sa.Boolean(), server_default="true", nullable=False, comment="필수 동의/필수 체크 여부"),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False, comment="사용 여부"),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False, comment="정렬 순서"),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="표시용 메타데이터"),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("term_key"),
    )
    op.create_index("idx_terms_type_category_active", "terms", ["term_type", "category", "is_active"], unique=False)
    op.create_index("idx_terms_sort_order", "terms", ["sort_order"], unique=False)
    op.create_index(op.f("ix_terms_deleted_at"), "terms", ["deleted_at"], unique=False)

    op.create_table(
        "event_payments",
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("event_participant_id", sa.Integer(), nullable=False, comment="결제 대상 이벤트 참여자 ID"),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("payment_reference", sa.String(length=100), nullable=False, comment="결제 참조 코드"),
        sa.Column(
            "status",
            sa.String(length=50),
            server_default="DRAFT",
            nullable=False,
            comment="DRAFT | PAYMENT_CREATED | COMPLETED | FAILED | CANCELLED",
        ),
        sa.Column(
            "current_step",
            sa.String(length=50),
            server_default="payment_review",
            nullable=False,
            comment="payment_review | operation_checklist | breakdown_review | covenant_signature | external_payment | payment_detail",
        ),
        sa.Column("currency", sa.String(length=10), server_default="KRW", nullable=False, comment="통화 코드"),
        sa.Column("base_amount", sa.DECIMAL(10, 2), server_default="0", nullable=False, comment="러프 기본 금액"),
        sa.Column("level_discount_rate", sa.DECIMAL(5, 2), server_default="0", nullable=False, comment="레벨 할인율"),
        sa.Column("level_discount_amount", sa.DECIMAL(10, 2), server_default="0", nullable=False, comment="레벨 할인 금액"),
        sa.Column("risk_surcharge_rate", sa.DECIMAL(5, 2), server_default="0", nullable=False, comment="리스크 추가요율"),
        sa.Column("risk_surcharge_amount", sa.DECIMAL(10, 2), server_default="0", nullable=False, comment="리스크 추가요금"),
        sa.Column("community_operation_fee_rate", sa.DECIMAL(5, 2), server_default="14", nullable=False, comment="커뮤니티 운영비 요율"),
        sa.Column("community_operation_fee_amount", sa.DECIMAL(10, 2), server_default="0", nullable=False, comment="커뮤니티 운영비"),
        sa.Column("expected_credit_amount", sa.DECIMAL(10, 2), server_default="0", nullable=False, comment="예방 크레딧 placeholder"),
        sa.Column("deposit_amount", sa.DECIMAL(10, 2), server_default="0", nullable=False, comment="보증금 placeholder"),
        sa.Column("final_amount", sa.DECIMAL(10, 2), server_default="0", nullable=False, comment="최종 결제 예상 금액"),
        sa.Column("fee_breakdown", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="화면 표시용 결제 내역"),
        sa.Column("self_assessment_credit_opt_in", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("peer_verification_credit_opt_in", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("operation_checks", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("agreed_term_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("signature_file_key", sa.String(length=255), nullable=True, comment="서명 이미지 파일 key"),
        sa.Column("external_payment_code", sa.String(length=100), nullable=True, comment="외부 결제사 승인 코드"),
        sa.Column("external_payment_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["event_participant_id"], ["event_participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_participant_id", name="uq_event_payments_event_participant"),
    )
    op.create_index("idx_event_payments_event_user", "event_payments", ["event_id", "user_id"], unique=False)
    op.create_index("idx_event_payments_status", "event_payments", ["status"], unique=False)
    op.create_index(op.f("ix_event_payments_deleted_at"), "event_payments", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_event_payments_event_id"), "event_payments", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_payments_payment_reference"), "event_payments", ["payment_reference"], unique=True)
    op.create_index(op.f("ix_event_payments_user_id"), "event_payments", ["user_id"], unique=False)

    term_table = sa.table(
        "terms",
        sa.column("term_key", sa.String),
        sa.column("term_type", sa.String),
        sa.column("category", sa.String),
        sa.column("title", sa.String),
        sa.column("content", sa.Text),
        sa.column("is_required", sa.Boolean),
        sa.column("is_active", sa.Boolean),
        sa.column("sort_order", sa.Integer),
        sa.column("metadata_json", postgresql.JSONB),
    )
    op.bulk_insert(
        term_table,
        [
            {
                "term_key": "pricing_level_benefit",
                "term_type": "EVENT_PAYMENT",
                "category": "PRICING_INFO",
                "title": "커뮤니티 레벨 혜택",
                "content": "신뢰 기록과 커뮤니티 활동 수준을 반영해 기본 이용료에서 할인 혜택이 적용됩니다.",
                "is_required": False,
                "is_active": True,
                "sort_order": 10,
                "metadata_json": {"display": "info"},
            },
            {
                "term_key": "pricing_risk_surcharge",
                "term_type": "EVENT_PAYMENT",
                "category": "PRICING_INFO",
                "title": "리스크 추가 요금",
                "content": "이벤트 제안 내용과 공간 규칙을 참고한 러프 위험도에 따라 추가 요금이 붙을 수 있습니다.",
                "is_required": False,
                "is_active": True,
                "sort_order": 20,
                "metadata_json": {"display": "info"},
            },
            {
                "term_key": "pricing_community_fee",
                "term_type": "EVENT_PAYMENT",
                "category": "PRICING_INFO",
                "title": "커뮤니티 운영비",
                "content": "플랫폼 운영, 공간 관리, 분쟁 대응, 안전 가이드 유지에 필요한 비용이 포함됩니다.",
                "is_required": False,
                "is_active": True,
                "sort_order": 30,
                "metadata_json": {"display": "info"},
            },
            {
                "term_key": "pricing_deposit_refund_policy",
                "term_type": "EVENT_PAYMENT",
                "category": "PRICING_INFO",
                "title": "보증금 및 환불 조건",
                "content": "정책상 결제 페이지에는 보증금과 환불 조건이 함께 고지되어야 합니다. 현재는 PG/정산 정책 확정 전이라 placeholder로 운영합니다.",
                "is_required": False,
                "is_active": True,
                "sort_order": 40,
                "metadata_json": {"display": "info", "status": "TODO"},
            },
            {
                "term_key": "operation_safety_exit_fire",
                "term_type": "EVENT_PAYMENT",
                "category": "OPERATION_CHECKLIST",
                "title": "안전 수칙을 확인했습니다 (비상구/화재)",
                "content": "비상구, 소화기, 환기 및 화재 대응 경로를 확인했습니다.",
                "is_required": True,
                "is_active": True,
                "sort_order": 10,
                "metadata_json": {"group": "safety"},
            },
            {
                "term_key": "operation_noise_cleanup",
                "term_type": "EVENT_PAYMENT",
                "category": "OPERATION_CHECKLIST",
                "title": "소음 및 정리 기준을 확인했습니다",
                "content": "주변 민원 예방을 위해 소음 제한과 원상복구 기준을 지키겠습니다.",
                "is_required": True,
                "is_active": True,
                "sort_order": 20,
                "metadata_json": {"group": "operation"},
            },
            {
                "term_key": "operation_role_incident",
                "term_type": "EVENT_PAYMENT",
                "category": "OPERATION_CHECKLIST",
                "title": "운영자 역할과 사고 대응 절차를 확인했습니다",
                "content": "현장 운영 담당, 연락 체계, 사고 발생 시 보고 절차를 확인했습니다.",
                "is_required": True,
                "is_active": True,
                "sort_order": 30,
                "metadata_json": {"group": "operation"},
            },
            {
                "term_key": "covenant_platform_common",
                "term_type": "EVENT_PAYMENT",
                "category": "EVENT_COVENANT",
                "title": "플랫폼 결제 공동 약속",
                "content": "공간을 사용 전/후 더 안전하고 명확한 상태로 유지하며, 문제를 숨기지 않고 기록하고 공유합니다.",
                "is_required": True,
                "is_active": True,
                "sort_order": 10,
                "metadata_json": {"group": "covenant"},
            },
            {
                "term_key": "covenant_event_host_guest",
                "term_type": "EVENT_PAYMENT",
                "category": "EVENT_COVENANT",
                "title": "이벤트 운영 약속",
                "content": "식음 안전, 조리/운영 동선, 현장 안내, 참여자 배려를 포함한 운영 기준을 따릅니다.",
                "is_required": True,
                "is_active": True,
                "sort_order": 20,
                "metadata_json": {"group": "covenant"},
            },
            {
                "term_key": "booking_conditional_default",
                "term_type": "BOOKING_CONDITIONAL",
                "category": "DEFAULT",
                "title": "조건부 허가 기본 조건",
                "content": "조건부 승인 시 적용되는 기본 안내/준수 조건입니다. 구체 항목은 booking.conditional_terms 스냅샷과 함께 관리합니다.",
                "is_required": True,
                "is_active": True,
                "sort_order": 10,
                "metadata_json": {"status": "seed"},
            },
            {
                "term_key": "contract_standard_default",
                "term_type": "CONTRACT_STANDARD",
                "category": "DEFAULT",
                "title": "표준 계약 약관",
                "content": "표준 계약 흐름에서 사용하는 기본 약관입니다. 계약 체결 시점의 확정 문구는 contract.contract_terms 스냅샷과 함께 관리합니다.",
                "is_required": True,
                "is_active": True,
                "sort_order": 10,
                "metadata_json": {"status": "seed"},
            },
        ],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_event_payments_user_id"), table_name="event_payments")
    op.drop_index(op.f("ix_event_payments_payment_reference"), table_name="event_payments")
    op.drop_index(op.f("ix_event_payments_event_id"), table_name="event_payments")
    op.drop_index(op.f("ix_event_payments_deleted_at"), table_name="event_payments")
    op.drop_index("idx_event_payments_status", table_name="event_payments")
    op.drop_index("idx_event_payments_event_user", table_name="event_payments")
    op.drop_table("event_payments")

    op.drop_index(op.f("ix_terms_deleted_at"), table_name="terms")
    op.drop_index("idx_terms_sort_order", table_name="terms")
    op.drop_index("idx_terms_type_category_active", table_name="terms")
    op.drop_table("terms")
    op.drop_column("contracts", "contract_term_ids")
    op.drop_column("bookings", "conditional_term_ids")
