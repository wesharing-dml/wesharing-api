"""One request-scoped read filter for lists, details, aggregates and profiles."""
from contextvars import ContextVar
from sqlalchemy import event, select, exists, not_, Table, Column, BigInteger, String, Boolean, MetaData
from sqlalchemy.sql import visitors
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.orm import Session, with_loader_criteria
from sqlalchemy.orm.attributes import set_committed_value
from app.models.event_reviews import EventReview
from app.models.event_live_issues import EventLiveIssue
from app.models.event_review_summaries import EventReviewSummaryCache
from app.models.events import Event
from app.models.users import User
from app.models.user_profiles import UserProfile
from app.services.moderation_core import rows

read_policy=ContextVar('moderation_read_policy',default=None)
metadata=MetaData()
visibility=Table('moderation_visibility',metadata,Column('target_type',String),Column('target_id',BigInteger),Column('hidden',Boolean))

class ModerationReadContextMiddleware:
    def __init__(self,app): self.app=app
    async def __call__(self,scope,receive,send):
        token=read_policy.set(None)
        try: await self.app(scope,receive,send)
        finally: read_policy.reset(token)

async def prepare_read_policy(db,viewer_id=None, *, preserve_review_facts=False):
    blocked=[]
    if viewer_id:
        blocked=[r['blocked_user_id'] for r in await rows(db,'SELECT blocked_user_id FROM user_blocks WHERE blocker_user_id=:id AND ended_at IS NULL',{'id':viewer_id})]
    hidden=await rows(db,'SELECT target_type,target_id FROM moderation_visibility WHERE hidden')
    read_policy.set({'preserve_review_facts':preserve_review_facts,'viewer':viewer_id,'blocked':blocked,'hidden_profiles':{r['target_id'] for r in hidden if r['target_type']=='PROFILE'},
        'hidden_feedback':{r['target_id'] for r in hidden if r['target_type']=='LIVE_FEEDBACK'},
        'hidden_notes':{r['target_id'] for r in hidden if r['target_type']=='ACTION_NOTE'}})

@event.listens_for(Session,'do_orm_execute')
def filter_public_reviews(state):
    policy=read_policy.get()
    if not policy or not state.is_select: return
    blocked=tuple(policy['blocked'])
    state.statement=state.statement.options(with_loader_criteria(EventReviewSummaryCache,
        lambda cls: not_(exists(select(visibility.c.target_id).select_from(visibility.join(EventReview.__table__, EventReview.id==visibility.c.target_id).join(Event.__table__, Event.id==EventReview.event_id)).where(visibility.c.target_type.in_(['EVENT_REVIEW','SPACE_REVIEW']),visibility.c.hidden.is_(True),Event.space_id==cls.space_id))),include_aliases=True))
    if policy.get('preserve_review_facts') or state.execution_options.get('moderation_own_original'):
        return
    state.statement=state.statement.options(with_loader_criteria(EventReview,
        lambda cls: not_(exists(select(visibility.c.target_id).where(visibility.c.target_type.in_(['EVENT_REVIEW','SPACE_REVIEW']),
            visibility.c.target_id==cls.id,visibility.c.hidden.is_(True)))),include_aliases=True))
    aggregates=any(isinstance(e,FunctionElement) and e.name in ('count','avg','sum') for c in state.statement._raw_columns for e in visitors.iterate(c))
    if blocked and not aggregates and not state.execution_options.get('moderation_global_totals'):
        state.statement=state.statement.options(with_loader_criteria(EventReview,lambda cls: cls.user_id.not_in(blocked),include_aliases=True))

@event.listens_for(User,'load')
@event.listens_for(User,'refresh')
def redact_profile_user(user,context,attrs=None):
    policy=read_policy.get()
    if policy and user.id in policy['hidden_profiles'] and user.id!=policy['viewer']:
        set_committed_value(user,'profile_image',None);set_committed_value(user,'introduce',None);set_committed_value(user,'nickname','비공개 사용자')

@event.listens_for(UserProfile,'load')
@event.listens_for(UserProfile,'refresh')
def redact_profile_detail(profile,context,attrs=None):
    policy=read_policy.get()
    if policy and profile.user_id in policy['hidden_profiles'] and profile.user_id!=policy['viewer']:
        set_committed_value(profile,'profile_image',None);set_committed_value(profile,'brief_introduction',None);set_committed_value(profile,'nickname','비공개 사용자')

@event.listens_for(EventLiveIssue,'load')
@event.listens_for(EventLiveIssue,'refresh')
def redact_live_issue(issue,context,attrs=None):
    policy=read_policy.get()
    if not policy:return
    meta=dict(issue.metadata_json or {})
    if issue.id in policy['hidden_feedback'] or issue.reporter_user_id in policy['blocked']:
        set_committed_value(issue,'title','비공개된 피드백')
        set_committed_value(issue,'description','비공개된 내용입니다.')
    if issue.id in policy['hidden_notes'] or meta.get('handled_by_user_id') in policy['blocked']:
        for key in ('action_note','unresolvable_reason','handled_by_user_id','handled_at'): meta.pop(key,None)
        set_committed_value(issue,'metadata_json',meta)

def suppress_personal_summary():
    policy=read_policy.get()
    return bool(policy and policy['blocked'])
