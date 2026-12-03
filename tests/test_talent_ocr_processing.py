"""Synthetic OCR processing tests. Explicit disposable local PostgreSQL only."""
import asyncio
import importlib.util
import json
import os
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import app.main  # register all ORM relationships
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.models import Base
from app.models.users import User
from app.models.talent_verifications import TalentVerificationRequest
from app.models.push_notifications import PushNotification
from app.services import talent_ocr_processing_service as service
from app.services import talent_verification_ocr_service as ocr
from app.services.space_verification_ocr_service import vision_technical_error

PRIVATE = "synthetic-private-document-key@example.invalid"
URL = os.getenv("TALENT_OCR_TEST_DATABASE_URL")


def technical(status=503):
    return {"status": "TECHNICAL_ERROR", "technical_error": vision_technical_error(status, "HTTPStatusError")}


def row():
    return SimpleNamespace(id=1, requester_user_id=1, verification_type="OFFICIAL", status="REQUESTED",
        talent_id=None, user_talent_id=None, talent_name="synthetic", talent_category=None,
        ocr_processing_state=None, ocr_next_attempt_at=None, ocr_review_result=None)


class ProcessingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = SimpleNamespace(execute=AsyncMock(return_value=Mock(first=Mock(return_value=None))), get=AsyncMock(return_value=None))
        self.send = self.enterContext(patch.object(service, "enqueue_push_notification", AsyncMock()))
        self.review = self.enterContext(patch.object(service, "review_official_talent_verification_documents", AsyncMock()))

    async def attempt(self, item, result):
        self.review.return_value = result
        await service.process_attempt(self.db, item, files=[{"body": b"synthetic"}])

    async def test_finite_backoff_and_notices_are_not_repeated(self):
        item = row(); instant = datetime(2026, 10, 22)
        with patch.object(service, "now", return_value=instant):
            await self.attempt(item, technical())
            self.assertEqual(item.ocr_next_attempt_at, instant + timedelta(minutes=1))
            await self.attempt(item, technical(429))
            self.assertEqual(item.ocr_next_attempt_at, instant + timedelta(minutes=5))
            await self.attempt(item, technical())
        self.assertEqual((item.status, item.ocr_next_attempt_at), ("OCR_FAILED", None))
        self.assertEqual(item.ocr_processing_state["attempts"], 3)
        self.assertEqual(self.send.await_count, 2)
        self.assertTrue(item.ocr_processing_state["final_failed_at"])
        await self.attempt(item, technical())
        self.assertEqual(self.review.await_count, 3)
        self.assertTrue(all(c.kwargs["action_code"] == "TALENT_VERIFICATION_PROCESSING_ISSUE" for c in self.send.await_args_list))

    async def test_backoff_and_failure_timestamp_start_after_attempt_finishes(self):
        item=row();clock=[datetime(2026,10,22)]
        async def slow(**kw):clock[0]+=timedelta(seconds=45);return technical()
        self.review.side_effect=slow
        with patch.object(service,"now",side_effect=lambda:clock[0]):
            await service.process_attempt(self.db,item,files=[{"body":b"synthetic"}])
        self.assertEqual(item.ocr_next_attempt_at,clock[0]+timedelta(minutes=1))
        self.assertEqual(item.ocr_processing_state["history"][-1]["at"],clock[0].isoformat())

    async def test_config_and_invalid_request_stop_immediately(self):
        for status in (400, 401, 403, 413):
            item = row();await self.attempt(item, technical(status))
            self.assertEqual(item.status, "OCR_FAILED")
            self.assertEqual(item.ocr_processing_state["attempts"], 1)
            self.assertIsNone(item.ocr_next_attempt_at)

    async def test_safe_metadata_drops_unknown_fields_and_private_messages(self):
        item = row();result = technical();result["technical_error"].update(message=PRIVATE, request_body=PRIVATE, error_type=PRIVATE)
        result["file_results"] = [{"filename": PRIVATE}]
        await self.attempt(item, result)
        self.assertNotIn(PRIVATE, json.dumps(item.ocr_processing_state) + json.dumps(item.ocr_review_result))
        self.assertNotIn("file_results", item.ocr_review_result)

    async def test_success_and_real_rejection_keep_existing_policy(self):
        for outcome, method in (("APPROVED", "approve_official_talent_verification_automatically"), ("REJECTED", "reject_talent_verification")):
            item = row();await self.attempt(item, technical())
            async def decision(db, verification_request):verification_request.status = outcome
            with patch.object(service, method, AsyncMock(side_effect=decision)) as decide:
                await self.attempt(item, {"status": outcome, "reasons": []})
                await self.attempt(item, {"status": outcome})
            self.assertEqual(item.status, outcome)
            self.assertIsNone(item.ocr_next_attempt_at)
            self.assertEqual(decide.await_count, 1)

    async def test_cancelled_manual_and_deleted_job_not_reprocessed(self):
        for status in ("CANCELLED", "IN_REVIEW", "APPROVED", "REJECTED", "OCR_FAILED"):
            item = row();item.status = status
            await self.attempt(item, technical())
        self.review.assert_not_awaited()

    async def test_new_submission_supersedes_without_loading_document(self):
        self.db.execute.return_value.first.return_value = (2,)
        item = row();await self.attempt(item, technical())
        self.assertEqual(item.status, "CANCELLED")
        self.review.assert_not_awaited()

    async def test_valid_document_wins_but_technical_without_valid_never_rejects(self):
        error = {"status": "REJECTED", "technical_error": technical()["technical_error"], "reasons": []}
        with patch.object(ocr.config, "TALENT_VERIFICATION_OCR_ENABLED", True):
            for results, expected in (([error], "TECHNICAL_ERROR"), ([error, {"status": "APPROVED"}], "APPROVED"), ([{"status": "REJECTED", "reasons": ["holder_name_match"]}], "REJECTED")):
                with patch.object(ocr, "_review_single_file", AsyncMock(side_effect=results)):
                    result = await ocr.review_official_talent_verification_documents(applicant=None, talent_name="synthetic", talent_category=None, files=[{}] * len(results))
                self.assertEqual(result["status"], expected)


class PublicMetadataTests(unittest.IsolatedAsyncioTestCase):
    async def test_public_metadata_distinguishes_technical_failure(self):
        from app.routes.talent_verifications import get_talent_verification_meta
        meta=await get_talent_verification_meta()
        policy=meta.official_ocr_policy
        self.assertIn("OCR_FAILED",policy["description"])
        self.assertIn("반려가 아닌",policy["description"])
        decision=policy["engine_policy"]["decision_policy"]
        self.assertEqual(decision["max_attempts"],3)
        self.assertEqual(decision["retry_delays_seconds"],[60,300])



@unittest.skipUnless(URL, "requires disposable local talent_ocr_test PostgreSQL")
class ProcessingPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = make_url(URL)
        if url.host not in {"127.0.0.1", "localhost"} or url.database != "talent_ocr_test":raise RuntimeError("Disposable local DB only")
        self.engine = create_async_engine(URL, hide_parameters=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as db:
            await db.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await db.run_sync(Base.metadata.create_all)
            await db.execute(text("TRUNCATE users CASCADE"))
        async with self.sessions() as db:
            user = User(nickname="synthetic", status="ACTIVE");db.add(user);await db.flush()
            self.item = TalentVerificationRequest(requester_user_id=user.id, talent_name="synthetic", verification_type="OFFICIAL",
                status="OCR_RETRY_PENDING", ocr_processing_state={"version": 1, "attempts": 1}, ocr_next_attempt_at=service.now()-timedelta(seconds=1), attachment_files=[{"key":"synthetic"}])
            db.add(self.item);await db.commit()
        self.enterContext(patch.object(service, "load_files", AsyncMock(return_value=[{"body":b"synthetic"}])))
        self.review = self.enterContext(patch.object(service, "review_official_talent_verification_documents", AsyncMock(return_value=technical())))

    async def asyncTearDown(self):await self.engine.dispose()

    async def test_two_workers_skip_locked_and_one_attempt_one_notice(self):
        acquired, release = asyncio.Event(), asyncio.Event()
        async def blocked(**kw):acquired.set();await release.wait();return technical()
        self.review.side_effect = blocked
        async with self.sessions() as first, self.sessions() as second:
            task = asyncio.create_task(service.process_due(first))
            try:
                await asyncio.wait_for(acquired.wait(), 5)
                self.assertEqual(await asyncio.wait_for(service.process_due(second), 5), 0)
            finally:release.set()
            self.assertEqual(await task, 1)
        async with self.sessions() as db:
            item = await db.get(TalentVerificationRequest, self.item.id)
            self.assertEqual(item.ocr_processing_state["attempts"], 2)
            notices = (await db.execute(select(PushNotification))).scalars().all()
            self.assertEqual(len(notices), 1)
        self.assertEqual(self.review.await_count, 1)

    async def test_cancel_and_manual_decision_prevent_due_retry(self):
        for status in ("CANCELLED", "IN_REVIEW", "APPROVED", "REJECTED"):
            async with self.sessions() as db:
                item = await service.lock_request(db, self.item.id);item.status = status;await db.commit()
                self.assertEqual(await service.process_due(db), 0)
        self.review.assert_not_awaited()

    async def test_new_documents_cancel_old_retry(self):
        async with self.sessions() as db:
            fresh = TalentVerificationRequest(requester_user_id=self.item.requester_user_id, talent_name="synthetic", verification_type="OFFICIAL", status="REQUESTED")
            await service.supersede_pending(db, fresh);db.add(fresh);await db.commit()
            old = await db.get(TalentVerificationRequest, self.item.id)
            self.assertEqual(old.status, "CANCELLED")
            self.assertIsNone(old.ocr_next_attempt_at)
            self.assertEqual(await service.process_due(db), 0)
        self.review.assert_not_awaited()

    async def test_cancel_waits_for_inflight_worker_then_cancels_future_retry(self):
        acquired, release = asyncio.Event(), asyncio.Event()
        async def blocked(**kw):acquired.set();await release.wait();return technical()
        self.review.side_effect = blocked
        async with self.sessions() as first, self.sessions() as second:
            worker = asyncio.create_task(service.process_due(first));await asyncio.wait_for(acquired.wait(), 5)
            cancel = asyncio.create_task(service.cancel_request(second, self.item.id, self.item.requester_user_id))
            await asyncio.sleep(0.05);self.assertFalse(cancel.done());release.set()
            await worker;await asyncio.wait_for(cancel, 5);await second.commit()
            self.assertEqual(await service.process_due(second), 0)
        self.assertEqual(self.review.await_count, 1)

    async def test_due_gate_success_and_duplicate_notice_stop(self):
        async with self.sessions() as db:
            item = await db.get(TalentVerificationRequest, self.item.id);item.ocr_next_attempt_at=service.now()+timedelta(minutes=1);await db.commit()
            self.assertEqual(await service.process_due(db), 0)
            item.ocr_next_attempt_at=service.now()-timedelta(seconds=1);await db.commit()
            self.review.return_value = {"status":"REJECTED", "reasons":["holder_name_match"]}
            self.assertEqual(await service.process_due(db), 1)
            self.assertEqual(await service.process_due(db), 0)
            item = await db.get(TalentVerificationRequest, self.item.id);self.assertEqual(item.status,"REJECTED")
            self.assertEqual(len((await db.execute(select(PushNotification))).scalars().all()),1)

    async def test_migration_upgrade_on_isolated_schema(self):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        spec=importlib.util.spec_from_file_location("ocr_migration",Path(__file__).resolve().parents[1]/"alembic/versions/20261022120000_talent_ocr_processing.py")
        migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
        async with self.engine.begin() as db:
            await db.execute(text("DROP INDEX ix_talent_verification_requests_ocr_next_attempt_at"))
            await db.execute(text("ALTER TABLE talent_verification_requests DROP COLUMN ocr_processing_state, DROP COLUMN ocr_next_attempt_at"))
            def upgrade(conn):
                with Operations.context(MigrationContext.configure(conn)):
                    migration.upgrade()
                    migration.upgrade()  # independent DEV application and future Alembic replay are safe
            await db.run_sync(upgrade)
            self.assertIsNone((await db.execute(text("SELECT ocr_processing_state FROM talent_verification_requests LIMIT 1"))).scalar())

    async def test_cancel_hides_only_unsent_technical_notice(self):
        from app.services import push_notification_service as push
        async with self.sessions() as db:
            await service.process_due(db)
            await service.cancel_request(db, self.item.id, self.item.requester_user_id)
            await db.commit()
            notices=(await db.execute(select(PushNotification))).scalars().all()
            self.assertEqual(len(notices),1);self.assertIsNotNone(notices[0].deleted_at)
            with patch.object(push.fcm_service,"send_multicast_notification") as send:
                self.assertEqual(await push.dispatch_pending_push_notifications(db),0)
                send.assert_not_called()

    async def test_push_dispatchers_skip_same_locked_notice(self):
        from app.services import push_notification_service as push
        async with self.sessions() as first, self.sessions() as second:
            await service.process_due(first)
            notices=(await first.execute(select(PushNotification).with_for_update())).scalars().all()
            self.assertEqual(len(notices),1)
            with patch.object(push.fcm_service,"send_multicast_notification") as send:
                self.assertEqual(await asyncio.wait_for(push.dispatch_pending_push_notifications(second),5),0)
                send.assert_not_called()
            await first.rollback()

    async def test_no_historical_or_unversioned_job_replayed(self):
        async with self.sessions() as db:
            item=await db.get(TalentVerificationRequest,self.item.id)
            item.ocr_processing_state=None
            await db.commit()
            self.assertEqual(await service.process_due(db),0)
            item.status="REJECTED";await db.commit()
            self.assertEqual(await service.process_due(db),0)
        self.review.assert_not_awaited()

    async def test_manual_review_waits_for_inflight_and_clears_due_work(self):
        from app.services.talent_verification_policy_service import request_talent_verification_changes
        acquired, release=asyncio.Event(),asyncio.Event()
        async def blocked(**kw):acquired.set();await release.wait();return technical()
        self.review.side_effect=blocked
        async def manual(db):
            item=await service.lock_request(db,self.item.id)
            await request_talent_verification_changes(db=db, verification_request=item)
            await db.commit()
        async with self.sessions() as first,self.sessions() as second:
            worker=asyncio.create_task(service.process_due(first));await asyncio.wait_for(acquired.wait(),5)
            edit=asyncio.create_task(manual(second));await asyncio.sleep(0.05);self.assertFalse(edit.done())
            release.set();await worker;await asyncio.wait_for(edit,5)
            self.assertEqual(await service.process_due(second),0)
            item=await second.get(TalentVerificationRequest,self.item.id)
            self.assertEqual(item.status,"IN_REVIEW");self.assertIsNone(item.ocr_next_attempt_at)
        self.assertEqual(self.review.await_count,1)

    async def test_new_submission_alias_uses_canonical_talent_id(self):
        from app.models.talents import Talent
        from app.models.user_talents import UserTalent
        from uuid import uuid4
        async with self.sessions() as db:
            talent=Talent(custom_id="synthetic-"+uuid4().hex,talent_type="talents",name="synthetic")
            db.add(talent);await db.flush()
            user_talent=UserTalent(user_id=self.item.requester_user_id,talent_id=talent.id)
            db.add(user_talent);await db.flush()
            old=await db.get(TalentVerificationRequest,self.item.id);old.talent_id=talent.id;await db.commit()
            fresh=TalentVerificationRequest(requester_user_id=old.requester_user_id,talent_id=talent.id,user_talent_id=user_talent.id,talent_name="synthetic",verification_type="OFFICIAL",status="REQUESTED")
            await service.supersede_pending(db,fresh);db.add(fresh);await db.commit()
            self.assertEqual(old.status,"CANCELLED");self.assertIsNone(old.ocr_next_attempt_at)
            self.assertEqual(await service.process_due(db),0)
        self.review.assert_not_awaited()
