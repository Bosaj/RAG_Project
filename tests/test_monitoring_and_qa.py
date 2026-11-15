"""Monitoring, health probe, structured logging, and evaluation QA suite."""

from __future__ import annotations

import json
import logging
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from monitoring.health import check_liveness, check_readiness, get_health_status
from monitoring.logger import JsonFormatter, setup_logger
from monitoring.metrics import record_request, set_health_status, update_eval_metric
from scripts.eval_harness import run_evaluation


class TestMonitoringAndQA(unittest.TestCase):
    def test_liveness_and_readiness(self) -> None:
        self.assertIs(check_liveness(), True)
        self.assertIs(check_readiness(), True)

    def test_health_status(self) -> None:
        status = get_health_status()
        self.assertEqual(status["status"], "UP")
        self.assertEqual(status["service"], "RAG_Project")
        self.assertTrue(status["checks"]["liveness"])
        self.assertTrue(status["checks"]["readiness"])

    def test_eval_harness(self) -> None:
        results = run_evaluation()
        self.assertEqual(results["status"], "PASSED")
        self.assertIn("quality_index", results["metrics"])
        self.assertIn("p95_latency_ms", results["metrics"])
        self.assertGreater(results["metrics"]["cache_hit_ratio"], 0.9)

    def test_structured_logging_and_metrics(self) -> None:
        record = logging.LogRecord(
            name="rag.qa",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="rag health ping",
            args=(),
            exc_info=None,
        )
        parsed = json.loads(JsonFormatter().format(record))
        self.assertEqual(parsed["level"], "INFO")
        self.assertEqual(parsed["message"], "rag health ping")

        logger = setup_logger("rag.qa.probe")
        self.assertGreaterEqual(len(logger.handlers), 1)
        record_request("POST", "/api/v1/nlp/index/search/1", "200", 0.012)
        update_eval_metric("faithfulness", 0.94)
        set_health_status(True)


if __name__ == "__main__":
    unittest.main()
