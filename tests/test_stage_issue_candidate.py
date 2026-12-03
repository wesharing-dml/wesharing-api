"""STAGE issue-only candidate checks. Disposable localhost DB; no real mail/users."""

import asyncio
import json
import os
import statistics
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from app.middlewares.request_logging import RequestLoggingMiddleware
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.main  # noqa: F401
from app.config.db import DiagnosticAsyncSession
from app.models import Base
from app.models.event_participants import EventParticipant
from app.models.events import Event
from app.models.space_images import SpaceImage
from app.models.spaces import Space
from app.models.users import User
from app.routes import events as routes, spaces, users
from app.schemas.events import EventParticipationApplyRequest, EventParticipationCancelRequest
from app.schemas.users import SendVerificationEmailRequest, UserStatus
from app.services import request_diagnostics as diag

URL = os.getenv("STAGE_ISSUE_TEST_DATABASE_URL")


@unittest.skipUnless(URL, "Requires disposable local stage_issue_test PostgreSQL")
class StageIssueTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(URL)
        if url.host not in {"localhost", "127.0.0.1"} or not url.database.startswith("stage_issue_test"):
            raise RuntimeError("Only disposable local stage_issue_test databases allowed")
        engine = create_engine(URL.replace("postgresql+asyncpg://", "postgresql://"), hide_parameters=True)
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            Base.metadata.create_all(conn)
        engine.dispose()

    async def asyncSetUp(self):
        self.engine = create_async_engine(URL, hide_parameters=True)
        self.addAsyncCleanup(self.engine.dispose)
        self.sessions = async_sessionmaker(self.engine, class_=DiagnosticAsyncSession, expire_on_commit=False)
        self.db = self.sessions()
        self.addAsyncCleanup(self.db.close)
        await self.db.execute(text("TRUNCATE users,spaces CASCADE"))
        actors = [User(nickname=f"synthetic-{i}", status=UserStatus.ACTIVE) for i in range(4)]
        self.db.add_all(actors)
        await self.db.flush()
        self.owner, self.host, self.visitor, self.other = actors
        self.space = Space(
            space_id="event-fixture",
            name="event-fixture",
            space_type="실내",
            address="synthetic",
            owner_id=f"u_{self.owner.id}",
            status="draft",
            amenities={},
            accessibility={},
            sensors={},
            rating=0,
            fee_policy="무료",
        )
        self.db.add(self.space)
        await self.db.flush()
        start = datetime.utcnow() + timedelta(days=1)
        self.event = Event(
            space_id=self.space.id,
            proposer_id=self.host.id,
            activity_date=start.strftime("%Y-%m-%d"),
            activity_start_at=start,
            activity_end_at=start + timedelta(hours=1),
            title="synthetic",
            expected_participants=3,
            status="risk_completed",
            lifecycle_status="PAYMENT_COMPLETED",
            reservation_type="MEETING",
        )
        self.db.add(self.event)
        await self.db.commit()
        self.push = self.enterContext(patch.object(routes, "enqueue_push_notification", new_callable=AsyncMock))
        self.enterContext(patch.object(routes, "_enqueue_event_entry_notice_if_needed", new_callable=AsyncMock))
        self.enterContext(patch.object(routes, "_cancel_scheduled_event_entry_notice", new_callable=AsyncMock))
        self.enterContext(patch.object(routes, "evaluate_award_and_notify_badges", new_callable=AsyncMock))
        self.enterContext(patch.object(routes, "_event_to_response", return_value="joined"))
        self.enterContext(
            patch.object(
                spaces,
                "S3FileUtil",
                return_value=SimpleNamespace(generate_download_presigned_url=lambda key, **kwargs: f"https://example.invalid/{key}"),
            )
        )
        self.join_pids = []

        async def sessions():
            async with self.sessions() as session:
                self.join_pids.append((await session.execute(text("SELECT pg_backend_pid()"))).scalar_one())
                yield session

        self.enterContext(patch.object(routes, "get_async_db", sessions))

    async def join(self, user=None, count=1):
        try:
            return await routes.join_event(
                self.event.id,
                EventParticipationApplyRequest(participant_count=count, agreed_event_policy=True),
                user_data={"user_id": (user or self.visitor).id},
                db=self.db,
            )
        except HTTPException as exc:
            return exc.detail["code"]

    async def concurrent(self, first, second):
        acquired, release = asyncio.Event(), asyncio.Event()
        original = DiagnosticAsyncSession.execute

        async def gated(session, stmt, *args, **kwargs):
            result = await original(session, stmt, *args, **kwargs)
            descriptions = getattr(stmt, "column_descriptions", [])
            if descriptions and descriptions[0].get("entity") is Event and not acquired.is_set():
                acquired.set()
                await release.wait()
            return result

        async def blocked():
            while True:
                if (
                    len(self.join_pids) == 2
                    and (
                        await self.db.execute(
                            text("SELECT :first = ANY(pg_blocking_pids(:second))"), {"first": self.join_pids[0], "second": self.join_pids[1]}
                        )
                    ).scalar_one()
                ):
                    return
                await asyncio.sleep(0.01)

        tasks = []
        with patch.object(DiagnosticAsyncSession, "execute", gated):
            try:
                tasks.append(asyncio.create_task(first))
                await asyncio.wait_for(acquired.wait(), 5)
                tasks.append(asyncio.create_task(second))
                await asyncio.wait_for(blocked(), 5)
            finally:
                release.set()
                if len(tasks) < 2:
                    second.close()
                outcomes = await asyncio.wait_for(asyncio.gather(*tasks), 10)
        self.assertEqual(len(set(self.join_pids)), 2)
        return outcomes

    async def test_repeat_join(self):
        self.assertEqual(await self.join(), "joined")
        self.assertEqual(await self.join(), "ALREADY_PARTICIPANT")
        self.assertEqual((await self.db.execute(select(func.count()).select_from(EventParticipant))).scalar_one(), 1)

    async def test_concurrent_same_user(self):
        self.assertCountEqual(await self.concurrent(self.join(), self.join()), ["joined", "ALREADY_PARTICIPANT"])
        self.assertEqual(self.push.await_count, 2)

    async def test_concurrent_capacity(self):
        self.assertCountEqual(await self.concurrent(self.join(count=2), self.join(self.other, 2)), ["joined", "EVENT_PARTICIPANT_LIMIT_EXCEEDED"])
        self.assertEqual((await self.db.execute(select(func.sum(EventParticipant.participant_count)))).scalar_one(), 2)

    async def test_cancelled_rejoin_uses_same_row(self):
        self.assertEqual(await self.join(), "joined")
        row = (await self.db.execute(select(EventParticipant))).scalar_one()
        original = row.id
        await routes.cancel_my_event_participation(
            self.event.id, EventParticipationCancelRequest(cancel_reason="synthetic"), user_data={"user_id": self.visitor.id}, db=self.db
        )
        self.assertEqual(await self.join(count=2), "joined")
        await self.db.refresh(row)
        self.assertEqual((row.id, row.application_status, row.participant_count), (original, "APPLIED", 2))

    async def test_soft_deleted_collision_is_explicitly_still_unresolved(self):
        self.db.add(EventParticipant(event_id=self.event.id, user_id=self.visitor.id, application_status="CANCELLED", deleted_at=datetime.utcnow()))
        await self.db.commit()
        with self.assertRaises(IntegrityError):
            await self.join()
        await self.db.rollback()

    async def seed_spaces(self, total=6):
        coords = [{"lat": 0, "lng": 0}, {"lat": "0", "lng": "0.01"}, {"lat": "bad", "lng": 0}, None, {"lat": 0.02, "lng": 0}, {"lat": 0, "lng": 0.03}]
        infos = [{"purpose": ["미팅"]}, {"activity_purposes": ["요리"]}, {}, {"purposes": ["미팅", "요리"]}, ["legacy"], {"purpose": ["파티"]}]
        for i in range(total):
            row = Space(
                space_id=f"list-fixture-{i}",
                name=f"list-fixture-{i}",
                space_type=["실내", "야외", "옥상", "실내", "실내", "옥상·발코니"][i % 6],
                address=f"synthetic-{i}",
                owner_id=f"u_{self.owner.id}",
                status="completed",
                coordinate=coords[i % 6],
                space_infos=infos[i % 6],
                amenities={"parking": False} if i % 6 in [0, 2] else {"pet": "yes"} if i % 6 == 1 else {},
                accessibility={"note": "반려동물 동반"} if i % 6 == 5 else {},
                basic_amenities_quantity={"전원": 1} if i % 6 == 3 else {},
                sensors={},
                rating=[1, 5, 3, 4, 0, 2][i % 6],
                fee_policy="무료",
                memory_narrative="synthetic " * 100,
                created_at=datetime(2026, 1, 1) + timedelta(minutes=i),
            )
            self.db.add(row)
            await self.db.flush()
            self.db.add_all([SpaceImage(space_id=row.id, type="image", key=f"fixture/{i}/{j}.png", sort=j) for j in range(10)])
        await self.db.commit()

    async def search(self, fn=None, **params):
        async with self.sessions() as db:
            return await (fn or spaces._search_local_spaces_response)(db, **{"q": None, "limit": 100, "offset": 0, **params})

    def indexes(self, response):
        return [int(x.name.rsplit("-", 1)[1]) for x in response.items]

    async def test_list_filter_sort_distance_contract(self):
        await self.seed_spaces()
        for params, expected in [
            ({}, [5, 4, 3, 2, 1, 0]),
            ({"limit": 2, "offset": 1}, [4, 3]),
            ({"sort": "recommended"}, [1, 3, 2, 5, 0, 4]),
            ({"space_type": "rooftop"}, [5, 2]),
            ({"purpose": ["미팅"]}, [4, 3, 2, 0]),
            ({"has_parking": True}, [2, 0]),
            ({"pet_friendly": True}, [5, 1]),
            ({"has_power_outlet": True}, [3]),
            ({"q": "fixture-1"}, [1]),
            ({"latitude": 0, "longitude": 0, "distance_km": 1.5}, [1, 0]),
            ({"latitude": 0, "longitude": 0, "sort": "distance_asc"}, [0, 1, 4, 5]),
            ({"bounds": (-0.001, -0.001, 0.021, 0.011)}, [4, 1, 0]),
            ({"latitude": 0, "longitude": 0, "distance_km": 0.1, "purpose": ["미팅"]}, [4, 3, 2, 0]),
        ]:
            with self.subTest(params=params):
                self.assertEqual(self.indexes(await self.search(**params)), expected)
        empty = await self.search(q="no-match")
        self.assertEqual(empty.total_count, 0)
        self.assertIsNotNone(empty.message)
        offset = await self.search(offset=100)
        self.assertEqual((offset.total_count, offset.items, offset.message), (6, [], None))

    async def test_previous_full_response_and_loading_benchmark(self):
        await self.seed_spaces(208)
        ns = dict(spaces.__dict__)
        exec(compile(Path("/stage-baseline-space.py").read_text(), "<stage-baseline>", "exec"), ns)
        baseline = ns["_search_local_spaces_response"]
        results = {}
        metrics = {}
        for name, fn in [("before", baseline), ("after", spaces._search_local_spaces_response)]:
            wall = []
            cpu = []
            counts = []
            for _ in range(3):
                loaded = []

                def record(target, context):
                    loaded.append(type(target).__name__)

                for model in [Space, SpaceImage]:
                    event.listen(model, "load", record)
                try:
                    w = time.perf_counter()
                    c = time.process_time()
                    response = await self.search(fn, limit=5)
                    wall.append((time.perf_counter() - w) * 1000)
                    cpu.append((time.process_time() - c) * 1000)
                    counts.append({"Space": loaded.count("Space"), "SpaceImage": loaded.count("SpaceImage")})
                    results[name] = response.model_dump(mode="json")
                finally:
                    for model in [Space, SpaceImage]:
                        event.remove(model, "load", record)
            metrics[name] = {"median_ms": round(statistics.median(wall), 2), "median_cpu_ms": round(statistics.median(cpu), 2), "loaded": counts[-1]}
        self.assertEqual(results["before"], results["after"])
        self.assertEqual(metrics["before"]["loaded"]["Space"], 208)
        self.assertEqual(metrics["after"]["loaded"]["Space"], 5)
        self.assertEqual(metrics["after"]["loaded"]["SpaceImage"], 50)
        for params in [
            {"purpose": ["미팅"]},
            {"has_parking": True},
            {"sort": "recommended"},
            {"latitude": 0, "longitude": 0, "sort": "distance_asc"},
            {"bounds": (-0.01, -0.01, 0.02, 0.02)},
        ]:
            self.assertEqual((await self.search(baseline, **params)).model_dump(mode="json"), (await self.search(**params)).model_dump(mode="json"))
        print("SAFE_STAGE_SYNTHETIC_BENCHMARK " + json.dumps(metrics), flush=True)

    async def test_diagnostic_db_and_render_phases(self):
        await self.seed_spaces()
        state = diag.new_state()
        token = diag.current.set(state)
        try:
            await self.search(limit=2)
        finally:
            diag.current.reset(token)
        for name in ["db_execute", "db_driver", "space_scan", "space_filter", "space_hydrate", "space_serialize"]:
            self.assertIn(name, state["phases"])

    async def test_database_errors_and_cancellation_propagate(self):
        for exc in [TimeoutError(), asyncio.CancelledError()]:
            db = AsyncMock()
            db.execute.side_effect = exc
            with self.assertRaises(type(exc)):
                await spaces._search_local_spaces_response(db, q=None, limit=5, offset=0)


class AsyncSigninEmailTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.session = AsyncMock()
        self.session.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=SimpleNamespace()))

        async def sessions():
            yield self.session

        self.enterContext(patch.object(users, "get_async_db", sessions))
        self.enterContext(patch.object(users, "_is_stage_app_review_login", return_value=False))

    async def signin(self):
        return await users.signin(
            SendVerificationEmailRequest(request_type="SIGNIN_USER", email="synthetic@example.com"),
            locale=None,
            accept_language=None,
            db=self.session,
        )

    async def test_slow_sender_does_not_block_event_loop(self):
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()

        def sender(*args):
            loop.call_soon_threadsafe(started.set)
            release.wait(1)
            return True

        with patch.object(users.EmailUtil, "send_templated_email", side_effect=sender):
            task = asyncio.create_task(self.signin())
            try:
                await asyncio.wait_for(started.wait(), 0.5)
                self.assertFalse(task.done())
                await asyncio.wait_for(asyncio.sleep(0.01), 0.2)
            finally:
                release.set()
            self.assertTrue((await task).success)
        self.session.commit.assert_awaited_once()

    async def test_provider_failure_and_exception_contract(self):
        with patch.object(users.EmailUtil, "send_templated_email", return_value=False):
            self.assertFalse((await self.signin()).success)
        with patch.object(users.EmailUtil, "send_templated_email", side_effect=TimeoutError()):
            with self.assertRaises(HTTPException) as caught:
                await self.signin()
            self.assertEqual(caught.exception.status_code, 500)

    async def test_request_timeout_and_cancellation_propagate(self):
        loop = asyncio.get_running_loop()
        started, release, finished = asyncio.Event(), threading.Event(), threading.Event()

        def sender(*args):
            loop.call_soon_threadsafe(started.set)
            release.wait(1)
            finished.set()
            return True

        with patch.object(users.EmailUtil, "send_templated_email", side_effect=sender):
            task = asyncio.create_task(self.signin())
            try:
                await asyncio.wait_for(started.wait(), 0.5)
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(task, 0.01)
                self.assertTrue(task.cancelled())
            finally:
                release.set()
                await asyncio.to_thread(finished.wait, 1)

    async def test_signup_also_awaits_threaded_sender(self):
        self.session.execute.return_value.scalar_one_or_none.return_value = None
        with patch.object(users, "run_in_threadpool", new_callable=AsyncMock, return_value=True) as send:
            response = await users.signup(
                SendVerificationEmailRequest(request_type="SIGNUP_USER", email="synthetic@example.com"),
                locale=None,
                accept_language=None,
                db=self.session,
            )
            self.assertTrue(response.success)
            send.assert_awaited_once()
            self.assertEqual(send.call_args.args[0], users.EmailUtil.send_templated_email)
        self.session.commit.assert_awaited_once()

    async def test_stage_review_bypass_does_not_send_email(self):
        with patch.object(users, "_is_stage_app_review_login", return_value=True), patch.object(users.EmailUtil, "send_templated_email") as sender:
            self.assertTrue((await self.signin()).success)
            sender.assert_not_called()


@unittest.skipUnless(URL, "STAGE-specific transport contract")
class StageTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_id_added_without_importing_dev_cache_policy(self):
        app = FastAPI()
        app.add_middleware(RequestLoggingMiddleware)

        @app.get("/api/rule-change/proposals")
        async def endpoint():
            return JSONResponse({"ok": True}, headers={"Cache-Control": "private, max-age=4"})

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://synthetic") as client:
            response = await client.get("/api/rule-change/proposals")
        self.assertEqual(response.headers["cache-control"], "private, max-age=4")
        self.assertTrue(response.headers["x-request-id"])
