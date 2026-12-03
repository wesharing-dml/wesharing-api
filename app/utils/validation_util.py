import re


class ValidationUtil:
    """유틸리티 클래스 - 데이터 검증 관련 기능"""

    EMAIL_PATTERN = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")

    @classmethod
    def is_valid_email(cls, email: str) -> bool:
        """이메일 형식 검증"""
        if not email or not isinstance(email, str):
            return False
        return bool(cls.EMAIL_PATTERN.match(email.strip()))
