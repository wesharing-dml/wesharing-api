from __future__ import annotations

import argparse
import asyncio
import importlib
import logging
import pkgutil
import signal
from dataclasses import dataclass

from app.config.db import AsyncSessionLocal
import app.models as app_models

# 워커 단독 실행 시 SQLAlchemy relationship 문자열 해석을 위해
# app.models 하위 모듈을 모두 선로드한다.
for _, module_name, _ in pkgutil.iter_modules(app_models.__path__):
    if module_name != "__pycache__":
        importlib.import_module(f"app.models.{module_name}")

# 워커 단독 실행 시 SQLAlchemy relationship 문자열 해석을 위해 전체 모델 관계를 선로드한다.
import app.models.relationships  # noqa: F401
from app.services.request_diagnostics import install_log_safety
from app.services.talent_ocr_processing_service import process_due as retry_talent_ocr
from app.services.fcm_service import is_fcm_ready
from app.services.moderation_core import maintain_moderation
from app.services.push_notification_service import dispatch_pending_push_notifications
from app.services.space_verification_policy_service import expire_stale_space_verification_requests


logger = logging.getLogger("push_dispatch_worker")


@dataclass
class WorkerConfig:
    interval_sec: float
    batch_size: int
    once: bool


class PushDispatchWorker:
    def __init__(self, config: WorkerConfig):
        self.config = config
        self._stop_event = asyncio.Event()

    def request_stop(self) -> None:
        if not self._stop_event.is_set():
            logger.info("종료 신호를 받았습니다. 현재 루프를 마치고 종료합니다.")
            self._stop_event.set()

    async def run_once(self) -> int:
        async with AsyncSessionLocal() as session:
            await maintain_moderation(session)
            expired_count = await expire_stale_space_verification_requests(session)
            if expired_count:
                logger.info("공간 검증 만료 처리 완료: %d건", expired_count)
                await session.commit()
            await retry_talent_ocr(session, limit=1)
            sent_count = await dispatch_pending_push_notifications(session, limit=self.config.batch_size)
            await session.commit()
            return int(sent_count)

    async def run(self) -> None:
        if not is_fcm_ready():
            logger.warning(
                "FCM 설정이 준비되지 않았습니다. "
                "FCM_ENABLED, FCM_PROJECT_ID, FCM_CREDENTIALS_FILE/JSON 설정을 확인하세요."
            )

        logger.info(
            "푸시 디스패치 워커 시작 (interval=%.1fs, batch=%d, once=%s)",
            self.config.interval_sec,
            self.config.batch_size,
            self.config.once,
        )

        if self.config.once:
            sent = await self.run_once()
            logger.info("단일 실행 완료: 전송 성공 %d건", sent)
            return

        while not self._stop_event.is_set():
            try:
                sent = await self.run_once()
                logger.info("배치 실행 완료: 전송 성공 %d건", sent)
            except Exception:
                logger.exception("배치 실행 중 오류가 발생했습니다.")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.config.interval_sec)
            except TimeoutError:
                continue

        logger.info("푸시 디스패치 워커 종료")


def parse_args() -> WorkerConfig:
    parser = argparse.ArgumentParser(
        description="DB QUEUED 푸시 알림을 주기적으로 전송하는 워커",
    )
    parser.add_argument(
        "--interval-sec",
        type=float,
        default=5.0,
        help="루프 주기(초), 기본 5초",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=100,
        help="회차당 최대 처리 건수, 기본 100",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="한 번만 실행하고 종료",
    )
    args = parser.parse_args()
    return WorkerConfig(
        interval_sec=max(0.5, float(args.interval_sec)),
        batch_size=max(1, int(args.batch_size)),
        once=bool(args.once),
    )


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    )
    install_log_safety()


async def _amain(config: WorkerConfig) -> None:
    worker = PushDispatchWorker(config)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.request_stop)
        except NotImplementedError:
            # 일부 플랫폼/환경에서는 signal handler 등록이 불가할 수 있음
            pass

    await worker.run()


def main() -> None:
    configure_logging()
    config = parse_args()
    asyncio.run(_amain(config))


if __name__ == "__main__":
    main()
