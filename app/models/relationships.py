from sqlalchemy.orm import relationship
from app.models.chats import Session
from app.models.users import User
from app.models.badges import Badge, UserBadge
from app.models.talents import Talent
from app.models.bookings import Booking
from app.models.community_pools import PoolTalentContribution
from app.models.deliberations import Deliberation
from app.models.booking_logs import BookingLog
from app.models.payments import Payment
from app.models.contracts import Contract
from app.models.opinions import Opinion
from app.models.peer_groups import PeerGroup
from app.models.spaces import Space
from app.models.events import Event
from app.models.space_calendar_entries import SpaceCalendarEntry
from app.models.event_participants import EventParticipant
from app.models.event_reviews import EventReview
from app.models.event_payments import EventPayment
from app.models.event_deliberations import EventDeliberation
from app.models.user_push_tokens import UserPushToken
from app.models.push_notifications import PushNotification
from app.models.user_term_consents import UserTermConsent  # noqa: F401
from app.models.rule_change_notification_deliveries import RuleChangeNotificationDelivery  # noqa: F401
from app.models.space_verifications import SpaceVerificationRequest, SpaceVerificationReview  # noqa: F401
from app.models.talent_verifications import TalentVerificationRequest, TalentVerificationReview  # noqa: F401

# Define relationships after all models are loaded
Session.user = relationship("User", back_populates="sessions")
User.sessions = relationship("Session", back_populates="user")
User.user_badges = relationship("UserBadge", back_populates="user")
Badge.user_badges = relationship("UserBadge", back_populates="badge")
UserBadge.user = relationship("User", back_populates="user_badges")
UserBadge.badge = relationship("Badge", back_populates="user_badges")

# Booking and Deliberation relationship
Booking.deliberations = relationship("Deliberation", back_populates="booking", foreign_keys=[Deliberation.booking_id])
Deliberation.booking = relationship("Booking", back_populates="deliberations", foreign_keys=[Deliberation.booking_id])

# PoolTalentContribution and Booking relationship
PoolTalentContribution.booking = relationship("Booking", back_populates="talent_contributions")
Booking.talent_contributions = relationship("PoolTalentContribution", back_populates="booking")

# BookingLog relationships
Booking.booking_logs = relationship("BookingLog", back_populates="booking")
BookingLog.booking = relationship("Booking", back_populates="booking_logs")
BookingLog.deliberation = relationship("Deliberation", back_populates="booking_logs")
Deliberation.booking_logs = relationship("BookingLog", back_populates="deliberation")

# Payment and Contract relationships
Booking.payment = relationship("Payment", back_populates="booking", uselist=False)
Payment.booking = relationship("Booking", back_populates="payment")
Booking.contract = relationship("Contract", back_populates="booking", uselist=False)
Contract.booking = relationship("Booking", back_populates="contract")

# Opinion and Deliberation relationship
Deliberation.opinions = relationship("Opinion", back_populates="deliberation")
Opinion.deliberation = relationship("Deliberation", back_populates="opinions")

# Opinion and PeerGroup relationship
PeerGroup.opinions = relationship("Opinion", back_populates="peer_group")
Opinion.peer_group = relationship("PeerGroup", back_populates="opinions")

# Event and Space / User / EventParticipant / EventReview
Space.events = relationship("Event", back_populates="space")
User.events_as_proposer = relationship("Event", back_populates="proposer", foreign_keys=[Event.proposer_id])
User.event_participations = relationship("EventParticipant", back_populates="user")
User.event_reviews = relationship("EventReview", back_populates="user")
User.event_payments = relationship("EventPayment", back_populates="user")
User.event_deliberations = relationship("EventDeliberation", back_populates="proposer")
User.push_tokens = relationship("UserPushToken", back_populates="user")
User.push_notifications = relationship("PushNotification", back_populates="user")
