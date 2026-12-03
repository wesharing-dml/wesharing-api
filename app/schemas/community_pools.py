from app.utils.enum_util import BaseEnum


class PoolType(BaseEnum):
    """커뮤니티풀 유형"""

    NEIGHBORHOOD = "NEIGHBORHOOD"  # 동네 기반
    INTEREST = "INTEREST"  # 관심사 기반
    ORGANIZATION = "ORGANIZATION"  # 조직/단체 기반
    PROJECT = "PROJECT"  # 프로젝트 기반
    HYBRID = "HYBRID"  # 혼합형


class MembershipType(BaseEnum):
    """멤버십 유형"""

    FOUNDER = "FOUNDER"  # 창립 멤버
    CORE = "CORE"  # 핵심 멤버
    CASUAL = "CASUAL"  # 일반 멤버


class PoolStatus(BaseEnum):
    """커뮤니티풀 상태"""

    FORMING = "FORMING"  # 형성 중
    ACTIVE = "ACTIVE"  # 활성
    HIBERNATING = "HIBERNATING"  # 휴면
    DISSOLVED = "DISSOLVED"  # 해체


class GovernanceModel(BaseEnum):
    """거버넌스 모델"""

    DEMOCRATIC = "DEMOCRATIC"  # 민주적 의사결정
    CONSENSUS = "CONSENSUS"  # 합의 기반
    DELEGATED = "DELEGATED"  # 위임 방식
    ROTATING = "ROTATING"  # 순환 리더십
    LIQUID = "LIQUID"  # 유동적 민주주의
