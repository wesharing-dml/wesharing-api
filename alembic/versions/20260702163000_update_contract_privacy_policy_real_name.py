"""update contract privacy policy real name clause

Revision ID: 20260702163000
Revises: 20260702161000
Create Date: 2026-07-02 16:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260702163000"
down_revision: Union[str, Sequence[str], None] = "20260702161000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


PRIVACY_POLICY_CONTENT = """<h2>개인정보 처리방침</h2>
<p>위쉐어링 개인정보 처리방침 (초안)</p>
<h3>제1조 (수집하는 개인정보의 항목 및 수집 방법) [회사명](이하 '회사'라 합니다)은 위쉐어링 서비스 제공, 회원가입, 공간 등록 및 추천 등을 위해 아래와 같은 개인정보를 수집하고 있습니다.</h3>
<ul>
<li>회원가입 및 프로필 등록 시 (수집 화면 기반)</li>
<li>필수항목: 실명, 닉네임, 이메일 주소, 위치(활동 거점/지역), 간략한 자기 소개</li>
<li>선택항목: 소속, 프로필 사진, 관심활동 및 분야, 역할 참여 의사, 재능 정보(실무/손기술, 전문지식, 돌봄/관계형성, 공간운영/예산관리 등), 평판 기반 정보, 관련 자격증 및 수료증 파일</li>
<li>공간 등록 시 (추가 수집)</li>
<li>필수항목: 등록자 정보, 공간명, 공간 위치(주소), 공간 사진, 시설 정보 등 공간 운영에 필요한 항목</li>
<li>서비스 이용 과정에서 자동 수집되는 정보</li>
<li>IP 주소, 쿠키, 서비스 이용 기록, 기기 정보, 위치정보(위치기반 서비스 이용 시)</li>
</ul>
<h3>제2조 (개인정보의 수집 및 이용 목적) 회사는 수집한 개인정보를 다음의 목적을 위해 활용합니다.</h3>
<ol>
<li>서비스 제공 및 운영: 회원제 서비스 제공, 공간 공유 및 대여 중개, 맞춤형 공간 및 활동 추천, 재능 기반 네트워킹 지원</li>
<li>회원 관리: 본인 확인, 개인 식별, 불량 회원의 부정 이용 방지와 비인가 사용 방지, 가입 의사 확인, 민원처리 및 공지사항 전달</li>
</ol>
<h3>제3조 (회원가입 및 계정 관리)</h3>
<p>회원은 회사가 정한 양식(실명, 닉네임, 이메일 등)에 따라 가입을 신청하고 약관에 동의함으로써 가입됩니다.</p>
<h3>제4조 (개인정보의 보유 및 이용기간) 원칙적으로 개인정보의 수집 및 이용 목적이 달성된 후에는 해당 정보를 지체 없이 파기합니다. 단, 관계법령의 규정에 의하여 보존할 필요가 있는 경우 아래와 같이 법령에서 정한 일정한 기간 동안 회원정보를 보관합니다.</h3>
<ul>
<li>소비자의 불만 또는 분쟁처리에 관한 기록: 3년 (전자상거래 등에서의 소비자보호에 관한 법률)</li>
<li>웹사이트 방문기록: 3개월 (통신비밀보호법)</li>
<li>[기타 회사의 내부 방침에 의한 보관 기간 기재]</li>
</ul>
<h3>제5조 (개인정보 보호책임자 및 담당자) 회사는 회원의 개인정보를 보호하고 개인정보와 관련한 불만을 처리하기 위하여 아래와 같이 개인정보 보호책임자를 지정하고 있습니다.</h3>
<ul>
<li>개인정보 보호책임자: [이름/직급]</li>
<li>소속/부서: [부서명]</li>
<li>연락처: [전화번호], [이메일 주소]</li>
</ul>
<p>________________</p>"""

PREVIOUS_PRIVACY_POLICY_CONTENT = """<h2>개인정보 처리방침</h2>
<p>위쉐어링 개인정보 처리방침 (초안)</p>
<h3>제1조 (수집하는 개인정보의 항목 및 수집 방법) [회사명](이하 '회사'라 합니다)은 위쉐어링 서비스 제공, 회원가입, 공간 등록 및 추천 등을 위해 아래와 같은 개인정보를 수집하고 있습니다.</h3>
<ul>
<li>회원가입 및 프로필 등록 시 (수집 화면 기반)</li>
<li>필수항목: 닉네임, 위치(활동 거점/지역), 간략한 자기 소개, (화면상 이메일이 식별자로 쓰일 경우) 이메일 주소, 비밀번호</li>
<li>선택항목: 소속, 프로필 사진, 관심활동 및 분야, 역할 참여 의사, 재능 정보(실무/손기술, 전문지식, 돌봄/관계형성, 공간운영/예산관리 등), 평판 기반 정보, 관련 자격증 및 수료증 파일</li>
<li>공간 등록 시 (추가 수집)</li>
<li>필수항목: 등록자 정보, 공간명, 공간 위치(주소), 공간 사진, 시설 정보 등 공간 운영에 필요한 항목</li>
<li>서비스 이용 과정에서 자동 수집되는 정보</li>
<li>IP 주소, 쿠키, 서비스 이용 기록, 기기 정보, 위치정보(위치기반 서비스 이용 시)</li>
</ul>
<h3>제2조 (개인정보의 수집 및 이용 목적) 회사는 수집한 개인정보를 다음의 목적을 위해 활용합니다.</h3>
<ol>
<li>서비스 제공 및 운영: 회원제 서비스 제공, 공간 공유 및 대여 중개, 맞춤형 공간 및 활동 추천, 재능 기반 네트워킹 지원</li>
<li>회원 관리: 본인 확인, 개인 식별, 불량 회원의 부정 이용 방지와 비인가 사용 방지, 가입 의사 확인, 민원처리 및 공지사항 전달</li>
</ol>
<h3>제3조 (개인정보의 보유 및 이용기간) 원칙적으로 개인정보의 수집 및 이용 목적이 달성된 후에는 해당 정보를 지체 없이 파기합니다. 단, 관계법령의 규정에 의하여 보존할 필요가 있는 경우 아래와 같이 법령에서 정한 일정한 기간 동안 회원정보를 보관합니다.</h3>
<ul>
<li>소비자의 불만 또는 분쟁처리에 관한 기록: 3년 (전자상거래 등에서의 소비자보호에 관한 법률)</li>
<li>웹사이트 방문기록: 3개월 (통신비밀보호법)</li>
<li>[기타 회사의 내부 방침에 의한 보관 기간 기재]</li>
</ul>
<h3>제4조 (개인정보 보호책임자 및 담당자) 회사는 회원의 개인정보를 보호하고 개인정보와 관련한 불만을 처리하기 위하여 아래와 같이 개인정보 보호책임자를 지정하고 있습니다.</h3>
<ul>
<li>개인정보 보호책임자: [이름/직급]</li>
<li>소속/부서: [부서명]</li>
<li>연락처: [전화번호], [이메일 주소]</li>
</ul>
<p>________________</p>"""


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM terms
        WHERE term_key = 'signup_privacy_member_account_management'
          AND locale = 'ko'
        """
    )
    op.get_bind().execute(
        sa.text(
            """
        INSERT INTO terms (
            term_key,
            locale,
            term_type,
            category,
            title,
            content,
            is_required,
            is_active,
            sort_order,
            metadata_json
        )
        VALUES (
            'contract_privacy_policy_v1',
            'ko',
            'CONTRACT_STANDARD',
            'PRIVACY_POLICY',
            '위쉐어링 개인정보 처리방침',
            :content,
            true,
            true,
            20,
            '{"source": "migration", "fields": ["real_name", "nickname", "email"], "updated_reason": "signup_real_name_collection"}'::jsonb
        )
        ON CONFLICT (term_key, locale) DO UPDATE SET
            term_type = EXCLUDED.term_type,
            category = EXCLUDED.category,
            title = EXCLUDED.title,
            content = EXCLUDED.content,
            is_required = EXCLUDED.is_required,
            is_active = EXCLUDED.is_active,
            sort_order = EXCLUDED.sort_order,
            metadata_json = COALESCE(terms.metadata_json, '{}'::jsonb) || EXCLUDED.metadata_json,
            updated_at = now()
        """
        ),
        {"content": PRIVACY_POLICY_CONTENT},
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text(
            """
        UPDATE terms
        SET
            content = :content,
            metadata_json = '{"source": "txt_import"}'::jsonb,
            updated_at = now()
        WHERE term_key = 'contract_privacy_policy_v1'
          AND locale = 'ko'
          AND metadata_json ->> 'updated_reason' = 'signup_real_name_collection'
        """
        ),
        {"content": PREVIOUS_PRIVACY_POLICY_CONTENT},
    )
