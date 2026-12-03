from __future__ import annotations

import argparse
import asyncio
import importlib
import logging
import pkgutil
import signal
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config.base_config import config as app_config
from app.config.db import AsyncSessionLocal
import app.models as app_models

# 워커 단독 실행 시 SQLAlchemy relationship 문자열 해석을 위해
# app.models 하위 모듈을 모두 선로드한다.
for _, module_name, _ in pkgutil.iter_modules(app_models.__path__):
    if module_name != "__pycache__":
        importlib.import_module(f"app.models.{module_name}")

import app.models.relationships  # noqa: F401
from app.models.spaces import Space
from app.services.rule_change_apind_service import fetch_and_store_current_for_spaces
from app.services.operating_history_service import refresh_proposals, purge_expired, process_outbox


logger = logging.getLogger("rule_change_current_worker")


@dataclass
class WorkerConfig:
    interval_sec: float
    batch_size: int
    max_spaces: int
    once: bool


class RuleChangeCurrentWorker:
    def __init__(self, config: WorkerConfig):
        self.config = config
        self._stop_event = asyncio.Event()

    def request_stop(self) -> None:
        if not self._stop_event.is_set():
            logger.info("종료 신호를 받았습니다. 현재 루프를 마치고 종료합니다.")
            self._stop_event.set()

    async def run_once(self) -> dict[str, int]:
        if not app_config.SLM_API_URL:
            logger.warning("SLM_API_URL이 비어 있어 규칙 변경 제안(current) 조회를 건너뜁니다.")

        async with AsyncSessionLocal() as session:
            await purge_expired(session)
            await session.commit()
            await process_outbox(session)
            stmt = (
                select(Space)
                .where(
                    Space.deleted_at.is_(None),
                    Space.status == "completed",
                    Space.space_id.is_not(None),
                )
                .options(selectinload(Space.space_rule_sets))
                .order_by(Space.updated_at.desc(), Space.id.desc())
                .limit(self.config.max_spaces)
            )
            # Keep the recent-space selection, but acquire batch locks in ID order.
            spaces = sorted((await session.execute(stmt)).scalars().unique().all(), key=lambda space: space.id)
            stored_count = 0
            for start in range(0, len(spaces), self.config.batch_size):
                batch = spaces[start : start + self.config.batch_size]
                stored = await fetch_and_store_current_for_spaces(session, batch) if app_config.SLM_API_URL else []
                stored_count += len(stored)
                for space in batch:
                    if not space.space_rule_sets:
                        continue
                    # refresh_proposals owns the locks; do not acquire them twice.
                    await refresh_proposals(session, space, space.space_rule_sets[0])
                await session.commit()
            return {"checked_spaces": len(spaces), "stored_proposals": stored_count, "skipped": 0}

    async def run(self) -> None:
        logger.info(
            "룰 변경 current 조회 워커 시작 (interval=%.1fs, batch=%d, max_spaces=%d, once=%s)",
            self.config.interval_sec,
            self.config.batch_size,
            self.config.max_spaces,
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
                logger.exception("룰 변경 current 조회 배치 실행 중 오류가 발생했습니다.")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.config.interval_sec)
            except TimeoutError:
                continue

        logger.info("룰 변경 current 조회 워커 종료")


def parse_args() -> WorkerConfig:
    parser = argparse.ArgumentParser(
        description="SLM current 룰 변경 제안을 주기적으로 조회해 DML 캐시에 저장하는 워커",
    )
    parser.add_argument("--interval-sec", type=float, default=300.0, help="루프 주기(초), 기본 300초")
    parser.add_argument("--batch-size", type=int, default=50, help="APIND bulk 조회 배치 크기, 기본 50")
    parser.add_argument("--max-spaces", type=int, default=500, help="회차당 최대 조회 공간 수, 기본 500")
    parser.add_argument("--once", action="store_true", help="한 번만 실행하고 종료")
    args = parser.parse_args()
    return WorkerConfig(
        interval_sec=max(30.0, float(args.interval_sec)),
        batch_size=max(1, int(args.batch_size)),
        max_spaces=max(1, int(args.max_spaces)),
        once=bool(args.once),
    )


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    )


async def _amain(config: WorkerConfig) -> None:
    worker = RuleChangeCurrentWorker(config)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.request_stop)
        except NotImplementedError:
            pass

    await worker.run()


def main() -> None:
    configure_logging()
    asyncio.run(_amain(parse_args()))


if __name__ == "__main__":
    main()
