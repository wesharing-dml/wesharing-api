from __future__ import annotations

import argparse
import asyncio
import importlib
import logging
import pkgutil
import signal
from dataclasses import dataclass

import app.models as app_models

# 워커 단독 실행 시 SQLAlchemy relationship 문자열 해석을 위해
# app.models 하위 모듈을 모두 선로드한다.
for _, module_name, _ in pkgutil.iter_modules(app_models.__path__):
    if module_name != "__pycache__":
        importlib.import_module(f"app.models.{module_name}")

import app.models.relationships  # noqa: F401, E402
from app.services.space_sync_service import retry_abnormal_space_syncs  # noqa: E402


logger = logging.getLogger("space_sync_retry_worker")


@dataclass
class WorkerConfig:
    interval_sec: float
    batch_size: int
    once: bool


class SpaceSyncRetryWorker:
    def __init__(self, config: WorkerConfig):
        self.config = config
        self._stop_event = asyncio.Event()

    def request_stop(self) -> None:
        if not self._stop_event.is_set():
            logger.info("종료 신호를 받았습니다. 현재 루프를 마치고 종료합니다.")
            self._stop_event.set()

    async def run_once(self) -> dict[str, int]:
        return await retry_abnormal_space_syncs(limit=self.config.batch_size, trigger="retry_worker")

    async def run(self) -> None:
        logger.info(
            "공간 동기화 재시도 워커 시작 (interval=%.1fs, batch=%d, once=%s)",
            self.config.interval_sec,
            self.config.batch_size,
            self.config.once,
        )

        if self.config.once:
            result = await self.run_once()
            logger.info("단일 실행 완료: %s", result)
            return

        while not self._stop_event.is_set():
            try:
                result = await self.run_once()
                logger.info("배치 실행 완료: %s", result)
            except Exception:
                logger.exception("공간 동기화 재시도 중 오류가 발생했습니다.")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.config.interval_sec)
            except TimeoutError:
                continue

        logger.info("공간 동기화 재시도 워커 종료")


def parse_args() -> WorkerConfig:
    parser = argparse.ArgumentParser(
        description="APind 비정상 동기화(PENDING/FAILED/RETRYING) 공간을 주기적으로 재시도하는 워커",
    )
    parser.add_argument(
        "--interval-sec",
        type=float,
        default=30.0,
        help="루프 주기(초), 기본 30초",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="회차당 최대 재시도 건수, 기본 50",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="한 번만 실행하고 종료",
    )
    args = parser.parse_args()
    return WorkerConfig(
        interval_sec=max(1.0, float(args.interval_sec)),
        batch_size=max(1, int(args.batch_size)),
        once=bool(args.once),
    )


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    )


async def _amain(config: WorkerConfig) -> None:
    worker = SpaceSyncRetryWorker(config)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.request_stop)
        except NotImplementedError:
            pass

    await worker.run()


def main() -> None:
    configure_logging()
    config = parse_args()
    asyncio.run(_amain(config))


if __name__ == "__main__":
    main()
