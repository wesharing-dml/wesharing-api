import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.routes import deliberations as routes


def case(status="REQUESTED"):
    return SimpleNamespace(id=1357, event_id=1556, proposer_id=47, status=status)


class DeliberationPeerAccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_assigned_peer_can_read_pending_and_final_details(self):
        event = SimpleNamespace(space=SimpleNamespace(owner_id="u_46"))
        for status in (
            "REQUESTED",
            "IN_REVIEW",
            "PROVIDER_DECISION_PENDING",
            "PROPOSER_CONDITION_PENDING",
            "REWORK_REQUIRED",
            "COMPLETED",
            "REJECTED",
            "CANCELLED",
        ):
            with (
                self.subTest(status=status),
                patch.object(routes, "_get_my_peer_opinion", new=AsyncMock(return_value=SimpleNamespace(status="DRAFT"))) as lookup,
            ):
                self.assertTrue(await routes._can_access_general_deliberation(None, deliberation=case(status), user_id=51, event=event))
                lookup.assert_awaited_once_with(None, 1357, 51)

    async def test_unassigned_user_cannot_read_pending_or_final_details(self):
        event = SimpleNamespace(space=SimpleNamespace(owner_id="u_46"))
        for status in ("REQUESTED", "COMPLETED"):
            with self.subTest(status=status), patch.object(routes, "_get_my_peer_opinion", new=AsyncMock(return_value=None)):
                self.assertFalse(await routes._can_access_general_deliberation(None, deliberation=case(status), user_id=52, event=event))

    async def test_owner_and_proposer_still_have_access(self):
        event = SimpleNamespace(space=SimpleNamespace(owner_id="u_46"))
        with patch.object(routes, "_get_my_peer_opinion", new=AsyncMock()) as lookup:
            for user in (46, 47):
                self.assertTrue(await routes._can_access_general_deliberation(None, deliberation=case(), user_id=user, event=event))
            lookup.assert_not_awaited()

    async def test_one_of_two_opinions_does_not_notify_proposer(self):
        deliberation = case()
        deliberation.deadline_at = datetime.now(timezone.utc) + timedelta(hours=24)
        opinions = [
            SimpleNamespace(status="SUBMITTED", submitted_payload={"concerns": "인원"}),
            SimpleNamespace(status="DRAFT", submitted_payload=None),
        ]
        session = SimpleNamespace(
            execute=AsyncMock(
                side_effect=[SimpleNamespace(scalar_one=lambda: deliberation), SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: opinions))]
            )
        )
        with (
            patch.object(routes, "enqueue_push_notification", new=AsyncMock()) as notify,
            patch.object(routes.api_and_d_client, "summarize_deliberation_ecs", new=AsyncMock()) as external,
        ):
            ready, meta = await routes._finalize_peer_summaries_if_ready(session, deliberation=deliberation, trigger_user_id=46)
            self.assertFalse(ready)
            self.assertEqual(meta["submitted_count"], 1)
            self.assertEqual(meta["total_required"], 2)
            notify.assert_not_awaited()
            external.assert_not_awaited()
