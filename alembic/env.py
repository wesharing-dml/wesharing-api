from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
from app.models import Base

# Import models for autogenerate support
from app.models.chats import ChatMessage, Session  # noqa: F401
from app.models.users import User  # noqa: F401
from app.models.talents import Talent  # noqa: F401
from app.models.user_talents import UserTalent  # noqa: F401
from app.models.badges import Badge, UserBadge  # noqa: F401
from app.models.spaces import Space  # noqa: F401
from app.models.space_images import SpaceImage  # noqa: F401
from app.models.characteristics import Characteristic, CharacteristicCategory  # noqa: F401
from app.models.outcome_affordances import OutcomeAffordance, SpaceOutcomeAffordance  # noqa: F401
from app.models.temporal_patterns import TemporalPattern, SpaceTemporalPattern  # noqa: F401
from app.models.governance_modes import GovernanceMode, SpaceGovernanceMode  # noqa: F401
from app.models.norms import Norm, SpaceNorm  # noqa: F401
from app.models.booking_logs import BookingLog  # noqa: F401
from app.models.bookings import Booking  # noqa: F401
from app.models.deliberations import Deliberation  # noqa: F401
from app.models.opinions import Opinion  # noqa: F401
from app.models.peer_groups import PeerGroup  # noqa: F401
from app.models.rule_templates import RuleTemplate  # noqa: F401
from app.models.payments import Payment  # noqa: F401
from app.models.contracts import Contract  # noqa: F401
from app.models.tokens import Token  # noqa: F401
from app.models.endorsements import Endorsement  # noqa: F401
from app.models.community_pools import PoolUser, CommunityPool, PoolEvent, PoolTransaction, PoolTalentContribution  # noqa: F401
from app.models.user_push_tokens import UserPushToken  # noqa: F401
from app.models.push_notifications import PushNotification  # noqa: F401
from app.models.event_payments import EventPayment  # noqa: F401
from app.models.terms import Term  # noqa: F401
from app.models.cs_inquiries import CSInquiry  # noqa: F401
from app.models.apind_rule_change_proposals import ApindRuleChangeProposal  # noqa: F401
from app.models.rule_change_signal_logs import RuleChangeSignalLog  # noqa: F401
from app.models.rule_change_workflow_logs import RuleChangeWorkflowLog  # noqa: F401
from app.models.manual_download_audit_logs import ManualDownloadAuditLog  # noqa: F401


target_metadata = Base.metadata

# other values from the config, defineD by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.

from app.config.db import DATABASE_URL


if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", DATABASE_URL)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
