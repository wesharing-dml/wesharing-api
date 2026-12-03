import json
import uuid
import logging
from datetime import datetime, timedelta, timezone
from cryptography.fernet import Fernet, InvalidToken

from ..config.base_config import config

logger = logging.getLogger(__name__)


class FernetCipher:
    """Fernet 암호화 유틸리티 클래스 (일반 암호화 및 1회용 토큰 지원)"""

    def __init__(self, key=None):
        """
        Args:
            key: Fernet 키 (bytes 또는 str). None일 경우 config.FERNET_KEY 사용
        """
        if key is None:
            key = config.FERNET_KEY

        if isinstance(key, str):
            key = key.encode("utf-8")

        self.key = key
        self.cipher_suite = Fernet(self.key)

    @classmethod
    def create_new_key(cls) -> str:
        """새로운 Fernet 키 생성"""
        return Fernet.generate_key().decode()

    def encrypt(self, plain_text: str | bytes) -> str:
        """일반 텍스트 암호화"""
        try:
            if not isinstance(plain_text, bytes):
                plain_text = plain_text.encode("utf-8")
            return self.cipher_suite.encrypt(plain_text).decode("utf-8")
        except Exception as e:
            logger.warning(f"Failed to encrypt: {e}")
            raise ValueError("Encryption failed")

    def decrypt(self, encrypted_text: str | bytes) -> str:
        """암호화된 텍스트 복호화"""
        try:
            if not isinstance(encrypted_text, bytes):
                encrypted_text = encrypted_text.encode("utf-8")
            return self.cipher_suite.decrypt(encrypted_text).decode("utf-8")
        except Exception as e:
            logger.warning(f"Failed to decrypt: {e}")
            raise ValueError("Decryption failed")

    def create_one_time_token(self, did_id: str, ttl_seconds: int = 30) -> str:
        """
        1회용 토큰 생성 (만료 시간 포함)

        Args:
            did_id: DID 식별자
            ttl_seconds: 토큰 유효 시간 (초)

        Returns:
            암호화된 1회용 토큰
        """
        payload = {
            "did_id": did_id,
            "nonce": str(uuid.uuid4()),
            "exp": (datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).timestamp(),
        }
        return self.cipher_suite.encrypt(json.dumps(payload).encode()).decode()

    def decode_one_time_token(self, token: str) -> dict:
        """
        1회용 토큰 복호화 및 검증

        Args:
            token: 암호화된 토큰

        Returns:
            복호화된 페이로드 (did_id, nonce, exp 포함)

        Raises:
            ValueError: 토큰이 유효하지 않거나 만료된 경우
        """
        try:
            decrypted = self.cipher_suite.decrypt(token.encode())
            payload = json.loads(decrypted)

            # 만료 시간 검증
            if datetime.now(timezone.utc).timestamp() > payload.get("exp", 0):
                raise ValueError("Token expired")

            return payload
        except InvalidToken:
            raise ValueError("Invalid token")
        except json.JSONDecodeError:
            raise ValueError("Invalid token format")
