from enum import Enum


class BaseEnum(str, Enum):
    def __str__(self):
        return self.value

    def __repr__(self):
        return self.value


class GovernanceModeCategory(BaseEnum):
    PEER_MODERATED = "PEER_MODERATED"  # 사용자들의 합의 또는 투표로 운영되는 공간
    ROTATING_CUSTODIANSHIP = "ROTATING_CUSTODIANSHIP"  # 정기적으로 관리자가 바뀌는 공간
    YOUTH_LED = "YOUTH_LED"  # 청년이나 청소년이 주도하는 공간
    AI_ASSISTED = "AI_ASSISTED"  # 인공지능이 일부 운영 또는 규칙을 보조하는 공간
    MICRO_JURY = "MICRO_JURY"  # 소규모 그룹이 특정 결정이나 예외 허가를 내림
    CARETAKER_ALLIANCE = "CARETAKER_ALLIANCE"  # 여러 이해관계자가 함께 관리하는 연합 방식


class CharacteristicCategory(BaseEnum):
    CARE_INVITING = "CARE_INVITING"  # 청소, 관리, 수선과 같은 돌봄 행동을 유도하는 공간
    JOY_GENERATIVE = "JOY_GENERATIVE"  # 즐거움, 놀이, 창의적 행동을 촉진하는 공간
    QUIET_COEXISTENCE = "QUIET_COEXISTENCE"  # 조용하고 침묵이 존중되는 공간으로, 자극이 적은 환경
    CO_HOLDING = "CO_HOLDING"  # 다양한 의견이나 사람들이 안전하게 공존할 수 있는 공간
    RITUAL_HOLDING = "RITUAL_HOLDING"  # 반복적인 공동체 의례나 상징적 행위를 담을 수 있는 공간
    PERMISSION_FLEXIBLE = "PERMISSION_FLEXIBLE"  # 사용 목적이 쉽게 바뀌거나 임시 활용이 가능한 공간
    THRESHOLD_SPACE = "THRESHOLD_SPACE"  # 사적/공적, 정적/동적 경계 사이의 흐름을 담는 공간
    SOCIO_ECOLOGICAL = "SOCIO_ECOLOGICAL"  # 사람 외의 생명체(나무, 벌 등)와도 공존할 수 있는 공간
    LIMINAL = "LIMINAL"  # 구역 사이에 위치하며 경계가 모호한 전이 공간

    MEANING_HOLDING = "MEANING_HOLDING"  # 자기서사기록, 사유노트 - 장소/기억·자기서사
    MULTI_SENSORY_WEAVE = "MULTI_SENSORY_WEAVE"  # 로우라이트, 우드텍스처 - 저자극 감각디자인
    QUIET_APPRECIATION = "QUIET_APPRECIATION"  # 사색머무름, 무위시간 - 사색·몰입 동기
    SELF_PLANNING = "SELF_PLANNING"  # 자기기획, 루틴설계 - 자기기획·목표설정


class TemporalPatternCategory(BaseEnum):
    DAILY_CYCLE = "DAILY_CYCLE"  # 일상적 리듬 - 아침/저녁 흐름, 평일/주말 변화
    RITUAL_INTERVAL = "RITUAL_INTERVAL"  # 의례적 간격 - 주간/월간 반복 실천을 위한 사용
    THRESHOLD_ACTIVATED = "THRESHOLD_ACTIVATED"  # 임계점 활성화 - 열기, 소음, 혼잡에 의해 사용이 촉발됨
    MULTI_PROGRAMMED = "MULTI_PROGRAMMED"  # 다중 프로그램 - 여러 그룹이 순환하거나 혼합하여 사용
    IDLING_POTENTIAL = "IDLING_POTENTIAL"  # 유휴 잠재력 - 현재 미사용, 가벼운 활성화 준비 상태
    POP_UP_COMPATIBLE = "POP_UP_COMPATIBLE"  # 팝업 호환 - 단기 실험/이벤트를 위해 설계됨
    RESTORATION_BOUND = "RESTORATION_BOUND"  # 복원 주기 - 재성장, 수리, 휴식 기간 동안 폐쇄


class OutcomeAffordanceCategory(BaseEnum):
    CARBON_REDUCING = "CARBON_REDUCING"  # 탄소 저감 - 사용을 통해 이동, 온도, 배출량 감소
    TRUST_BUILDING = "TRUST_BUILDING"  # 신뢰 구축 - 반복적 접촉과 신뢰할 수 있는 규범 조성
    STEWARDSHIP_LEARNING = "STEWARDSHIP_LEARNING"  # 관리 학습 - 돌봄, 프로토콜, 공유 규칙 교육
    DIGITAL_TRACEABLE = "DIGITAL_TRACEABLE"  # 디지털 추적 가능 - 책임성이나 패턴을 위한 데이터 수집
    CRISIS_BUFFERING = "CRISIS_BUFFERING"  # 위기 완충 - 혼란 시 대체 구역으로 기능
    MENTAL_HEALTH_SUPPORTING = "MENTAL_HEALTH_SUPPORTING"  # 정신건강 지원 - 고립이나 과자극 감소
    INTERGENERATIONAL_BRIDGING = "INTERGENERATIONAL_BRIDGING"  # 세대간 연결 - 연령 그룹 간 상호작용 지원
    RESOURCE_SHARING_ENABLING = "RESOURCE_SHARING_ENABLING"  # 자원 공유 활성화 - 공유 도구, 음식, 이동성 지원
    POLICY_INFORMING = "POLICY_INFORMING"  # 정책 정보 제공 - 도시 행동을 알리는 패턴 공개


class NormCategory(BaseEnum):
    # ThinNormCategory values
    PRE_APPROVAL = "PRE_APPROVAL"  # 사전 승인 - 예약·대관 규정
    QUIET_APPRECIATION = "QUIET_APPRECIATION"  # 조용한 감상 - 전시 관람 규범, 소음관리
    PHOTO_POLICY = "PHOTO_POLICY"  # 촬영 정책 - 저작권/작품보호
    FOOD_RESTRICTION = "FOOD_RESTRICTION"  # 음식 제한 - 보존·위생
    EXHIBIT_PROTECTION = "EXHIBIT_PROTECTION"  # 전시물 보호 - 문화재/작품 보호
    BAG_POLICY = "BAG_POLICY"  # 가방 정책 - 안전·동선
    CAPACITY_SAFETY = "CAPACITY_SAFETY"  # 수용 안전 - 수용·대피
    FOOD_SAFETY = "FOOD_SAFETY"
    COOKING_RESTRICTION = "COOKING_RESTRICTION"
    CLEANUP_MANDATORY = "CLEANUP_MANDATORY"
    NEIGHBOR_CONSIDERATION = "NEIGHBOR_CONSIDERATION"
    TIME_RESTRICTION = "TIME_RESTRICTION"
    PARKING_RESTORATION = "PARKING_RESTORATION"
    FOOD_POLICY = "FOOD_POLICY"
    TOOL_MAINTENANCE = "TOOL_MAINTENANCE"
    BEHAVIOR_CODE = "BEHAVIOR_CODE"

    # ThickNormCategory values
    SPATIAL_CONSIDERATION = "SPATIAL_CONSIDERATION"  # 공간적 배려 - 행태설정이론
    ATMOSPHERE_MAINTENANCE = "ATMOSPHERE_MAINTENANCE"  # 분위기 유지 - 해설/교육 평가
    COLLABORATIVE_FEEDBACK = "COLLABORATIVE_FEEDBACK"  # 협력적 피드백 - 해설/교육 평가
    GARDEN_CARE = "GARDEN_CARE"  # 정원 돌봄 - 생체친화·방문자 윤리


class BookingStatus(BaseEnum):
    PENDING = "PENDING"  # 대기 중
    AUTO_APPROVED = "AUTO_APPROVED"  # 자동 승인
    DELIBERATION = "DELIBERATION"  # 집단 숙의 중
    NEGOTIATION = "NEGOTIATION"  # 협상 중
    CONDITIONAL_APPROVED = "CONDITIONAL_APPROVED"  # 조건부 승인
    APPROVED = "APPROVED"  # 승인 완료
    REJECTED = "REJECTED"  # 거부됨
    CANCELLED = "CANCELLED"  # 취소됨
    COMPLETED = "COMPLETED"  # 사용 완료


class SessionType(BaseEnum):
    PEER_GROUP = "PEER_GROUP"  # 피어 그룹 숙의
    COMMUNITY = "COMMUNITY"  # 커뮤니티 전체 숙의
    CROSS_CIRCLE = "CROSS_CIRCLE"  # 교차 그룹 숙의


class DeliberationStage(BaseEnum):
    SETUP = "SETUP"  # 설정
    CONTEXT_SHARING = "CONTEXT_SHARING"  # 맥락 공유
    INDIVIDUAL_OPINION = "INDIVIDUAL_OPINION"  # 개별 의견 수렴
    PATTERN_ANALYSIS = "PATTERN_ANALYSIS"  # 패턴 분석
    GROUP_DISCUSSION = "GROUP_DISCUSSION"  # 그룹 토론
    SOLUTION_SYNTHESIS = "SOLUTION_SYNTHESIS"  # 해결안 도출
    AGREEMENT_FORMATION = "AGREEMENT_FORMATION"  # 합의 형성
    COMPLETED = "COMPLETED"  # 완료
    FAILED = "FAILED"  # 실패
    ESCALATED = "ESCALATED"  # 상위 단계로 확대


class ConflictType(BaseEnum):
    NONE = "NONE"  # 갈등 없음
    SOFT = "SOFT"  # 소프트 갈등 (조정 가능)
    HARD = "HARD"  # 하드 갈등 (근본적 충돌)


class GroupType(BaseEnum):
    SPACE_STEWARD = "SPACE_STEWARD"  # 공간 관리자
    COMMUNITY_MEMBER = "COMMUNITY_MEMBER"  # 커뮤니티 멤버
    EXPERT_ADVISOR = "EXPERT_ADVISOR"  # 전문가 자문위원
    REGULAR_USER = "REGULAR_USER"  # 일반 사용자


class EventCategory(BaseEnum):
    BOOKING = "BOOKING"  # 예약 관련
    DELIBERATION = "DELIBERATION"  # 숙의 관련
    PAYMENT = "PAYMENT"  # 결제 관련
    MONITORING = "MONITORING"  # 모니터링 관련
    VIOLATION = "VIOLATION"  # 위반 관련


class ActorType(BaseEnum):
    USER = "USER"  # 사용자
    ML_SYSTEM = "ML_SYSTEM"  # ML 시스템
    LLM = "LLM"  # LLM 시스템
    MCP = "MCP"  # MCP 서버
    AGENT = "AGENT"  # AI 에이전트
    SYSTEM = "SYSTEM"  # 시스템


class ExecutionResult(BaseEnum):
    SUCCESS = "SUCCESS"  # 성공
    FAILED = "FAILED"  # 실패
    PARTIAL = "PARTIAL"  # 부분 성공
    TIMEOUT = "TIMEOUT"  # 타임아웃


class InteractionMethod(BaseEnum):
    CHAT = "CHAT"  # 채팅
    FORM = "FORM"  # 폼 입력
    VOICE = "VOICE"  # 음성
    VIDEO = "VIDEO"  # 화상


class GroupStatus(BaseEnum):
    ACTIVE = "ACTIVE"  # 활성
    INACTIVE = "INACTIVE"  # 비활성
    SUSPENDED = "SUSPENDED"  # 일시 중지
    DISBANDED = "DISBANDED"  # 해체
