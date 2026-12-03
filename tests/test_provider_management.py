"""Run isolated financial/security checks with PROVIDER_TEST_DATABASE_URL.

The database must be disposable, local, and named provider_test*. No cloud DB
or external payment/S3 service is called by these tests.
"""

import asyncio
import importlib.util
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from alembic.migration import MigrationContext
from alembic.operations import Operations
import app.main  # Register all application models; no application lifespan runs.
from app.models import Base
from app.models.users import User
from app.schemas.users import UserStatus, UserProfileCreateRequest
from app.models.spaces import Space
from app.models.events import Event
from app.models.event_payments import EventPayment
from app.models.event_participants import EventParticipant
from app.models.provider_management import *
from app.schemas.providers import BusinessSubmissionRequest, AccountSubmissionRequest
from app.services import provider_management_service as s
from app.services.event_payment_service import build_event_payment_quote
from app.routes import providers

URL = os.environ.get("PROVIDER_TEST_DATABASE_URL")
ADMIN = s.AdminContext(admin_id=1, is_superadmin=True)


def migration():
    spec = importlib.util.spec_from_file_location("provider_migration", "alembic/versions/20261007180000_provider_management.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CalculationTests(unittest.TestCase):
    def test_fee_rounding_and_signup_validation(self):
        self.assertEqual(s.split_fee(1004), (Decimal(141), Decimal(100), Decimal(41)))
        self.assertEqual(s.split_fee(5), (Decimal(1), Decimal(1), Decimal(0)))
        self.assertEqual(UserProfileCreateRequest(member_type="BUSINESS").member_type, "BUSINESS")
        with self.assertRaises(ValueError):
            UserProfileCreateRequest(member_type="ADMIN")
        with self.assertRaises(HTTPException):
            s.month_window("2026-9")

    def test_free_snapshot_and_fee_response(self):
        space = SimpleNamespace(fee_policy="유료", fee_amount=1004, fee_duration=1, fee_time_unit="hours", fee_amount_unit="KRW", space_rule_sets=[])
        event = SimpleNamespace(
            activity_date="2026-09-30",
            activity_end_date=None,
            start_time="12:00",
            end_time="13:00",
            time_slots=None,
            expected_participants=1,
            risk_assess_result={"total_score": 0},
            reservation_pricing_snapshot=None,
        )
        quote = build_event_payment_quote(event, SimpleNamespace(level=1), space)
        self.assertEqual(quote["community_operation_fee_amount"], 141)
        self.assertEqual(quote["breakdown"]["platform_operation_fee"]["amount"], 100)
        self.assertEqual(quote["breakdown"]["community_contribution"]["amount"], 41)
        event.reservation_pricing_snapshot = {"is_free": True, "currency": "KRW", "pricing": {}}
        self.assertEqual(build_event_payment_quote(event, SimpleNamespace(level=1), space)["final_amount"], 0)

    def test_new_quote_reconciles_rounded_components(self):
        from app.services.event_payment_service import _pricing_fields

        space = SimpleNamespace(fee_policy="유료", fee_amount=1004, fee_duration=1, fee_time_unit="hours", fee_amount_unit="KRW", space_rule_sets=[])
        event = SimpleNamespace(
            activity_date="2026-09-30",
            activity_end_date=None,
            start_time="12:00",
            end_time="13:00",
            time_slots=None,
            expected_participants=1,
            risk_assess_result={"total_score": 0},
            reservation_pricing_snapshot={
                "is_free": False,
                "currency": "KRW",
                "pricing": _pricing_fields(space),
                "pricing_policy_version": "PROVIDER_V1",
            },
        )
        for level in (1, 2, 3):
            quote = build_event_payment_quote(event, SimpleNamespace(level=level), space)
            self.assertEqual(
                quote["final_amount"],
                quote["base_amount"]
                - quote["level_discount_amount"]
                + quote["risk_surcharge_amount"]
                + quote["community_operation_fee_amount"]
                - quote["expected_credit_amount"],
            )


class PrivacyTests(unittest.TestCase):
    def test_private_storage_and_log_redaction(self):
        from unittest.mock import MagicMock
        from app.middlewares.request_logging import _sanitize_body

        sanitized = _sanitize_body({"account_number": "1234567890", "nested": {"representative_name": "Name", "document_key": "private"}})
        self.assertEqual(sanitized, {"account_number": "***", "nested": {"representative_name": "***", "document_key": "***"}})
        storage = MagicMock()
        with patch.object(s.config, "PROVIDER_DOCUMENT_BUCKET", "private-provider-test"), patch.object(providers, "S3FileUtil", return_value=storage):
            storage.s3_client.get_public_access_block.return_value = {"PublicAccessBlockConfiguration": {}}
            with self.assertRaises(HTTPException):
                providers.provider_storage()
            storage.s3_client.get_public_access_block.return_value = {
                "PublicAccessBlockConfiguration": {
                    key: True for key in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")
                }
            }
            self.assertEqual(providers.provider_storage().bucket_name, "private-provider-test")
        with self.assertRaises(HTTPException):
            s.money("NaN")


@unittest.skipUnless(URL, "Set isolated PROVIDER_TEST_DATABASE_URL to run PostgreSQL checks")
class ProviderDatabaseTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        parsed = make_url(URL)
        if parsed.host not in ("localhost", "127.0.0.1") or not (parsed.database or "").startswith("provider_test"):
            raise RuntimeError("Only a disposable local provider_test database is allowed")
        engine = create_engine(URL.replace("postgresql+asyncpg://", "postgresql://"))
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            others = [t for t in Base.metadata.sorted_tables if t.name not in {m.__tablename__ for m in PROVIDER_TABLES}]
            Base.metadata.create_all(conn, tables=others)
            conn.execute(text("ALTER TABLE users DROP COLUMN member_type"))
            conn.execute(text("ALTER TABLE events DROP COLUMN reservation_pricing_snapshot"))
            # Paid active-rule pricing overrides a free legacy field.
            conn.execute(text("INSERT INTO users(id,status) VALUES(900,'ACTIVE')"))
            conn.execute(
                text("""INSERT INTO spaces(id,space_id,name,space_type,address,owner_id,amenities,accessibility,sensors,status,fee_policy,fee_amount,rating)
                VALUES(900,'migration-fixture','Migration','실내','Test','u_900','{}','{}','{}','completed','무료',0,0)""")
            )
            conn.exec_driver_sql("""INSERT INTO space_rule_sets(space_id,status,is_active,admin_rules)
                VALUES(900,'completed',true,'{"pricing":{"is_free":false,"base_fee_per_hour":1000}}')""")
            with Operations.context(MigrationContext.configure(conn)):
                migration().upgrade()
            cls.migration_backfill = conn.execute(
                text("SELECT legacy_paid_provider,grace_started_at FROM provider_compliance WHERE user_id=900")
            ).one()
            # The real API's read policy also queries moderation tables.
            spec = importlib.util.spec_from_file_location(
                "provider_policy_fixture", "alembic/versions/20261014180000_policy_moderation.py",
            )
            policy_migration = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(policy_migration)
            with Operations.context(MigrationContext.configure(conn)):
                policy_migration.upgrade()
        engine.dispose()

    async def asyncSetUp(self):
        self.engine = create_async_engine(URL)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.flags = patch.multiple(
            s.config,
            PROVIDER_MANAGEMENT_ENABLED=True,
            PROVIDER_ACCOUNT_ENCRYPTION_KEY=Fernet.generate_key().decode(),
            PROVIDER_RISK_SURCHARGE_RECIPIENT="PLATFORM",
        )
        self.flags.start()
        self.db = self.sessions()
        await self.db.execute(text("TRUNCATE users, spaces CASCADE"))
        self.owner = User(id=1, status=UserStatus.ACTIVE, nickname="Owner")
        self.proposer = User(id=2, status=UserStatus.ACTIVE, nickname="Proposer")
        self.other = User(id=3, status=UserStatus.ACTIVE, nickname="Other")
        self.db.add_all([self.owner, self.proposer, self.other])
        await self.db.flush()
        self.space = Space(
            id=1,
            space_id="test-space",
            name="Test space",
            space_type="실내",
            address="Test",
            owner_id="u_1",
            amenities={},
            accessibility={},
            sensors={},
            status="completed",
            fee_policy="유료",
            fee_amount=1000,
            fee_amount_unit="KRW",
            verification_status="APPROVED",
            rating=0,
            space_rule_sets=[],
        )
        self.db.add(self.space)
        await self.db.flush()
        today = datetime.now(s.KST)
        first = today.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        self.end = (first - timedelta(days=2)).astimezone(timezone.utc).replace(tzinfo=None)
        self.month = (first - timedelta(days=2)).strftime("%Y-%m")
        self.event = Event(
            id=1,
            space_id=1,
            proposer_id=2,
            title="Meeting",
            expected_participants=5,
            activity_date=self.end.replace(tzinfo=timezone.utc).astimezone(s.KST).date().isoformat(),
            activity_start_at=self.end - timedelta(hours=1),
            activity_end_at=self.end,
            reservation_pricing_snapshot=s.pricing_snapshot(self.space),
        )
        self.db.add(self.event)
        await self.db.flush()
        self.payment = EventPayment(
            id=1,
            event_id=1,
            user_id=2,
            payment_reference="provider-test",
            status="COMPLETED",
            base_amount=1000,
            level_discount_amount=100,
            community_operation_fee_amount=140,
            risk_surcharge_amount=0,
            expected_credit_amount=0,
            final_amount=1040,
            currency="KRW",
        )
        self.db.add(self.payment)
        await self.db.flush()

    async def asyncTearDown(self):
        await self.db.rollback()
        await self.db.close()
        await self.engine.dispose()
        self.flags.stop()

    async def business(self):
        payload = BusinessSubmissionRequest(
            registration_number="123-45-67890",
            company_name="Company",
            representative_name="Name",
            document_key="provider_documents/1/business.pdf",
            request_id=str(uuid.uuid4()),
        )
        result = await s.submit_business(self.db, 1, payload)
        await s.review_submission(self.db, ADMIN, ProviderBusinessSubmission, result["submission_id"], result["version"], "VERIFIED")
        return payload, result

    async def account(self):
        await self.business()
        payload = AccountSubmissionRequest(
            bank_name="Bank",
            account_number="1234567890",
            account_holder="Name",
            document_key="provider_documents/1/bank.pdf",
            request_id=str(uuid.uuid4()),
        )
        result = await s.submit_account(self.db, 1, payload)
        await s.review_submission(self.db, ADMIN, ProviderAccountSubmission, result["submission_id"], result["version"], "VERIFIED")
        return payload, result

    async def captured(self):
        return await s.record_capture(self.db, self.payment, self.event, self.space)

    async def test_migration_and_reminder_grace(self):
        self.assertTrue(self.migration_backfill[0])
        self.assertIsNotNone(self.migration_backfill[1])
        now = s.now_utc()
        compliance = ProviderCompliance(user_id=1, legacy_paid_provider=True, grace_started_at=now - timedelta(days=29))
        self.db.add(compliance)
        await self.db.flush()
        state = await s.provider_status(self.db, 1, now)
        self.assertTrue(state["show_business_registration_popup"])
        self.assertTrue(state["paid_reservations_allowed"])
        await s.dismiss_reminder(self.db, 1)
        self.assertFalse((await s.provider_status(self.db, 1, now + timedelta(days=6)))["show_business_registration_popup"])
        state = await s.provider_status(self.db, 1, now + timedelta(days=8))
        self.assertTrue(state["show_business_registration_popup"])
        self.assertFalse(state["paid_reservations_allowed"])
        req = BusinessSubmissionRequest(
            registration_number="1234567890",
            company_name="Company",
            representative_name="Name",
            document_key="provider_documents/1/a.pdf",
            request_id=str(uuid.uuid4()),
        )
        result = await s.submit_business(self.db, 1, req)
        state = await s.provider_status(self.db, 1, now + timedelta(days=8))
        self.assertTrue(state["grace_extended_for_review"])
        self.assertTrue(state["paid_reservations_allowed"])
        self.assertFalse(state["show_business_registration_popup"])
        await s.review_submission(
            self.db, ADMIN, ProviderBusinessSubmission, result["submission_id"], result["version"], "NEEDS_CHANGES", "서류 보완"
        )
        self.assertFalse((await s.provider_status(self.db, 1, now + timedelta(days=8)))["paid_reservations_allowed"])

    async def test_manual_submissions_masks_and_stale_admin(self):
        payload, result = await self.business()
        self.assertEqual((await s.submit_business(self.db, 1, payload))["submission_id"], result["submission_id"])
        with self.assertRaises(HTTPException):
            await s.review_submission(self.db, ADMIN, ProviderBusinessSubmission, result["submission_id"], result["version"], "VERIFIED")
        with self.assertRaises(HTTPException):
            s.validate_document(1, "provider_documents/3/b.pdf")
        with self.assertRaises(HTTPException):
            await s.assert_admin_scope(self.db, s.AdminContext(admin_id=2), 1)
        req = AccountSubmissionRequest(
            bank_name="Bank",
            account_number="1234567890",
            account_holder="Name",
            document_key="provider_documents/1/bank.pdf",
            request_id=str(uuid.uuid4()),
        )
        bank = await s.submit_account(self.db, 1, req)
        self.assertEqual(bank["account_number"], "****7890")
        self.assertNotIn("account_ciphertext", bank)
        raw = await self.db.get(ProviderAccountSubmission, bank["submission_id"])
        self.assertNotEqual(raw.account_ciphertext, req.account_number)
        self.assertEqual((await s.submit_account(self.db, 1, req))["submission_id"], bank["submission_id"])

    async def test_snapshot_discount_not_double_fee_and_ownership_freeze(self):
        snap = await self.captured()
        self.space.owner_id = "u_3"
        self.space.fee_amount = 9999
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.calculation["provider_amount"], 900)
        self.assertEqual(row.calculation["provider_deduction_amount"], 0)
        self.assertEqual(row.calculation["service_fee_amount"], 140)
        self.assertTrue(row.calculation["calculation_complete"])
        self.assertEqual(snap.provider_user_id, 1)
        self.assertEqual((await s.sync_month(self.db, 3, self.month)).calculation["provider_amount"], 0)
        self.assertEqual((await self.captured()).usage_amount, 900)

    async def test_cancelled_without_refund_keeps_entitlement(self):
        await self.captured()
        self.payment.status = "CANCELLED"
        await self.db.flush()
        await s.record_refund(self.db, self.payment, 0, "cancel-no-refund", {"policy": "NO_REFUND"})
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.calculation["provider_amount"], 900)

    async def test_full_refund_zero_complete_without_account(self):
        await self.captured()
        await s.record_refund(self.db, self.payment, 1040, "full-refund", {})
        self.payment.status = "CANCELLED"
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        result = await s.change_settlement(self.db, ADMIN, 1, self.month, row.version, "ZERO_COMPLETE", reason="전액 환불 완료")
        self.assertEqual(result["provider_monthly"]["status"], "ZERO_COMPLETED")
        self.assertEqual(result["provider_monthly"]["paid_amount"], 0)

    async def test_partial_refund_allocation_and_confirmation_invalidation(self):
        await self.captured()
        row = await s.sync_month(self.db, 1, self.month)
        await s.change_settlement(self.db, ADMIN, 1, self.month, row.version, "CONFIRM")
        await s.record_refund(self.db, self.payment, 200, "partial", {})
        row = await s.sync_month(self.db, 1, self.month)
        self.assertFalse(row.calculation["calculation_complete"])
        self.assertIsNone(row.confirmed_fingerprint)
        refund = (await self.db.execute(select(ProviderRefundRecord))).scalar_one()
        await s.allocate_refund(self.db, ADMIN, refund.id, 200, 0, version=refund.version)
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.calculation["provider_amount"], 700)
        self.assertTrue(row.calculation["calculation_complete"])

    async def test_legacy_pg_success_cancelled_and_demo_excluded(self):
        self.event.reservation_pricing_snapshot = None
        self.payment.status = "CANCELLED"
        self.payment.external_payment_payload = {
            "external_payment_confirm": {"response_status": 200, "response_body": {"status": "DONE"}},
            "external_payment_cancel": {"response_status": 200, "response_body": {"cancelAmount": 0}},
        }
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.calculation["provider_amount"], 900)
        self.assertFalse(row.calculation["calculation_complete"])
        snap = (await self.db.execute(select(ProviderPaymentSnapshot))).scalar_one()
        await s.resolve_payment_basis(self.db, ADMIN, snap.id, 1)
        await self.db.flush()
        self.assertTrue((await s.sync_month(self.db, 1, self.month)).calculation["calculation_complete"])
        self.payment.external_payment_payload = {"provider": "web_demo_bypass"}
        self.assertIsNone(await self.captured())

    async def test_provider_risk_after_credit_and_refund_is_added_without_fee_deduction(self):
        self.payment.risk_surcharge_amount = 50
        self.payment.expected_credit_amount = 10
        self.payment.final_amount = 1080
        with patch.object(s.config, "PROVIDER_RISK_SURCHARGE_RECIPIENT", "PROVIDER"):
            snap = await self.captured()
        self.assertEqual(snap.risk_amount, 40)
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.calculation["provider_amount"], 940)
        self.assertEqual(row.calculation["provider_deduction_amount"], 0)
        self.assertTrue(row.calculation["calculation_complete"])
        await s.record_refund(self.db, self.payment, 10, "risk-partial", {})
        refund = (await self.db.execute(select(ProviderRefundRecord))).scalar_one()
        await s.allocate_refund(self.db, ADMIN, refund.id, 0, 10, version=refund.version)
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.calculation["provider_amount"], 930)
        self.assertTrue(row.calculation["calculation_complete"])

    async def test_risk_policy_migration_preserves_assigned_and_prices(self):
        self.payment.risk_surcharge_amount = 50
        self.payment.final_amount = 1090
        with patch.object(s.config, "PROVIDER_RISK_SURCHARGE_RECIPIENT", "UNASSIGNED"):
            snap = await self.captured()
        spec = importlib.util.spec_from_file_location("risk_migration", "alembic/versions/20261008140000_provider_risk_recipient.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        def upgrade(conn):
            with Operations.context(MigrationContext.configure(conn)):
                module.upgrade()

        conn = await self.db.connection()
        await conn.run_sync(upgrade)
        await conn.run_sync(upgrade)
        await self.db.refresh(snap)
        self.assertEqual(snap.risk_recipient, "PROVIDER")
        self.assertEqual(snap.captured_amount, 1090)
        audits = (await self.db.execute(select(ProviderAuditLog))).scalars().all()
        self.assertEqual(len(audits), 1)
        self.assertIsNone(audits[0].actor_admin_id)
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.calculation["provider_amount"], 950)
        with self.assertRaises(HTTPException):
            await s.resolve_risk_recipient(self.db, ADMIN, snap.id, "PLATFORM", "다시 변경")

    async def test_risk_unassigned_blocks_confirm(self):
        self.payment.risk_surcharge_amount = 50
        self.payment.final_amount = 1090
        with patch.object(s.config, "PROVIDER_RISK_SURCHARGE_RECIPIENT", "UNASSIGNED"):
            await self.captured()
        row = await s.sync_month(self.db, 1, self.month)
        self.assertIn("RISK_RECIPIENT_UNASSIGNED", [r["code"] for r in row.calculation["block_reasons"]])
        with self.assertRaises(HTTPException):
            await s.change_settlement(self.db, ADMIN, 1, self.month, row.version, "CONFIRM")

    async def test_payout_idempotency_and_late_refund(self):
        _, bank = await self.account()
        await self.captured()
        row = await s.sync_month(self.db, 1, self.month)
        result = await s.change_settlement(self.db, ADMIN, 1, self.month, row.version, "CONFIRM")
        kwargs = dict(
            request_id=str(uuid.uuid4()),
            amount=900,
            paid_at=s.now_utc(),
            account_submission_id=bank["submission_id"],
            evidence_key="provider_payout_documents/1/transfer.pdf",
        )
        version = result["version"]
        result = await s.record_payout(self.db, ADMIN, 1, self.month, version, **kwargs)
        retry = await s.record_payout(self.db, ADMIN, 1, self.month, version, **kwargs)
        self.assertEqual(retry["provider_monthly"]["paid_amount"], 900)
        self.assertEqual(len(retry["provider_monthly"]["payouts"]), 1)
        with self.assertRaises(HTTPException):
            await s.record_payout(self.db, ADMIN, 1, self.month, result["version"], **{**kwargs, "request_id": str(uuid.uuid4()), "amount": 1})
        await s.record_refund(self.db, self.payment, 1040, "late-full", {})
        row = await s.sync_month(self.db, 1, self.month)
        view = await s.settlement_view(self.db, row)
        self.assertEqual(view["provider_monthly"]["overpaid_amount"], 900)
        self.assertEqual(view["provider_monthly"]["status"], "HELD")

    async def test_bank_change_hold_and_no_auto_release(self):
        _, bank = await self.account()
        await self.captured()
        row = await s.sync_month(self.db, 1, self.month)
        await s.change_settlement(self.db, ADMIN, 1, self.month, row.version, "HOLD", amount=100, reason="기존 분쟁")
        payload = AccountSubmissionRequest(
            bank_name="New Bank",
            account_number="9876543210",
            account_holder="Name",
            document_key="provider_documents/1/new-bank.pdf",
            expected_submission_id=bank["submission_id"],
            request_id=str(uuid.uuid4()),
        )
        new = await s.submit_account(self.db, 1, payload)
        await s.review_submission(self.db, ADMIN, ProviderAccountSubmission, new["submission_id"], new["version"], "VERIFIED")
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.hold_amount, 900)
        self.assertIn("기존 분쟁", row.hold_reason)

    async def test_booking_gate_and_provider_reservation_privacy(self):
        with self.assertRaises(HTTPException):
            await s.assert_paid_reservation_allowed(self.db, self.event, self.space)
        await self.account()
        await s.assert_paid_reservation_allowed(self.db, self.event, self.space)
        result = await providers.reservation_detail(1, user_data={"user_id": 1}, db=self.db)
        self.assertEqual(result["requester_display_name"], "Proposer")
        self.assertNotIn("signature_file_key", str(result))
        self.assertNotIn("external_payment_payload", str(result))
        with self.assertRaises(HTTPException):
            await providers.reservation_detail(1, user_data={"user_id": 3}, db=self.db)
        self.event.reservation_type = "SPACE_ONLY"
        await self.db.flush()
        meetings = await providers.created_meetings(limit=20, offset=0, user_data={"user_id": 2}, db=self.db)
        self.assertEqual(meetings["total_count"], 0)
        self.assertEqual((await providers.reservations(limit=20, offset=0, user_data={"user_id": 1}, db=self.db))["total_count"], 1)

    async def test_concurrent_payout_retry(self):
        _, bank = await self.account()
        await self.captured()
        row = await s.sync_month(self.db, 1, self.month)
        result = await s.change_settlement(self.db, ADMIN, 1, self.month, row.version, "CONFIRM")
        await self.db.commit()
        args = dict(
            request_id=str(uuid.uuid4()),
            amount=900,
            paid_at=s.now_utc(),
            account_submission_id=bank["submission_id"],
            evidence_key="provider_payout_documents/1/concurrent.pdf",
        )

        async def pay():
            async with self.sessions() as db:
                view = await s.record_payout(db, ADMIN, 1, self.month, result["version"], **args)
                await db.commit()
                return view

        views = await asyncio.gather(pay(), pay())
        self.assertEqual([v["provider_monthly"]["paid_amount"] for v in views], [900, 900])
        records = (await self.db.execute(select(ProviderPayoutRecord))).scalars().all()
        self.assertEqual(len(records), 1)

    async def test_kst_month_boundary_and_current_month_lock(self):
        first = datetime.now(s.KST).replace(day=1, hour=0, minute=30, second=0, microsecond=0)
        self.event.activity_start_at = (first - timedelta(hours=1)).astimezone(timezone.utc).replace(tzinfo=None)
        self.event.activity_end_at = first.astimezone(timezone.utc).replace(tzinfo=None)
        self.event.activity_date = (first - timedelta(hours=1)).date().isoformat()
        self.event.activity_end_date = first.date().isoformat()
        await self.db.flush()
        await self.captured()
        self.assertEqual((await s.sync_month(self.db, 1, self.month)).calculation["provider_amount"], 0)
        current = first.strftime("%Y-%m")
        row = await s.sync_month(self.db, 1, current)
        self.assertEqual(row.calculation["provider_amount"], 900)
        with self.assertRaises(HTTPException):
            await s.change_settlement(self.db, ADMIN, 1, current, row.version, "CONFIRM")

    async def test_database_evidence_immutability(self):
        await self.captured()
        await self.db.commit()
        from sqlalchemy.exc import DBAPIError

        with self.assertRaises(DBAPIError):
            async with self.db.begin_nested():
                await self.db.execute(text("UPDATE provider_payment_snapshots SET usage_amount=1 WHERE payment_id=1"))
        snapshot = (await self.db.execute(select(ProviderPaymentSnapshot))).scalar_one()
        self.assertEqual(snapshot.usage_amount, 900)

    async def test_assign_unresolved_risk_once(self):
        self.payment.risk_surcharge_amount = 50
        self.payment.final_amount = 1090
        with patch.object(s.config, "PROVIDER_RISK_SURCHARGE_RECIPIENT", "UNASSIGNED"):
            snap = await self.captured()
        await s.resolve_risk_recipient(self.db, ADMIN, snap.id, "PLATFORM", "기획 확정 정책 확인")
        row = await s.sync_month(self.db, 1, self.month)
        self.assertTrue(row.calculation["calculation_complete"])
        self.assertEqual(row.calculation["provider_amount"], 900)
        with self.assertRaises(HTTPException):
            await s.resolve_risk_recipient(self.db, ADMIN, snap.id, "PROVIDER", "다시 변경")

    async def test_http_responses_and_export_sample(self):
        await self.account()
        await self.captured()
        await self.db.commit()
        import httpx, json
        from app.routes.users import get_user_from_token
        from app.config.db import get_async_db
        from app.main import app

        async def database():
            async with self.sessions() as db:
                yield db

        app.dependency_overrides[get_user_from_token] = lambda: {"user_id": 1}
        app.dependency_overrides[get_async_db] = database
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local-test") as client:
                endpoints = [
                    "/api/providers/me/status",
                    "/api/providers/me/reservations",
                    "/api/providers/me/reservations/1",
                    f"/api/providers/me/settlements/{self.month}",
                ]
                examples = {}
                for endpoint in endpoints:
                    response = await client.get(endpoint)
                    self.assertEqual(response.status_code, 200, response.text)
                    examples[endpoint] = response.json()
                app.dependency_overrides[get_user_from_token] = lambda: {"user_id": 2}
                response = await client.get("/api/providers/me/meetings")
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["total_count"], 1)
                examples["/api/providers/me/meetings"] = response.json()
                if os.environ.get("PROVIDER_SAMPLE_OUTPUT"):
                    from pathlib import Path

                    Path(os.environ["PROVIDER_SAMPLE_OUTPUT"]).write_text(
                        json.dumps(
                            {"source": "isolated local PostgreSQL HTTP test; not dev/stage user data", "responses": examples},
                            ensure_ascii=False,
                            indent=2,
                        )
                    )
        finally:
            app.dependency_overrides.clear()

    async def test_import_does_not_duplicate_new_refund_on_legacy_payment(self):
        self.event.reservation_pricing_snapshot = None
        await s.record_capture(self.db, self.payment, self.event, self.space, historical=True)
        await s.record_refund(self.db, self.payment, 1040, "actual-cancel-id", {})
        self.payment.status = "CANCELLED"
        self.payment.external_payment_payload = {
            "external_payment_confirm": {"response_status": 200, "response_body": {"status": "DONE"}},
            "external_payment_cancel": {"response_status": 200, "response_body": {"cancelAmount": 1040}, "refund_reference": "actual-cancel-id"},
        }
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.calculation["provider_amount"], 0)
        self.assertEqual(len((await self.db.execute(select(ProviderRefundRecord))).scalars().all()), 1)

    async def test_legacy_free_missing_times_does_not_block_month(self):
        self.event.activity_start_at = self.event.activity_end_at = None
        self.payment.base_amount = self.payment.final_amount = self.payment.level_discount_amount = self.payment.community_operation_fee_amount = 0
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        self.assertTrue(row.calculation["calculation_complete"])
        self.assertEqual(row.calculation["review_required_reservations"], [])
        self.assertEqual(row.calculation["rows"], [])

    async def test_refund_import_keeps_original_provider_after_owner_change(self):
        await s.record_capture(self.db, self.payment, self.event, self.space, historical=True)
        self.space.owner_id = "u_3"
        self.event.reservation_pricing_snapshot = None
        self.payment.status = "CANCELLED"
        self.payment.external_payment_payload = {
            "external_payment_confirm": {"response_status": 200, "response_body": {"status": "DONE"}},
            "external_payment_cancel": {"response_status": 200, "response_body": {"cancelAmount": 1040}, "refund_reference": "owner-change-refund"},
        }
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.calculation["provider_amount"], 0)
        self.assertEqual(len((await self.db.execute(select(ProviderRefundRecord))).scalars().all()), 1)
        other = await s.sync_month(self.db, 3, self.month)
        self.assertEqual(other.calculation["rows"], [])
        self.assertEqual(other.calculation["review_required_reservations"], [])

    async def test_admin_and_app_keep_same_calculation_and_confirmation(self):
        from pathlib import Path
        import sys
        from app.services import settlement_evidence
        adapter_path = Path(__file__).resolve().parents[2] / "dml-admin/backend/app/provider_service.py"
        if not adapter_path.exists():
            self.skipTest("Sibling admin repository is required for adapter parity check")
        spec = importlib.util.spec_from_file_location("provider_admin_parity", adapter_path)
        adapter = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"app.settings": SimpleNamespace(settings=SimpleNamespace()), "app.settlement_evidence": settlement_evidence}):
            spec.loader.exec_module(adapter)
        await self.captured()
        row = await s.sync_month(self.db, 1, self.month)
        before = row.calculation_fingerprint
        row.confirmed_fingerprint = before
        await self.db.flush()
        admin_row = await adapter.sync_month(self.db, 1, self.month)
        self.assertEqual(admin_row["calculation_fingerprint"], before)
        self.assertEqual(admin_row["confirmed_fingerprint"], before)
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.confirmed_fingerprint, before)
        # Partial canonical timestamps are normalized identically by ORM/SQL
        # adapters; neither may invalidate the other's unchanged review state.
        event = Event(id=2, space_id=1, proposer_id=2, title="Partial time", expected_participants=1,
                      activity_date=self.event.activity_date, activity_end_at=self.end)
        payment = EventPayment(id=2, event_id=2, user_id=2, payment_reference="partial-time-parity", status="COMPLETED",
                               base_amount=1000, level_discount_amount=0, community_operation_fee_amount=0,
                               final_amount=1000, currency="KRW")
        self.db.add_all([event, payment])
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        admin_row = await adapter.sync_month(self.db, 1, self.month)
        self.assertEqual(admin_row["calculation_fingerprint"], row.calculation_fingerprint)
        self.assertEqual(admin_row["calculation"], row.calculation)

    async def test_legacy_kst_booking_times_and_immutable_original(self):
        self.event.activity_start_at = self.event.activity_end_at = None
        self.event.start_time, self.event.end_time = "10:00", "11:00"
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        snap = (await self.db.execute(select(ProviderPaymentSnapshot))).scalar_one()
        self.assertEqual(snap.usage_end_at, datetime.fromisoformat(self.event.activity_date + "T02:00:00"))
        self.assertEqual(snap.pricing_basis["reservation_evidence"]["source"], "RESERVATION_LEGACY_KST")
        self.assertIsNone(self.event.activity_end_at)
        self.assertFalse(row.calculation["calculation_complete"])
        self.assertIn("LEGACY_PROVIDER_REVIEW_REQUIRED", [r["code"] for r in row.calculation["block_reasons"]])

    async def test_missing_reservation_is_visible_and_blocks_payout_not_other_rows(self):
        await self.captured()
        event = Event(id=2, space_id=1, proposer_id=2, title="Missing evidence", expected_participants=1,
                      activity_date=self.event.activity_date, reservation_pricing_snapshot=s.pricing_snapshot(self.space))
        payment = EventPayment(id=2, event_id=2, user_id=2, payment_reference="missing-time-test", status="COMPLETED",
                               base_amount=1000, level_discount_amount=100, community_operation_fee_amount=140,
                               final_amount=1040, currency="KRW")
        self.db.add_all([event, payment])
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        view = await s.settlement_view(self.db, row)
        self.assertEqual(view["review_required_count"], 1)
        self.assertEqual(view["selected_space"]["rows"][0]["provider_amount"], 900)
        self.assertIsNone(view["provider_monthly"]["provider_amount"])
        self.assertIsNone(view["empty_message"])
        self.assertIn("RESERVATION_TIME_REQUIRED", [r["code"] for r in view["block_reasons"]])
        with self.assertRaises(HTTPException):
            await s.change_settlement(self.db, ADMIN, 1, self.month, row.version, "CONFIRM")
        review = view["review_required_reservations"][0]
        self.db.add(ProviderAuditLog(provider_user_id=1, actor_admin_id=1, action="CONFIRM_RESERVATION_TIME",
                                    record_type="event_payments", record_id=2,
                                    details={"source_fingerprint": review["source_fingerprint"], "start_at": s.utc_iso(self.end-timedelta(hours=1)),
                                             "end_at": s.utc_iso(self.end), "reason": "Verified booking", "evidence_reference": "booking:2"}))
        await self.db.flush()
        row = await s.sync_month(self.db, 1, self.month)
        self.assertEqual(row.calculation["review_required_reservations"], [])
        self.assertEqual(len(row.calculation["rows"]), 2)
        self.assertFalse(row.calculation["calculation_complete"])
        snap = (await self.db.execute(select(ProviderPaymentSnapshot).where(ProviderPaymentSnapshot.payment_id == 2))).scalar_one()
        self.assertEqual(snap.pricing_basis["reservation_evidence"]["source"], "ADMIN_RECORDED_EVIDENCE")
        await s.resolve_payment_basis(self.db, ADMIN, snap.id, 1)
        row = await s.sync_month(self.db, 1, self.month)
        self.assertTrue(row.calculation["calculation_complete"])
