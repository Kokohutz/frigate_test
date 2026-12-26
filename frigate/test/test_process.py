import multiprocessing as mp
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2

import frigate.__main__ as frigate_main
import frigate.log
from frigate.config import FrigateConfig
from frigate.util.process import FrigateProcess

ENV_KEY = "FRIGATE_TEST_PROCESS_ENV"


class ReportingProcess(FrigateProcess):
    def __init__(self, stop_event, result_queue):
        super().__init__(stop_event, 0, name="reporter", daemon=True)
        self.result_queue = result_queue

    def run(self) -> None:
        self.pre_run_setup()
        self.result_queue.put((os.environ.get(ENV_KEY), cv2.getNumThreads()))


def _run_main_and_report(result_queue) -> None:
    """Run frigate's main() with the config load and app faked out.

    Runs in a fresh interpreter so no earlier test has started the forkserver.
    """
    mp.set_start_method("forkserver", force=True)

    def load(**kwargs):
        os.environ[ENV_KEY] = "applied"
        return SimpleNamespace()

    def setup_logging(manager):
        frigate.log.log_listener = SimpleNamespace(queue=manager.Queue())

    class FakeApp:
        def __init__(self, config, manager, stop_event):
            self.stop_event = stop_event

        def start(self):
            child_queue = mp.Queue()
            process = ReportingProcess(self.stop_event, child_queue)
            process.start()
            environment, threads = child_queue.get(timeout=30)
            result_queue.put((environment, [cv2.getNumThreads(), threads]))
            process.join(timeout=10)

    try:
        with (
            patch.object(sys, "argv", ["frigate"]),
            patch.object(FrigateConfig, "load", load),
            patch("frigate.log.setup_logging", setup_logging),
            patch("frigate.app.FrigateApp", FakeApp),
        ):
            frigate_main.main()
    except Exception as err:
        result_queue.put(f"error: {err!r}")


class TestProcesses(unittest.TestCase):
    def test_what_main_sets_up_for_itself_and_worker_processes(self):
        ctx = mp.get_context("spawn")
        result_queue = ctx.Queue()
        runner = ctx.Process(target=_run_main_and_report, args=(result_queue,))
        runner.start()

        try:
            environment, threads = result_queue.get(timeout=60)
            # what loading the config sets reaches the worker processes
            self.assertEqual(environment, "applied")
            # OpenCV starts no threads, neither here nor there
            self.assertEqual(threads, [1, 1])
        finally:
            runner.join(timeout=10)

            if runner.is_alive():
                runner.terminate()
                runner.join()


if __name__ == "__main__":
    unittest.main()
