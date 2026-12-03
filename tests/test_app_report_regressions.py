import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException
import app.main  # noqa: F401 - register model relationships
from app.routes.events import list_event_participants_for_proposer


class ParticipantContactRegressionTests(unittest.IsolatedAsyncioTestCase):
    def database(self, snapshot):
        user = SimpleNamespace(nickname="fixture", user_profile=None,
            phone_number="01022223333", email=None, contact_email="current@example.invalid")
        participant = SimpleNamespace(id=1, user_id=2, user=user,
            applicant_contact_snapshot=snapshot, participant_count=1, participant_message=None,
            application_status="APPLIED", created_at=datetime(2026, 11, 30), updated_at=None)
        db = AsyncMock()
        db.execute.side_effect = [
            Mock(scalar_one_or_none=Mock(return_value=SimpleNamespace(id=3, proposer_id=4))),
            Mock(scalars=Mock(return_value=Mock(unique=Mock(return_value=Mock(all=Mock(return_value=[participant])))))),
        ]
        return db

    async def test_host_receives_snapshot_and_legacy_contact_without_losing_profile_fallback(self):
        cases = [
            ({"phone_number": "01011112222", "email": "snapshot@example.invalid"}, "01011112222", "snapshot@example.invalid"),
            ({"contact": "01099998888", "email": "legacy@example.invalid"}, "01099998888", "legacy@example.invalid"),
            ({"source": "ONSITE_QR"}, "01022223333", "current@example.invalid"),
            ({"phone_number": " ", "email": " "}, "01022223333", "current@example.invalid"),
        ]
        for snapshot, phone, email in cases:
            with self.subTest(snapshot=snapshot):
                response = await list_event_participants_for_proposer(3, False, {"user_id": 4}, self.database(snapshot))
                self.assertEqual(response.participants[0].applicant_contact, phone)
                self.assertEqual(response.participants[0].applicant_email, email)

    async def test_other_user_cannot_read_participant_contacts(self):
        db = self.database({"phone_number": "01011112222"})
        with self.assertRaises(HTTPException) as caught:
            await list_event_participants_for_proposer(3, False, {"user_id": 99}, db)
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(db.execute.await_count, 1)
