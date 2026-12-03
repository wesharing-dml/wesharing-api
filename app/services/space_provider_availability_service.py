"""Live provider availability, without deleting spaces or reservation evidence."""
from fastapi import HTTPException
from sqlalchemy import String, cast, exists, literal, not_, or_, select

from app.models.spaces import Space
from app.models.users import User
from app.models.events import Event
from app.models.event_participants import EventParticipant


def provider_available(space=Space):
    # Only canonical app-user owners are governed by account withdrawal. Do not
    # infer authority from descriptive owner_type or peer-group membership.
    return or_(
        not_(space.owner_id.startswith('u_', autoescape=True)),
        exists(select(User.id).where(literal('u_') + cast(User.id, String) == space.owner_id,
                                     User.deleted_at.is_(None))),
    )


def space_readable(viewer_id=None):
    if type(viewer_id) is not int:
        return provider_available()
    # Existing booking holders keep access to the space facts used by their
    # reservation. This exception never applies to discovery or new bookings.
    own_event = exists(select(Event.id).where(
        Event.space_id == Space.id, Event.deleted_at.is_(None),
        or_(Event.proposer_id == viewer_id, exists(select(EventParticipant.id).where(
            EventParticipant.event_id == Event.id, EventParticipant.user_id == viewer_id,
            EventParticipant.deleted_at.is_(None)))),
    ))
    return or_(provider_available(), own_event)


async def assert_new_reservation_allowed(db, space_id):
    # Retain the owner SHARE lock until booking commit. Do not add a shared
    # space lock that would need upgrading during occupancy creation.
    # A withdrawal's UPDATE either waits or wins before this check.
    owner = (await db.execute(select(Space.owner_id).where(
        Space.id == space_id, Space.deleted_at.is_(None),
    ))).scalar_one_or_none()
    if owner is None:
        raise HTTPException(404, detail={'code': 'SPACE_NOT_FOUND', 'content': '공간을 찾을 수 없습니다.'})
    if not owner.startswith('u_'):
        return
    active = (await db.execute(select(User.id).where(
        literal('u_') + cast(User.id, String) == owner, User.deleted_at.is_(None),
    ).with_for_update(read=True))).scalar_one_or_none()
    if active is None:
        raise HTTPException(409, detail={'code': 'SPACE_PROVIDER_UNAVAILABLE',
            'content': '현재 신규 예약을 받을 수 없는 공간입니다. 관리자에게 문의해 주세요.'})
