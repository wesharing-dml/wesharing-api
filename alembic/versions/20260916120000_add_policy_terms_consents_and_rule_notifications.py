"""add policy terms consents and rule change notification deliveries

Revision ID: 20260916120000
Revises: 20260908120000
Create Date: 2026-09-16 12:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260916120000"
down_revision: Union[str, Sequence[str], None] = "20260908120000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DOCUMENTS = [{'term_key': 'settings_service_terms_v1', 'term_type': 'CONTRACT_STANDARD', 'category': 'SERVICE_TERMS', 'title': '위쉐어링 서비스 이용약관', 'content': '<p>위쉐어링 서비스 이용약관</p>\n<p>버전: v1.0</p>\n<p>공고일: 2026년 9월 16일</p>\n<p>시행일: 2026년 10월 1일</p>\n<p>배포 전 [필수 입력] 항목을 실제 운영 정보로 교체해야 합니다.</p>\n<h3>제1조 목적</h3>\n<p>이 약관은 [위쉐어링 운영 법인명](이하 회사)이 제공하는 위쉐어링 서비스의 이용과 관련하여 회사와 회원의 권리, 의무 및 책임을 정합니다.</p>\n<h3>제2조 용어</h3>\n<p>서비스란 공간 등록·탐색·예약, 모임 제안·참여, 이용 조건 조정, 결제, 체크인·체크아웃, 리뷰와 신뢰 기록을 지원하는 위쉐어링 플랫폼을 말합니다.</p>\n<p>회원이란 이 약관에 동의하고 계정을 만든 이용자를 말합니다.</p>\n<p>공간 제공자란 이용 권한이 있는 공간을 서비스에 등록하고 운영하는 회원을 말합니다.</p>\n<p>모임 제안자란 공간에서 진행할 모임을 제안하거나 공간만 예약하는 회원을 말합니다.</p>\n<p>참여자란 모임에 참여를 신청하고 공간을 이용하는 회원을 말합니다.</p>\n<p>피어란 공간 규칙이나 조정안의 검토에 참여하는 회원을 말합니다.</p>\n<p>공간 규칙이란 운영시간, 수용 인원, 식음료, 음주, 소음, 장비, 정리 방법 등 공간별 이용 조건을 말합니다.</p>\n<h3>제3조 약관의 게시와 변경</h3>\n<p>회사는 회원이 쉽게 확인할 수 있도록 이 약관을 앱 설정 화면에 게시합니다.</p>\n<p>회사가 약관을 변경할 때에는 시행일과 변경 사유를 시행 7일 전부터 알립니다. 회원에게 불리하거나 중요한 변경은 30일 전에 알립니다.</p>\n<p>관계 법령에 별도 기준이 있는 경우 그 기준을 우선 적용합니다.</p>\n<h3>제4조 회원가입과 계정</h3>\n<p>회원은 정확한 정보를 입력하고 필수 약관에 동의해야 합니다.</p>\n<p>회원은 자신의 계정을 직접 관리하며 타인에게 양도하거나 대여할 수 없습니다.</p>\n<p>타인의 정보 도용, 허위 정보 등록, 비정상적인 가입이 확인되면 회사는 가입을 거절하거나 이용을 제한할 수 있습니다.</p>\n<p>회원은 등록 정보가 변경되면 서비스에서 수정해야 합니다.</p>\n<h3>제5조 서비스 내용</h3>\n<p>회사는 다음 기능을 제공합니다.</p>\n<p>공간과 모임의 등록·검색·추천</p>\n<p>공간 검증과 재능 검증</p>\n<p>모임 제안, 공간만 예약과 참여 신청</p>\n<p>공간 규칙 비교, 자동 허가, 간단 조정과 함께 조정</p>\n<p>계약 확인, 결제, 취소와 환불</p>\n<p>QR 체크인·체크아웃과 이용 현황 확인</p>\n<p>이슈 접수·처리, 리뷰와 증명 패키지 기록</p>\n<p>피어그룹, 신뢰도·배지와 공간 규칙 변경 제안</p>\n<p>회사는 운영 또는 기술상 필요한 경우 기능을 변경할 수 있으며, 회원의 권리나 의무에 중요한 영향을 주는 변경은 사전에 알립니다.</p>\n<h3>제6조 공간 등록과 검증</h3>\n<p>공간 제공자는 해당 공간을 등록하고 이용하게 할 적법한 권한이 있어야 합니다.</p>\n<p>공간 제공자는 주소, 운영시간, 수용 인원, 안전 조건, 요금과 공간 규칙을 정확하게 등록해야 합니다.</p>\n<p>회사는 공간의 존재와 운영 권한을 확인하기 위해 증빙 자료나 관계 기반 검증을 요청할 수 있습니다.</p>\n<p>검증은 제출 자료를 기준으로 한 확인 절차이며, 공간의 모든 법적·물리적 안전성을 보증하지 않습니다.</p>\n<p>허위 자료나 권한 없는 등록이 확인되면 회사는 공간 노출과 예약을 중단할 수 있습니다.</p>\n<h3>제7조 모임 제안, 예약과 이용 조건 조정</h3>\n<p>모임 제안자와 참여자는 예약 전에 공간 프로필과 공간 규칙을 확인해야 합니다.</p>\n<p>서비스는 제안 조건과 공간 규칙을 비교해 자동 허가, 간단 조정 또는 함께 조정 경로를 안내할 수 있습니다.</p>\n<p>간단 조정과 함께 조정은 공간 제공자 또는 피어의 검토가 끝나야 확정됩니다.</p>\n<p>조정이 확정된 경우 해당 예약에는 최종 승인된 이용 조건이 적용됩니다.</p>\n<p>예약별 조정 조건은 그 예약에만 적용되며 공간의 기본 규칙을 자동으로 변경하지 않습니다.</p>\n<p>공간의 기본 규칙 변경은 별도의 룰 변경 절차를 거쳐 공간 제공자가 최종 결정합니다.</p>\n<h3>제8조 예약 확정과 결제</h3>\n<p>결제 대기 상태만으로는 공간을 점유하지 않습니다. 회사가 결제 완료를 확인한 때 예약이 확정됩니다.</p>\n<p>같은 시간에 여러 결제 요청이 있는 경우 먼저 결제를 완료한 예약이 우선할 수 있습니다.</p>\n<p>회원은 결제 전에 이용 일시, 공간, 최종 이용 조건, 금액 구성과 취소·환불 기준을 확인해야 합니다.</p>\n<p>결제는 회사가 연동한 결제 서비스에서 처리합니다. 회사는 원칙적으로 카드번호 전체 등 결제수단의 인증정보를 직접 저장하지 않습니다.</p>\n<p>결제 완료 후 회원은 영수증, 계약 요약, 적용 조건과 입장 정보를 확인할 수 있습니다.</p>\n<h3>제9조 취소와 환불</h3>\n<p>위쉐어링의 기본 취소·환불 기준은 다음과 같습니다.</p>\n<p>이용 시작 24시간 전까지 취소: 결제 금액 전액 환불</p>\n<p>이용 시작 24시간 이내 취소: 환불 불가. 다만 반환 조건이 충족된 보증금은 제외합니다.</p>\n<p>이용 시작 이후: 취소와 환불 불가. 참여가 확인되지 않은 경우 미참여 기록이 남을 수 있습니다.</p>\n<p>공간 제공자 또는 회사의 사유로 이용할 수 없는 경우: 결제 금액 전액 환불</p>\n<p>결제 전 화면에 별도로 고지한 환불 조건과 관계 법령상 청약철회·계약 해제 권리가 위 기준보다 우선하는 경우 그 기준을 적용합니다.</p>\n<p>취소·환불 결과는 결제와 모임 기록에 남으며 회원이 다시 확인할 수 있습니다.</p>\n<h3>제10조 이용자의 의무와 금지행위</h3>\n<p>회원은 다음 행위를 해서는 안 됩니다.</p>\n<p>타인의 정보나 결제수단을 도용하는 행위</p>\n<p>공간·모임·재능·검증 자료를 허위로 등록하는 행위</p>\n<p>불법행위, 안전수칙 위반 또는 공간 규칙 위반</p>\n<p>다른 회원에 대한 폭력, 협박, 성희롱, 차별, 모욕 또는 개인정보 침해</p>\n<p>허위 리뷰, 기록 조작, QR 부정 사용 또는 증빙 위조</p>\n<p>서비스의 정상 운영을 방해하거나 시스템에 부정하게 접근하는 행위</p>\n<p>회사는 위반의 정도와 긴급성에 따라 게시물 삭제, 예약 제한, 계정 이용 정지 또는 계약 해지를 할 수 있습니다. 긴급한 안전 보호가 필요한 경우를 제외하고 사유와 이의제기 방법을 알립니다.</p>\n<h3>제11조 체크인, 리뷰와 신뢰 기록</h3>\n<p>서비스는 QR 체크인·체크아웃, 이용 시간, 이슈 처리, 리뷰와 복원 사진을 이용 기록으로 저장할 수 있습니다.</p>\n<p>회원은 사실에 근거해 리뷰와 증빙을 제출해야 하며, 필요한 범위를 넘는 타인의 개인정보를 포함해서는 안 됩니다.</p>\n<p>회사는 제출 기록을 바탕으로 증명 패키지, 신뢰도, 배지와 운영 이력을 생성할 수 있습니다.</p>\n<p>신뢰도와 배지는 서비스 안의 참고 정보이며 회원의 성품, 안전성 또는 거래 이행을 보증하지 않습니다.</p>\n<p>회원은 사실과 다른 기록에 대해 정정 또는 재검토를 요청할 수 있습니다.</p>\n<h3>제12조 AI와 자동 분석</h3>\n<p>서비스는 공간 규칙 비교, 조정 경로 안내, 이미지 기반 공간 복원 보조 검토, 리뷰 분석과 룰 변경 제안에 AI를 사용할 수 있습니다.</p>\n<p>AI 결과는 제출 정보와 운영 기록에 기반한 보조 판단이며 오류가 발생할 수 있습니다.</p>\n<p>공간 규칙 변경은 공간 제공자가 최종 결정합니다. 보완·검수 결과에도 사람이 개입할 수 있습니다.</p>\n<p>자동 분석이 회원의 권리 또는 의무에 중대한 영향을 주는 경우 회원은 회사에 설명이나 사람의 재검토를 요청할 수 있습니다.</p>\n<h3>제13조 회원 게시물</h3>\n<p>회원이 작성한 글과 업로드한 사진의 권리는 원칙적으로 해당 회원에게 있습니다.</p>\n<p>회원은 서비스 운영과 예약 이행에 필요한 범위에서 회사가 게시물을 저장, 표시, 전송하고 필요한 형식으로 변환하는 것을 허용합니다.</p>\n<p>회사가 게시물을 광고나 외부 홍보에 사용하려면 별도의 동의를 받습니다.</p>\n<p>불법 정보, 권리 침해 정보 또는 서비스 목적과 무관한 게시물은 관련 절차에 따라 제한할 수 있습니다.</p>\n<h3>제14조 서비스 중단과 책임</h3>\n<p>회사는 점검, 장애, 재난 또는 외부 서비스 중단으로 서비스 제공이 어려운 경우 가능한 범위에서 사전에 알립니다. 긴급한 경우에는 사후에 알릴 수 있습니다.</p>\n<p>회사는 고의 또는 과실로 회원에게 손해를 입힌 경우 관계 법령에 따라 책임을 부담합니다.</p>\n<p>회사가 통신판매중개자로서 거래를 중개하는 경우 공간 제공자와 이용 당사자는 자신이 제공한 정보와 계약 이행에 책임을 집니다. 다만 회사의 법적 책임까지 배제하지 않습니다.</p>\n<p>회원 간 분쟁이 발생하면 회사는 예약·결제·조정·증명 기록을 바탕으로 합리적인 범위에서 분쟁 해결을 지원할 수 있습니다.</p>\n<h3>제15조 탈퇴와 이용 종료</h3>\n<p>회원은 설정 화면에서 탈퇴를 요청할 수 있습니다.</p>\n<p>진행 중인 예약, 결제, 분쟁 또는 법정 보존 의무가 있는 기록은 처리가 끝나거나 보존 기간이 지난 뒤 삭제됩니다.</p>\n<p>탈퇴 후 개인정보 처리는 개인정보처리방침에 따릅니다.</p>\n<h3>제16조 문의와 분쟁 해결</h3>\n<p>서비스 문의는 앱의 문의 및 신고 메뉴 또는 아래 고객센터로 접수할 수 있습니다.</p>\n<p>회사와 회원은 분쟁 해결을 위해 성실히 협의하며, 해결되지 않은 분쟁에는 대한민국 법령과 민사소송법상 관할 기준을 적용합니다.</p>\n<p>운영자 정보</p>\n<p>상호: [필수 입력: 운영 법인명]</p>\n<p>대표자: [필수 입력]</p>\n<p>사업자등록번호: [필수 입력]</p>\n<p>통신판매업 신고번호: [필수 입력]</p>\n<p>주소: [필수 입력]</p>\n<p>고객센터: [필수 입력: 전화번호·이메일·운영시간]</p>\n<p>부칙</p>\n<p>이 약관은 2026년 10월 1일부터 시행합니다.</p>', 'is_required': True, 'is_active': True, 'sort_order': 10, 'metadata': {'document_type': 'SERVICE_TERMS', 'version': '1.0', 'announced_at': '2026-09-16', 'effective_at': '2026-10-01', 'content_url': '/api/terms/settings#settings_service_terms_v1'}}, {'term_key': 'settings_privacy_policy_v1', 'term_type': 'CONTRACT_STANDARD', 'category': 'PRIVACY_POLICY', 'title': '위쉐어링 개인정보처리방침', 'content': '<p>위쉐어링 개인정보처리방침</p>\n<p>버전: v1.0</p>\n<p>공고일: 2026년 9월 16일</p>\n<p>시행일: 2026년 10월 1일</p>\n<p>배포 전 [필수 입력] 항목과 실제 시스템·계약 현황을 반드시 일치시켜야 합니다.</p>\n<p>[위쉐어링 운영 법인명](이하 회사)은 개인정보 보호법 등 관계 법령을 준수하며 다음과 같이 개인정보를 처리합니다.</p>\n<h2>1. 개인정보의 처리 목적과 항목</h2>\n<p>선택 항목을 제공하지 않아도 회원가입은 가능하지만, 해당 정보가 필요한 맞춤형 기능이나 검증 기능의 이용이 제한될 수 있습니다.</p>\n<p>증빙 서류에는 주민등록번호 등 서비스에 필요하지 않은 정보를 가려서 제출해야 합니다. 회사는 법적 근거 없이 주민등록번호를 수집하지 않습니다.</p>\n<h2>2. 개인정보의 보유 기간</h2>\n<p>회사는 개인정보가 필요한 기간에만 보유하고, 목적이 끝나면 지체 없이 파기합니다.</p>\n<p>수사·분쟁 또는 법령상 보존 의무가 있는 정보는 다른 정보와 분리해 해당 기간 동안 보관합니다.</p>\n<h2>3. 개인정보의 제3자 제공</h2>\n<p>회사는 동의 또는 법적 근거가 있는 경우에만 개인정보를 제3자에게 제공합니다. 위쉐어링 이용 과정에서 다음 제공이 발생할 수 있습니다.</p>\n<p>실제 제공 범위가 위 내용과 다르면 서비스 적용 전 표를 수정하고, 필요한 경우 제공 화면에서 별도 동의를 받습니다.</p>\n<h2>4. 개인정보 처리업무의 위탁</h2>\n<p>회사는 서비스 운영을 위해 다음 업무를 외부 전문사업자에게 위탁합니다.</p>\n<p>회사는 수탁자가 개인정보를 목적 밖으로 사용하지 않도록 계약과 점검을 통해 관리합니다.</p>\n<h2>5. 개인정보의 국외 이전</h2>\n<p>SNS 로그인, 클라우드, 분석 또는 오류 수집 서비스를 통해 개인정보가 국외로 이전될 수 있습니다. 국외 이전이 있다면 아래 내용을 실제 구조에 맞게 공개합니다.</p>\n<p>국외 이전을 하지 않는 경우 이 항목을 해당 없음으로 표시합니다. 선택 기능의 국외 이전 동의를 거부하는 방법과 거부 시 제한되는 기능을 함께 안내합니다.</p>\n<h2>6. 개인정보의 파기</h2>\n<p>보유 기간이 끝나거나 처리 목적을 달성하면 파기 대상을 확인해 지체 없이 파기합니다.</p>\n<p>전자 파일은 복구하기 어려운 방법으로 삭제하고, 종이 문서는 분쇄하거나 소각합니다.</p>\n<p>법령에 따라 보관하는 정보는 별도 저장 공간에서 분리해 관리합니다.</p>\n<h2>7. 이용자의 권리와 행사 방법</h2>\n<p>이용자는 자신의 개인정보에 대해 열람, 정정, 삭제, 처리정지와 동의 철회를 요구할 수 있습니다. 앱의 설정·문의 및 신고 메뉴 또는 아래 개인정보 담당자에게 요청할 수 있습니다.</p>\n<p>회사는 본인 확인 후 관계 법령에서 정한 기간 안에 처리 결과를 알립니다. 법정대리인은 관계 법령이 허용하는 범위에서 이용자의 권리를 행사할 수 있습니다.</p>\n<p>회원 탈퇴는 설정 화면에서 요청할 수 있으며, 법정 보존 의무가 있는 정보는 해당 기간이 지난 뒤 삭제합니다.</p>\n<h2>8. 자동화된 결정과 AI 분석</h2>\n<p>회사는 모임 조건과 공간 규칙 비교, 조정 경로 안내, 이미지 기반 공간 복원 보조 검토, 리뷰 분석과 룰 변경 제안에 자동화된 분석을 사용할 수 있습니다.</p>\n<p>분석에는 모임 조건, 공간 규칙, 이용·조정 이력, 리뷰와 제출 이미지가 사용될 수 있습니다.</p>\n<p>룰 변경과 최종 보완 판단에는 공간 제공자 또는 운영자의 검토가 포함됩니다.</p>\n<p>자동화된 결정이 이용자의 권리 또는 의무에 중대한 영향을 주는 경우 이용자는 결정의 주요 기준과 처리 과정에 대한 설명, 의견 반영 검토 또는 사람의 재검토를 요청할 수 있습니다.</p>\n<p>요청 방법: 앱 문의 및 신고 → 개인정보·자동화된 결정 또는 [필수 입력: 담당 이메일]</p>\n<h2>9. 행태정보와 분석 도구</h2>\n<p>회사는 서비스 이용 현황과 오류를 분석하기 위해 앱 화면·버튼 이용 기록, 기기 정보와 오류 기록을 수집할 수 있습니다. 광고 목적의 추적을 사용하는 경우 수집 항목, 도구 제공자, 거부 방법을 별도로 공개하고 필요한 동의를 받습니다.</p>\n<p>현재 사용하는 분석 도구: [필수 입력: 예시 GA4/Firebase 또는 해당 없음]</p>\n<p>10. 안전성 확보 조치</p>\n<p>회사는 개인정보 보호를 위해 접근 권한 최소화, 접속 기록 관리, 전송·저장 구간 암호화, 취약점 점검, 임직원 교육과 수탁자 관리를 실시합니다.</p>\n<p>11. 개인정보 보호책임자와 문의처</p>\n<p>개인정보처리자: [필수 입력: 운영 법인명]</p>\n<p>개인정보 보호책임자: [필수 입력: 이름·직책]</p>\n<p>담당 부서: [필수 입력]</p>\n<p>이메일: [필수 입력]</p>\n<p>전화번호: [필수 입력]</p>\n<p>주소: [필수 입력]</p>\n<p>개인정보 침해에 대한 상담이나 분쟁 조정이 필요한 경우 아래 기관에 문의할 수 있습니다.</p>\n<p>개인정보침해 신고센터: 국번 없이 118</p>\n<p>개인정보분쟁조정위원회: 1833-6972</p>\n<p>12. 방침 변경</p>\n<p>이 방침의 내용이 변경되면 시행일과 변경 사항을 앱 또는 서비스 공지에서 알립니다. 이용자의 권리에 중요한 영향을 주는 변경은 충분한 기간을 두고 알립니다.</p>\n<p>부칙</p>\n<p>이 개인정보처리방침은 2026년 10월 1일부터 시행합니다.</p>\n<table><tbody><tr><td>구분</td><td>처리 목적</td><td>처리 항목</td></tr><tr><td>회원가입·로그인</td><td>회원 식별, 계정 생성, 로그인, 공지와 문의 대응</td><td>이메일, SNS 연동 식별값, 닉네임, 가입·동의 이력</td></tr><tr><td>프로필</td><td>활동 지역과 관심사에 따른 서비스 제공</td><td>활동 지역, 자기소개, 소속, 프로필 사진, 관심 분야, 역할 참여 의사</td></tr><tr><td>재능 검증</td><td>재능 확인과 검증 배지 제공</td><td>재능 정보, 자격증·수료증·학위증, 포트폴리오, 검증 의견</td></tr><tr><td>공간 등록·검증</td><td>공간 정보 제공, 운영 권한 확인</td><td>등록자 정보, 공간명·주소·사진·시설·운영 조건, 소유·관리 권한 증빙, 검증 의견</td></tr><tr><td>모임 제안·참여</td><td>모임 운영, 참여 신청, 연락과 안전 관리</td><td>이름, 연락처, 이메일, 신청 메시지, 모임·공간·일정·참여 상태</td></tr><tr><td>예약·결제·환불</td><td>계약 이행, 금액 결제와 환불, 영수증 제공</td><td>주문번호, 예약 정보, 결제 금액·상태·일시, 결제수단의 마스킹 정보, PG 거래 식별값</td></tr><tr><td>현장 이용·트러스트</td><td>출입·참여 확인, 이슈 처리, 책임 이행과 분쟁 대응</td><td>QR 체크인·체크아웃, 이용 시간, 이슈·조치 내역, 리뷰, 복원 사진, 증명 패키지, 신뢰도·배지, 피어 검토와 룰 변경 기록</td></tr><tr><td>서비스 운영·보안</td><td>장애 대응, 부정 이용 방지, 품질 개선</td><td>IP 주소, 기기·OS·앱 버전, 접속·이용 로그, 오류 기록, 푸시 알림 식별값</td></tr><tr><td>위치 기능</td><td>현재 위치 기반 지도 표시와 주변 공간·모임 탐색</td><td>단말기 위치정보. 위치 권한을 허용한 경우에만 처리</td></tr></tbody></table>\n<table><tbody><tr><td>정보</td><td>보유 기간</td></tr><tr><td>회원 계정·프로필</td><td>회원 탈퇴 시까지</td></tr><tr><td>공간·모임·검증·트러스트 기록</td><td>서비스 제공과 분쟁 대응에 필요한 기간. 구체적인 내부 보유 기간은 [필수 입력]</td></tr><tr><td>표시·광고 기록</td><td>6개월</td></tr><tr><td>계약 또는 청약철회 기록</td><td>5년</td></tr><tr><td>대금결제와 서비스 공급 기록</td><td>5년</td></tr><tr><td>소비자 불만 또는 분쟁처리 기록</td><td>3년</td></tr><tr><td>접속 기록</td><td>3개월 또는 관계 법령상 필요한 기간</td></tr></tbody></table>\n<table><tbody><tr><td>제공받는 자</td><td>제공 목적</td><td>제공 항목</td><td>보유 기간</td></tr><tr><td>해당 모임 제안자</td><td>참여 신청 확인, 모임 연락과 운영</td><td>이름, 연락처, 이메일, 신청 메시지, 참여 상태</td><td>모임 종료와 분쟁 처리 완료 시까지 또는 법정 보존 기간</td></tr><tr><td>해당 공간 제공자</td><td>예약 확인, 공간 이용과 최종 검수</td><td>예약자·모임 정보, 이용 일시, 승인 조건, 체크인·체크아웃, 증명·보완 자료</td><td>공간 이용과 분쟁 처리 완료 시까지 또는 법정 보존 기간</td></tr><tr><td>선택한 피어그룹 구성원</td><td>조정안과 검증 요청의 검토</td><td>모임·공간 조건, 조정 쟁점, 제출 의견. 불필요한 연락처는 제외</td><td>검토 완료와 분쟁 처리 완료 시까지</td></tr></tbody></table>\n<table><tbody><tr><td>수탁자</td><td>위탁 업무</td></tr><tr><td>Amazon Web Services AWS</td><td>서울 리전(ap-northeast-2)의 Amazon ECS·Aurora PostgreSQL RDS·S3 기반 서비스 인프라 운영, 데이터베이스 및 첨부파일 보관, Amazon SES 기반 이메일 발송</td></tr><tr><td>Google Firebase Cloud Messaging FCM</td><td>푸시 알림 발송과 발송 결과 처리</td></tr><tr><td>오투플러스 외부 결제 서비스</td><td>결제 준비·승인·조회 및 환불 처리</td></tr><tr><td>AuthLedger</td><td>DID·VC 발급·검증, 이용 증명과 공간 계약 관련 인증 처리</td></tr><tr><td>API&D</td><td>공간 검색·추천, 공간·리뷰·룰 변경 분석 및 이미지 기반 공간 상태 검토 보조</td></tr><tr><td>Google Cloud Vision API</td><td>공간·재능 검증 제출서류의 OCR 자동 검토 보조</td></tr></tbody></table>\n<table><tbody><tr><td>이전받는 자·연락처</td><td>이전 국가</td><td>이전 항목</td><td>목적</td><td>시점·방법</td><td>보유 기간</td></tr><tr><td>[필수 입력 또는 해당 없음]</td><td>[필수 입력]</td><td>[필수 입력]</td><td>[필수 입력]</td><td>[필수 입력]</td><td>[필수 입력]</td></tr></tbody></table>', 'is_required': True, 'is_active': True, 'sort_order': 20, 'metadata': {'document_type': 'PRIVACY_POLICY', 'version': '1.0', 'announced_at': '2026-09-16', 'effective_at': '2026-10-01', 'content_url': '/api/terms/settings#settings_privacy_policy_v1'}}, {'term_key': 'settings_location_terms_v1', 'term_type': 'CONTRACT_STANDARD', 'category': 'LOCATION_TERMS', 'title': '위쉐어링 위치기반서비스 이용약관', 'content': '<p>위쉐어링 위치기반서비스 이용약관</p>\n<p>버전: v1.0</p>\n<p>공고일: 2026년 9월 16일</p>\n<p>시행 예정일: 2026년 10월 1일</p>\n<p>적용 조건: 위쉐어링 서버가 개인위치정보를 수집·이용하는 경우</p>\n<p>단말기 안에서 지도 중심만 이동하고 위치가 서버로 전송되지 않는 구조라면 이 약관의 적용 필요성을 별도로 검토합니다. 배포 전 회사 정보와 실제 위치 처리 구조를 반드시 확인해야 합니다.</p>\n<h3>제1조 목적</h3>\n<p>이 약관은 [위쉐어링 운영 법인명](이하 회사)이 제공하는 위쉐어링 위치기반서비스와 관련하여 회사와 이용자의 권리, 의무 및 책임을 정합니다.</p>\n<h3>제2조 회사 정보</h3>\n<p>상호: [필수 입력]</p>\n<p>대표자: [필수 입력]</p>\n<p>주소: [필수 입력]</p>\n<p>전화번호: [필수 입력]</p>\n<p>이메일: [필수 입력]</p>\n<p>위치정보관리책임자: [필수 입력: 이름·직책·연락처]</p>\n<h3>제3조 서비스 내용</h3>\n<p>회사는 이용자의 현재 위치를 이용해 다음 서비스를 제공합니다.</p>\n<p>현재 위치를 기준으로 지도 중심 표시</p>\n<p>주변 공간과 모임의 검색·추천</p>\n<p>이용자가 선택한 활동 지역과 현재 위치를 활용한 탐색 편의 제공</p>\n<p>회사는 이용자의 위치를 다른 회원에게 실시간으로 공개하지 않습니다. 제3자 제공 기능을 추가하는 경우 사전에 제공받는 자, 제공 목적과 항목을 알리고 별도 동의를 받습니다.</p>\n<h3>제4조 위치정보의 수집과 이용</h3>\n<p>회사는 이용자가 단말기의 위치 권한을 허용한 경우에만 개인위치정보를 처리합니다.</p>\n<p>수집 방법은 GPS, Wi-Fi, 기지국 정보 등 단말기 운영체제가 제공하는 방식입니다.</p>\n<p>위치 권한을 거부해도 기본 서비스는 이용할 수 있으나 현재 위치 기반 지도와 주변 추천 기능이 제한될 수 있습니다.</p>\n<p>회사는 서비스 제공에 필요한 최소 범위에서만 위치정보를 이용합니다.</p>\n<h3>제5조 보유와 파기</h3>\n<p>현재 위치 좌표는 주변 검색 결과를 제공한 뒤 즉시 파기하고 별도 저장하지 않는 것을 원칙으로 합니다.</p>\n<p>위치정보 이용·제공사실 확인자료는 관계 법령과 회사 정책에 따라 6개월간 보관합니다. 이 자료에는 정확한 위치 좌표를 포함하지 않습니다.</p>\n<p>실제 시스템이 위치 이력이나 좌표를 저장한다면 저장 목적과 기간을 이 조에 구체적으로 추가하고 별도 동의를 받아야 합니다.</p>\n<h3>제6조 이용자의 권리</h3>\n<p>이용자는 언제든지 위치정보 이용 동의의 전부 또는 일부를 철회할 수 있으며, 위치정보 이용·제공 사실의 확인과 정정을 요구할 수 있습니다.</p>\n<p>동의 철회는 다음 방법으로 할 수 있습니다.</p>\n<p>앱 설정에서 위치 권한 끄기</p>\n<p>단말기 운영체제 설정에서 위쉐어링의 위치 권한 해제</p>\n<p>앱 문의 및 신고 또는 회사 연락처를 통한 요청</p>\n<p>회사는 동의 철회 후 법정 보존 의무가 없는 개인위치정보를 지체 없이 파기합니다.</p>\n<h3>제7조 법정대리인의 권리</h3>\n<p>만 14세 미만 이용자 또는 보호가 필요한 이용자의 위치정보를 처리하는 경우 회사는 관계 법령에 따라 법정대리인의 동의를 받고 권리 행사 방법을 제공합니다. 위쉐어링이 만 14세 미만 가입을 허용하지 않는 경우 가입 기준을 서비스 화면에 명확히 표시합니다.</p>\n<h3>제8조 서비스 변경과 중단</h3>\n<p>회사는 위치기반서비스의 중요한 내용을 변경하거나 중단할 때 사전에 알립니다. 긴급한 장애나 안전상 사유가 있는 경우 사후에 알릴 수 있습니다.</p>\n<h3>제9조 손해배상과 분쟁</h3>\n<p>회사의 고의 또는 과실로 위치정보 관련 법령을 위반하여 이용자에게 손해가 발생한 경우 회사는 관계 법령에 따라 책임을 부담합니다. 분쟁이 해결되지 않으면 대한민국 법령과 민사소송법상 관할 기준을 적용합니다.</p>\n<p>부칙</p>\n<p>이 약관은 2026년 10월 1일부터 시행합니다.</p>', 'is_required': False, 'is_active': True, 'sort_order': 30, 'metadata': {'document_type': 'LOCATION_TERMS', 'version': '1.0', 'announced_at': '2026-09-16', 'effective_at': '2026-10-01', 'content_url': '/api/terms/settings#settings_location_terms_v1'}}]


def upgrade() -> None:
    op.create_table(
        "user_term_consents",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("term_id", sa.Integer(), nullable=False),
        sa.Column("term_key", sa.String(length=100), nullable=False),
        sa.Column("document_type", sa.String(length=50), nullable=False),
        sa.Column("document_version", sa.String(length=30), nullable=False),
        sa.Column("consent_source", sa.String(length=50), nullable=False, server_default="settings"),
        sa.Column("consented_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("withdrawn_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["term_id"], ["terms.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_user_term_consents_user_active", "user_term_consents", ["user_id", "withdrawn_at"], unique=False)
    op.create_index("idx_user_term_consents_term", "user_term_consents", ["term_id"], unique=False)
    op.create_index("ix_user_term_consents_deleted_at", "user_term_consents", ["deleted_at"], unique=False)

    op.create_table(
        "rule_change_notification_deliveries",
        sa.Column("apind_proposal_id", sa.String(length=255), nullable=False),
        sa.Column("dml_proposal_id", sa.String(length=320), nullable=False),
        sa.Column("space_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("notification_id", sa.Integer(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["space_id"], ["spaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["notification_id"], ["push_notifications.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("apind_proposal_id", "user_id", name="uq_rule_change_notification_delivery"),
    )
    op.create_index("idx_rule_change_notification_delivery_proposal", "rule_change_notification_deliveries", ["apind_proposal_id"], unique=False)
    op.create_index("ix_rule_change_notification_deliveries_deleted_at", "rule_change_notification_deliveries", ["deleted_at"], unique=False)

    bind = op.get_bind()
    for document in DOCUMENTS:
        bind.execute(
            sa.text(
                """
                INSERT INTO terms (
                    term_key, locale, term_type, category, title, content,
                    is_required, is_active, sort_order, metadata_json,
                    created_at, updated_at
                ) VALUES (
                    :term_key, 'ko', :term_type, :category, :title, :content,
                    :is_required, :is_active, :sort_order, CAST(:metadata AS jsonb),
                    now(), now()
                )
                ON CONFLICT (term_key, locale) DO UPDATE SET
                    term_type = EXCLUDED.term_type,
                    category = EXCLUDED.category,
                    title = EXCLUDED.title,
                    content = EXCLUDED.content,
                    is_required = EXCLUDED.is_required,
                    is_active = EXCLUDED.is_active,
                    sort_order = EXCLUDED.sort_order,
                    metadata_json = EXCLUDED.metadata_json,
                    updated_at = now()
                """
            ),
            {
                **{key: value for key, value in document.items() if key != "metadata"},
                "metadata": __import__("json").dumps(document["metadata"], ensure_ascii=False),
            },
        )


def downgrade() -> None:
    op.execute(
        "DELETE FROM terms WHERE locale = 'ko' AND term_key IN "
        "('settings_service_terms_v1', 'settings_privacy_policy_v1', 'settings_location_terms_v1')"
    )
    op.drop_index("ix_rule_change_notification_deliveries_deleted_at", table_name="rule_change_notification_deliveries")
    op.drop_index("idx_rule_change_notification_delivery_proposal", table_name="rule_change_notification_deliveries")
    op.drop_table("rule_change_notification_deliveries")
    op.drop_index("ix_user_term_consents_deleted_at", table_name="user_term_consents")
    op.drop_index("idx_user_term_consents_term", table_name="user_term_consents")
    op.drop_index("idx_user_term_consents_user_active", table_name="user_term_consents")
    op.drop_table("user_term_consents")
