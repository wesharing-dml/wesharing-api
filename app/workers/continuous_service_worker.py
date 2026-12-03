from __future__ import annotations

import argparse
import asyncio
import logging
import signal
from app.services.request_diagnostics import install_log_safety
from dataclasses import dataclass

from app.services.external_api_logging import external_call_worker
from app.workers.event_lifecycle_worker import EventLifecycleWorker, WorkerConfig as LifecycleWorkerConfig
from app.workers.push_dispatch_worker import PushDispatchWorker, WorkerConfig as PushWorkerConfig
from app.workers.rule_change_current_worker import RuleChangeCurrentWorker, WorkerConfig as RuleChangeWorkerConfig


logger = logging.getLogger("continuous_service_worker")


@dataclass(frozen=True)
class WorkerServiceConfig:
    push_interval_sec: float
    lifecycle_interval_sec: float
    rule_change_interval_sec: float
    push_batch_size: int
    lifecycle_batch_size: int
    rule_change_batch_size: int
    rule_change_max_spaces: int


class ContinuousWorkerService:
    """Run scheduled maintenance work inside one long-lived ECS task.

    The previous EventBridge configuration starts independent ECS tasks every
    minute. Keeping the cadence here avoids repeated image pulls and task startup
    cost while preserving the existing worker implementations.
    """

    def __init__(self, config: WorkerServiceConfig):
        self.config = config
        self._stop_event = asyncio.Event()
        self._push_worker = PushDispatchWorker(
            PushWorkerConfig(
                interval_sec=config.push_interval_sec,
                batch_size=config.push_batch_size,
                once=True,
            )
        )
        self._lifecycle_worker = EventLifecycleWorker(
            LifecycleWorkerConfig(
                interval_sec=config.lifecycle_interval_sec,
                batch_size=config.lifecycle_batch_size,
                once=True,
            )
        )
        self._rule_change_worker = RuleChangeCurrentWorker(
            RuleChangeWorkerConfig(
                interval_sec=config.rule_change_interval_sec,
                batch_size=config.rule_change_batch_size,
                max_spaces=config.rule_change_max_spaces,
                once=True,
            )
        )

    def request_stop(self) -> None:
        if not self._stop_event.is_set():
            logger.info("종료 신호를 받았습니다. 진행 중인 배치를 마친 뒤 종료합니다.")
            self._stop_event.set()

    async def _run_periodically(self, name: str, interval_sec: float, operation) -> None:
        while not self._stop_event.is_set():
            token = external_call_worker.set(name)
            try:
                result = await operation()
                logger.info("%s 배치 완료: %s", name, result)
            except Exception:
                logger.exception("%s 배치 실행 중 오류가 발생했습니다.", name)
            finally:
                external_call_worker.reset(token)

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval_sec)
            except TimeoutError:
                continue

    async def run(self) -> None:
        logger.info(
            "상시 워커 서비스 시작 (push=%.1fs, lifecycle=%.1fs, rule_change=%.1fs)",
            self.config.push_interval_sec,
            self.config.lifecycle_interval_sec,
            self.config.rule_change_interval_sec,
        )
        await asyncio.gather(
            self._run_periodically("push_dispatch", self.config.push_interval_sec, self._push_worker.run_once),
            self._run_periodically("event_lifecycle", self.config.lifecycle_interval_sec, self._lifecycle_worker.run_once),
            self._run_periodically("rule_change_current", self.config.rule_change_interval_sec, self._rule_change_worker.run_once),
        )


def parse_args() -> WorkerServiceConfig:
    parser = argparse.ArgumentParser(
        description="푸시, 이벤트 라이프사이클, 룰 변경 동기화를 상시 실행하는 ECS 워커",
    )
    parser.add_argument("--push-interval-sec", type=float, default=5.0)
    parser.add_argument("--lifecycle-interval-sec", type=float, default=60.0)
    parser.add_argument("--rule-change-interval-sec", type=float, default=300.0)
    parser.add_argument("--push-batch-size", type=int, default=200)
    parser.add_argument("--lifecycle-batch-size", type=int, default=500)
    parser.add_argument("--rule-change-batch-size", type=int, default=50)
    parser.add_argument("--rule-change-max-spaces", type=int, default=500)
    args = parser.parse_args()
    return WorkerServiceConfig(
        push_interval_sec=max(0.5, args.push_interval_sec),
        lifecycle_interval_sec=max(1.0, args.lifecycle_interval_sec),
        rule_change_interval_sec=max(30.0, args.rule_change_interval_sec),
        push_batch_size=max(1, args.push_batch_size),
        lifecycle_batch_size=max(1, args.lifecycle_batch_size),
        rule_change_batch_size=max(1, args.rule_change_batch_size),
        rule_change_max_spaces=max(1, args.rule_change_max_spaces),
    )


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    )
    install_log_safety()


async def _amain() -> None:
    service = ContinuousWorkerService(parse_args())
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, service.request_stop)
        except NotImplementedError:
            pass
    await service.run()


def main() -> None:
    configure_logging()
    asyncio.run(_amain())


if __name__ == "__main__":
    main()
