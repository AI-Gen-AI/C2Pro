"""Regression tests for the synthetic Gate 0 generator CLI."""

import csv
import datetime as dt
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from unittest.mock import patch

import generate_gate0 as gate0
from pypdf import PdfReader


class FixtureOutputTests(unittest.TestCase):
    def test_default_keeps_committed_fixture_location(self):
        self.assertEqual(gate0.fixture_output_dir(gate0.HERE, create=False), gate0.HERE)

    def test_temp_root_is_not_an_output_directory(self):
        with self.assertRaisesRegex(ValueError, "subdirectory"):
            gate0.fixture_output_dir(Path(gettempdir()), create=False)

    def test_check_does_not_create_a_missing_baseline_directory(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp, "not-created").resolve()
            self.assertEqual(gate0.fixture_output_dir(output, create=False), output)
            self.assertFalse(output.exists())

    def test_custom_output_must_stay_under_temp_root(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp, "temp").resolve()
            root.mkdir()
            outside = root.parent / "outside"
            with (
                patch.object(gate0.tempfile, "gettempdir", return_value=str(root)),
                self.assertRaisesRegex(ValueError, "subdirectory"),
            ):
                gate0.fixture_output_dir(outside, create=True)
            self.assertFalse(outside.exists())

    def test_existing_output_must_be_regular(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp).resolve()
            (output / gate0.CONTRACT_PDF).mkdir()
            with self.assertRaisesRegex(ValueError, "regular"):
                gate0.fixture_output_dir(output, create=False)

    def test_pilot_cli_preserves_contract_clauses_and_schedule(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp, "pilot")
            commencement = dt.date(2027, 4, 19)
            command = [
                sys.executable,
                str(gate0.HERE / "generate_gate0.py"),
                "--commencement",
                commencement.isoformat(),
                "--out",
                str(output),
            ]
            subprocess.run(command, check=True, capture_output=True, text=True)
            self.assertEqual(
                {entry.name for entry in output.iterdir()}, set(gate0.OUTPUTS)
            )
            pages = PdfReader(output / gate0.CONTRACT_PDF).pages
            text = " ".join(" ".join(page.extract_text().split()) for page in pages)
            self.assertIn("20.1 Deadline for Commencement Date is 2027-04-19.", text)
            self.assertIn(
                "20.7 The Contractor shall deliver the acceptance record within 30 days from the Taking-Over Certificate.",
                text,
            )
            with (output / gate0.SCHEDULE_CSV).open(
                encoding="utf-8", newline=""
            ) as stream:
                taking_over = next(
                    row for row in csv.reader(stream) if row[1] == "Taking-Over"
                )
            expected = commencement + dt.timedelta(days=gate0.SCHEDULE_TAKING_OVER_DAY)
            self.assertEqual(taking_over[7], expected.isoformat())
            check = subprocess.run(
                [*command, "--check"], check=True, capture_output=True, text=True
            )
            self.assertEqual(
                check.stdout.count("(matches committed)"), len(gate0.OUTPUTS)
            )
