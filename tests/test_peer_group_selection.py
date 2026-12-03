"""Together-adjustment peer search and submission against disposable PostgreSQL."""
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.models.event_deliberations import EventDeliberation
from app.models.events import Event
from app.models.peer_group_members import PeerGroupMember
from app.models.peer_groups import PeerGroup
from app.models.push_notifications import PushNotification
from app.models.spaces import Space
from app.routes import deliberations
from tests import test_light_review_consent as fixtures


@unittest.skipUnless(os.getenv("QR_CHECKIN_TEST_DATABASE_URL"), "requires disposable PostgreSQL")
class PeerGroupSelectionTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.LightReviewConsentTests.setUpClass.__func__)
    asyncTearDown = fixtures.LightReviewConsentTests.asyncTearDown

    async def asyncSetUp(self):
        await fixtures.LightReviewConsentTests.asyncSetUp(self)
        other_space = Space(space_id="peer-space", name="외부 공간", space_type="실내",
                            address="fixture", owner_id=f"u_{self.other.id}", status="completed",
                            amenities={}, accessibility={}, sensors={}, rating=0)
        self.db.add(other_space)
        await self.db.flush()
        self.local = PeerGroup(space_id=self.space.id, created_by_user_id=self.owner.id,
                               group_name="기존 공간 피어그룹", member_ids={})
        self.external = PeerGroup(space_id=other_space.id, created_by_user_id=self.other.id,
                                  group_name="위쉐어링 카페 피어그룹", tags=["독서"], member_ids={})
        self.inactive = PeerGroup(space_id=other_space.id, group_name="위쉐어링 비활성",
                                  status="INACTIVE", member_ids={})
        self.deleted = PeerGroup(space_id=other_space.id, group_name="위쉐어링 삭제",
                                 deleted_at=datetime.utcnow(), member_ids={})
        now = datetime.utcnow()
        self.general_event = Event(
            space_id=self.space.id, proposer_id=self.host.id, title="책 모임",
            activity_date=(now + timedelta(days=1)).date().isoformat(),
            status="need_deliberation", lifecycle_status="GENERAL_DELIBERATION_REQUIRED",
            proposal_check_status="GENERAL_DELIBERATION", expected_participants=3,
        )
        self.db.add_all([self.local, self.external, self.inactive, self.deleted, self.general_event])
        await self.db.flush()
        self.db.add_all([
            PeerGroupMember(peer_group_id=self.external.id, user_id=self.other.id, role="ADMIN"),
            PeerGroupMember(peer_group_id=self.external.id, user_id=self.visitor.id, role="MEMBER"),
        ])
        await self.db.commit()
        self.enterContext(patch.object(deliberations, "_summarize_deliberation", new_callable=AsyncMock, return_value={}))

    def headers(self, token=None):
        return {"Authorization": f"Bearer {token or self.proposer_token}"}

    async def search(self, query=None, token=None):
        return await self.client.get(
            f"/api/deliberations/events/{self.general_event.id}/peer-group-recommendations",
            params={} if query is None else {"q": query}, headers=self.headers(token),
        )

    async def submit(self, groups, token=None):
        return await self.client.post(
            "/api/deliberations", headers=self.headers(token),
            json={"event_id": self.general_event.id, "proposal_content": "검토 부탁드립니다.", "peer_group_ids": groups},
        )

    async def test_manual_search_includes_other_active_spaces_and_auto_scope_is_preserved(self):
        for query, expected in ((None, [self.local.id]), ("  ", [self.local.id]),
                                (" 위쉐어링 ", [self.external.id]), ("독서", [self.external.id]), ("%", [])):
            response = (await self.search(query)).json()
            self.assertEqual([row["id"] for row in response["items"]], expected, response)
        denied = (await self.search("위쉐어링", token=self.token)).json()
        self.assertEqual(denied["code"], "EVENT_PROPOSER_ONLY")

    async def test_external_group_submission_assigns_its_members_and_event_space_owner(self):
        results = (await self.search("위쉐어링")).json()["items"]
        response = await self.submit([results[0]["id"], results[0]["id"]])
        self.assertEqual(response.status_code, 201, response.json())
        snapshot = response.json()["peer_group_snapshot"]
        self.assertEqual(snapshot["selected_peer_group_ids"], [self.external.id])
        self.assertCountEqual(snapshot["review_target_user_ids"], [self.owner.id, self.visitor.id])
        async with self.sessions() as session:
            users = (await session.execute(select(PushNotification.user_id).where(
                PushNotification.payload["event_id"].astext == str(self.general_event.id),
                PushNotification.payload["action_code"].astext == "PEER_SUPPORT_REQUEST",
            ))).scalars().all()
        self.assertCountEqual(users, [self.owner.id, self.visitor.id])

    async def test_submission_rejects_unavailable_groups_without_creating_a_request(self):
        unavailable = [self.inactive.id, self.deleted.id, max(self.inactive.id, self.deleted.id) + 1]
        response = (await self.submit([self.external.id, *unavailable])).json()
        self.assertEqual(response["code"], "PEER_GROUP_SELECTION_FORBIDDEN")
        denied = (await self.submit([self.external.id], token=self.token)).json()
        self.assertEqual(denied["code"], "EVENT_FORBIDDEN")
        async with self.sessions() as session:
            existing = await session.scalar(select(EventDeliberation.id).where(
                EventDeliberation.event_id == self.general_event.id,
            ))
        self.assertIsNone(existing)

    async def test_empty_selection_still_uses_the_event_space_group(self):
        response = await self.submit([])
        self.assertEqual(response.status_code, 201, response.json())
        self.assertEqual(response.json()["peer_group_snapshot"]["selected_peer_group_ids"], [self.local.id])
