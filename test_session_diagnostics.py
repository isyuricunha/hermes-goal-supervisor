"""Regressions for bounded evidence delivery and goal-scoped telemetry."""
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from test_support import transaction
import test_progress
from test_core import judge_input


class SessionDiagnosticsTests(unittest.TestCase):
    pass

    def test_feedback_teaches_evidence_first_not_larger_reports(self):
        from progress import feedback_text
        hint=feedback_text("The final audit is incomplete")
        self.assertIn("3,500 characters",hint)
        self.assertIn("first 4,000",hint)
        self.assertIn("Fix real gaps",hint)
        self.assertIn("not just claims",hint)
        self.assertLess(len(feedback_text('"'*4000)),1700)
