"""Authorize S3 keys from ownership and actual published records, never a prefix alone."""

import re
from urllib.parse import quote, unquote, urlsplit

from fastapi import HTTPException, Response
from sqlalchemy import String, cast, exists, or_, select

from app.config.base_config import config
from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_deliberation_evidence_submissions import EventDeliberationEvidenceSubmission
from app.models.event_payments import EventPayment
from app.models.event_reviews import EventReview
from app.models.events import Event
from app.models.space_images import SpaceImage
from app.models.space_verifications import SpaceVerificationRequest
from app.models.spaces import Space
from app.models.talent_verifications import TalentVerificationRequest
from app.models.user_profiles import UserProfile
from app.models.user_talents import UserTalent
from app.models.users import User
from app.services.moderation_visibility_service import prepare_read_policy, read_policy, visibility


PRIVATE_TYPES = {
    "qualification",
    "space_verification",
    "talent_verification",
    "event_checkout",
    "signature",
    "signature_image",
    "trust-proof-packages",
}


def forbidden():
    raise HTTPException(403, detail={"code": "FILE_ACCESS_DENIED", "content": "파일을 열람할 권한이 없습니다."})


def private_file_response(response: Response):
    response.headers["Cache-Control"] = "no-store"


def file_key(value: str) -> str:
    """Accept keys and our own S3 URLs; discard URL credentials/query parameters."""
    if not isinstance(value, str) or len(value) > 8192:
        forbidden()
    if value.startswith(("http://", "https://")):
        try:
            parsed = urlsplit(value)
            port = parsed.port
        except ValueError:
            forbidden()
        hosts = {f"{config.AWS_S3_BUCKET_NAME}.s3.ap-northeast-2.amazonaws.com", f"{config.AWS_S3_BUCKET_NAME}.s3.amazonaws.com"}
        public_host = urlsplit(config.AWS_S3_PUBLIC_BASE_URL or "").hostname
        if public_host:
            hosts.add(public_host)
        if parsed.hostname not in hosts or parsed.username or parsed.password or port not in (None, 80, 443):
            forbidden()
        value = unquote(parsed.path.lstrip("/"))
    if (
        len(value) > 2048
        or not value.startswith("files/")
        or value.endswith("/")
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or "\\" in value
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        forbidden()
    return value


def references(value, key):
    if isinstance(value, str):
        try:
            return file_key(value) == key
        except (HTTPException, ValueError):
            return False
    if isinstance(value, list):
        return any(references(item, key) for item in value)
    if isinstance(value, dict):
        # Never interpret a note/comment containing a key as permission.
        return any(
            references(child, key)
            for name, child in value.items()
            if name in {"key", "file_key", "url", "image_key", "checkout", "checkout_images", "images", "uploaded_images"}
        )
    return False


def key_filter(column, key):
    return or_(cast(column, String).contains(key, autoescape=True), cast(column, String).contains(quote(key, safe="/"), autoescape=True))


async def require_file_user(db, user_id):
    status = (await db.execute(select(User.status).where(User.id == user_id, User.deleted_at.is_(None)))).scalar_one_or_none()
    if status not in {"ACTIVE", "USER_INFO_PENDING"}:
        raise HTTPException(401, detail={"code": "INVALID_TOKEN", "content": "유효한 로그인 정보가 필요합니다."})


def upload_parameters(filename, kind):
    kind = kind or "misc"
    if (
        not filename
        or len(filename) > 255
        or filename in {".", ".."}
        or "/" in filename
        or "\\" in filename
        or any(ord(c) < 32 or ord(c) == 127 for c in filename)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", kind)
        or kind in PRIVATE_TYPES
        or kind == "users"
    ):
        raise HTTPException(422, detail={"code": "INVALID_FILE_PARAMETERS", "content": "파일명과 업로드 유형을 확인해주세요."})
    return filename, kind


async def authorize_file(db, requested_key, user_id):
    key = file_key(requested_key)
    parts = key.split("/")
    owned = len(parts) >= 6 and parts[:2] == ["files", "users"] and parts[2] == str(user_id)
    key_owner = parts[2] if len(parts) >= 4 and parts[1] == "users" else None
    kind = parts[3] if len(parts) >= 4 and parts[1] == "users" else parts[1]

    # Private references take precedence even if someone attaches the same old
    # files/images key to public content. Search is only a prefilter; compare exact keys.
    private_sources = [
        (SpaceVerificationRequest.attachment_files, SpaceVerificationRequest.requester_user_id),
        (TalentVerificationRequest.attachment_files, TalentVerificationRequest.requester_user_id),
        (UserTalent.talent_details, UserTalent.user_id),
        (EventAttendanceLog.metadata_json, EventAttendanceLog.user_id),
        (EventDeliberationEvidenceSubmission.image_keys, EventDeliberationEvidenceSubmission.submitter_user_id),
        (EventPayment.signature_file_key, EventPayment.user_id),
    ]
    private_owners = set()
    for column, owner in private_sources:
        rows = (await db.execute(select(column, owner).where(key_filter(column, key)))).all()
        private_owners.update(int(uid) for value, uid in rows if references(value, key))
    if private_owners:
        if private_owners == {user_id}:
            return key
        forbidden()
    if owned:
        return key
    if kind in PRIVATE_TYPES:
        forbidden()

    await prepare_read_policy(db, user_id)
    policy = read_policy.get()
    hidden_users = list(policy["hidden_profiles"] | set(policy["blocked"]))
    images = (
        await db.execute(
            select(SpaceImage.key)
            .join(Space)
            .where(
                SpaceImage.deleted_at.is_(None),
                Space.deleted_at.is_(None),
                *([Space.owner_id == f"u_{key_owner}"] if key_owner else []),
                or_(Space.status == "completed", Space.owner_id == f"u_{user_id}"),
                key_filter(SpaceImage.key, key),
            )
        )
    ).scalars()
    if any(references(value, key) for value in images):
        return key
    profiles = (
        await db.execute(
            select(User.profile_image, UserProfile.profile_image)
            .outerjoin(
                UserProfile,
                (UserProfile.user_id == User.id) & UserProfile.deleted_at.is_(None),
            )
            .where(
                User.deleted_at.is_(None),
                User.status == "ACTIVE",
                User.id.not_in(hidden_users),
                *([cast(User.id, String) == key_owner] if key_owner else []),
                or_(
                    key_filter(User.profile_image, key),
                    key_filter(UserProfile.profile_image, key),
                ),
            )
        )
    ).all()
    if any(references(value, key) for row in profiles for value in row):
        return key
    hidden_review = exists(
        select(visibility.c.target_id).where(
            visibility.c.target_type.in_(["EVENT_REVIEW", "SPACE_REVIEW"]),
            visibility.c.target_id == EventReview.id,
            visibility.c.hidden.is_(True),
        )
    )
    reviews = (
        await db.execute(
            select(EventReview.review_images)
            .join(Event)
            .join(Space)
            .where(
                EventReview.deleted_at.is_(None),
                Event.deleted_at.is_(None),
                Space.deleted_at.is_(None),
                Space.status == "completed",
                ~hidden_review,
                EventReview.user_id.not_in(policy["blocked"]),
                *([cast(EventReview.user_id, String) == key_owner] if key_owner else []),
                key_filter(EventReview.review_images, key),
            )
        )
    ).scalars()
    if any(references(value, key) for value in reviews):
        return key
    forbidden()
