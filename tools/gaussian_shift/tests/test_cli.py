"""Integration tests for the compiled gsig command (no Python deps)."""

import argparse
import math
from pathlib import Path
from statistics import NormalDist
import subprocess
import sys
import unittest


BINARY = Path(__file__).resolve().parents[3] / "bin" / "gsig"


class GaussianShiftTests(unittest.TestCase):
    def invoke(self, *arguments):
        return subprocess.run(
            [str(BINARY), *map(str, arguments)], capture_output=True, text=True
        )

    def calculate(self, sigma=1, offset=0, displacement=0.01, code=0):
        process = self.invoke(
            "-s", sigma, "-o", offset, "-d", displacement
        )
        self.assertEqual(process.returncode, code, process.stderr)
        metadata = {}
        rows = {}
        for line in process.stdout.splitlines():
            if ": " in line:
                key, value = line.split(": ", 1)
                metadata[key] = float(value)
            elif line.startswith(("increasing ", "decreasing ")):
                direction, target, sigma_delta, seconds_delta = line.split()
                rows[direction] = {
                    "target": float(target),
                    "sigma": None if sigma_delta == "unavailable" else float(sigma_delta),
                    "seconds": None if seconds_delta == "unavailable" else float(seconds_delta),
                }
        self.assertEqual(set(rows), {"increasing", "decreasing"})
        if code == 0:
            self.assertEqual(process.stderr, "")
        return metadata, rows

    def assertClose(self, actual, expected):
        self.assertTrue(
            math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-10),
            f"{actual!r} != {expected!r}",
        )

    def test_reference_values(self):
        normal = NormalDist()
        for offset, displacement in [
            (0, 0.01), (0.1, 0.01), (-0.1, 0.1), (0.4, 0.05),
            (-0.4, 0.05), (0.49, 0.001), (-0.49, 0.001),
            (0.499999, 0.0000001), (0.2, 0.25),
        ]:
            with self.subTest(offset=offset, displacement=displacement):
                metadata, rows = self.calculate(offset=offset, displacement=displacement)
                p0 = 0.5 + offset
                z0 = normal.inv_cdf(p0)
                self.assertClose(metadata["observation_cdf"], p0)
                self.assertClose(metadata["observation_sigma"], z0)
                for direction, sign in [("increasing", 1), ("decreasing", -1)]:
                    expected = normal.inv_cdf(p0 + sign * displacement) - z0
                    self.assertClose(rows[direction]["target"], p0 + sign * displacement)
                    self.assertClose(rows[direction]["sigma"], expected)
                    self.assertClose(rows[direction]["seconds"], expected)

    def test_center_symmetry_and_one_sigma(self):
        for displacement, expected in [(0.01, 0.02506890825871106),
                                       (0.3413447460685429, 1.0)]:
            with self.subTest(displacement=displacement):
                _, rows = self.calculate(displacement=displacement)
                self.assertClose(rows["increasing"]["sigma"], expected)
                self.assertClose(rows["decreasing"]["sigma"], -expected)

    def test_zero_displacement(self):
        for offset in [0, 0.4, -0.49]:
            with self.subTest(offset=offset):
                _, rows = self.calculate(offset=offset, displacement=0)
                for row in rows.values():
                    self.assertEqual(row["sigma"], 0)
                    self.assertEqual(row["seconds"], 0)

    def test_asymmetry_and_reflection(self):
        _, positive = self.calculate(offset=0.4, displacement=0.05)
        _, negative = self.calculate(offset=-0.4, displacement=0.05)
        self.assertGreater(positive["increasing"]["sigma"],
                           abs(positive["decreasing"]["sigma"]))
        self.assertClose(positive["increasing"]["sigma"],
                         -negative["decreasing"]["sigma"])
        self.assertClose(positive["decreasing"]["sigma"],
                         -negative["increasing"]["sigma"])

    def test_sigma_scales_seconds_only(self):
        _, unit = self.calculate(offset=0.4, displacement=0.05)
        for sigma in [1e-12, 2, 1e12]:
            with self.subTest(sigma=sigma):
                _, scaled = self.calculate(sigma=sigma, offset=0.4, displacement=0.05)
                for direction in unit:
                    self.assertEqual(scaled[direction]["sigma"], unit[direction]["sigma"])
                    # Divide back to seconds at unit sigma so the absolute
                    # tolerance cannot conceal errors at picosecond scales.
                    self.assertClose(scaled[direction]["seconds"] / sigma,
                                     unit[direction]["sigma"])

    def test_infinite_endpoints(self):
        _, rows = self.calculate(displacement=0.5)
        self.assertEqual(rows["increasing"]["sigma"], math.inf)
        self.assertEqual(rows["decreasing"]["sigma"], -math.inf)
        self.assertEqual(rows["increasing"]["seconds"], math.inf)
        self.assertEqual(rows["decreasing"]["seconds"], -math.inf)
        for offset, displacement, direction, expected in [
            (0.25, 0.25, "increasing", math.inf),
            (-0.25, 0.25, "decreasing", -math.inf),
            (0.4, 0.1, "increasing", math.inf),
            (-0.4, 0.1, "decreasing", -math.inf),
        ]:
            with self.subTest(offset=offset, displacement=displacement):
                _, rows = self.calculate(offset=offset, displacement=displacement)
                self.assertEqual(rows[direction]["sigma"], expected)

    def test_one_unavailable_direction(self):
        for offset, unavailable, available in [
            (0.49, "increasing", "decreasing"),
            (-0.49, "decreasing", "increasing"),
        ]:
            with self.subTest(offset=offset):
                _, rows = self.calculate(offset=offset, displacement=0.02)
                self.assertIsNone(rows[unavailable]["sigma"])
                self.assertIsNone(rows[unavailable]["seconds"])
                self.assertTrue(math.isfinite(rows[available]["sigma"]))
                target = rows[unavailable]["target"]
                self.assertTrue(target < 0 or target > 1)

    def test_neither_direction_available(self):
        for offset, displacement in [(0, 1), (0, 0.6), (0.2, 0.8)]:
            with self.subTest(offset=offset, displacement=displacement):
                _, rows = self.calculate(offset=offset, displacement=displacement, code=2)
                for row in rows.values():
                    self.assertIsNone(row["sigma"])
        process = self.invoke("--sigma", 1, "--offset", 0, "--displacement", 1)
        self.assertIn("neither direction", process.stderr)

    def test_equal_sign_syntax_and_negative_offset(self):
        process = self.invoke("--sigma=1e-12", "--offset=-0.1", "--displacement=0.01")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("observation_cdf: 0.4", process.stdout)

    def test_short_long_and_mixed_forms(self):
        long_form = self.invoke("--sigma", "1e-12", "--offset", "-0.1",
                                "--displacement", "0.01")
        self.assertEqual(long_form.returncode, 0, long_form.stderr)
        for arguments in [
            ["-s", "1e-12", "-o", "-0.1", "-d", "0.01"],
            ["-s", "1e-12", "--offset", "-0.1", "-d", "0.01"],
            ["--sigma=1e-12", "-o", "-0.1", "--displacement=0.01"],
            ["-d", "0.01", "-o", "-0.1", "-s", "1e-12"],
        ]:
            with self.subTest(arguments=arguments):
                process = self.invoke(*arguments)
                self.assertEqual(process.returncode, long_form.returncode)
                self.assertEqual(process.stdout, long_form.stdout)
                self.assertEqual(process.stderr, long_form.stderr)

    def test_duplicate_aliases(self):
        pairs = [("-s", "--sigma", "1"), ("-o", "--offset", "0"),
                 ("-d", "--displacement", "0.01")]
        for short, long, value in pairs:
            for first, second in [(short, long), (long, short), (short, short)]:
                with self.subTest(first=first, second=second):
                    process = self.invoke(first, value, second, value)
                    self.assertEqual(process.returncode, 2)
                    self.assertIn("duplicate option: " + second, process.stderr)
                    self.assertEqual(process.stdout, "")

    def test_missing_short_option_values(self):
        for arguments in [["-s"], ["-s", "1", "-o"],
                          ["-s", "1", "-o", "0", "-d"],
                          ["-s", "-o", "0", "-d", "0.01"]]:
            with self.subTest(arguments=arguments):
                process = self.invoke(*arguments)
                self.assertEqual(process.returncode, 2)
                self.assertIn("error:", process.stderr)
                self.assertEqual(process.stdout, "")

    def test_help(self):
        for flag in ["--help", "-h"]:
            with self.subTest(flag=flag):
                process = self.invoke(flag)
                self.assertEqual(process.returncode, 0)
                self.assertIn("Usage: gsig -s", process.stdout)
                for option in ["-s, --sigma", "-o, --offset", "-d, --displacement"]:
                    self.assertIn(option, process.stdout)
                self.assertIn("percentage point", process.stdout)
                self.assertEqual(process.stderr, "")

    def test_invalid_values(self):
        base = {"--sigma": "1", "--offset": "0", "--displacement": "0.01"}
        for flag, values in {
            "--sigma": ["0", "-1", "nan", "inf", "1e99999", "1e-99999"],
            "--offset": ["-0.5", "0.5", "1", "-1", "nan", "inf"],
            "--displacement": ["-0.01", "1.01", "nan", "inf", "1%", "junk", "0.1x", ""],
            "-s": ["0", "-1", "nan", "inf", "junk"],
            "-o": ["-0.5", "0.5", "nan", "junk"],
            "-d": ["-0.01", "1.01", "nan", "junk"],
        }.items():
            for value in values:
                with self.subTest(flag=flag, value=value):
                    inputs = dict(base)
                    canonical = {"-s": "--sigma", "-o": "--offset",
                                 "-d": "--displacement"}.get(flag, flag)
                    del inputs[canonical]
                    inputs[flag] = value
                    arguments = [item for pair in inputs.items() for item in pair]
                    process = self.invoke(*arguments)
                    self.assertEqual(process.returncode, 2, process.stderr)
                    self.assertIn(flag, process.stderr)
                    self.assertEqual(process.stdout, "")

    def test_argument_errors(self):
        valid = ["--sigma", "1", "--offset", "0", "--displacement", "0.01"]
        for arguments in [[], valid[:4], ["--sigma"], valid + ["--unknown", "1"],
                          valid + ["--sigma", "2"], valid + ["extra"],
                          ["--sigma", "--offset", "0", "--displacement", "0.01"]]:
            with self.subTest(arguments=arguments):
                process = self.invoke(*arguments)
                self.assertEqual(process.returncode, 2)
                self.assertIn("error:", process.stderr)
                self.assertEqual(process.stdout, "")

    def test_unresolvable_nonzero_displacement(self):
        process = self.invoke("--sigma", "1", "--offset", "0.4",
                              "--displacement", "1e-100")
        self.assertEqual(process.returncode, 1)
        self.assertIn("too small to resolve", process.stderr)
        self.assertEqual(process.stdout, "")

    def test_time_overflow_and_underflow(self):
        # long double commonly has either the extended/quad exponent range or
        # the double range. Probe with zero displacement to separate input-range
        # validation from overflow/underflow in the actual time calculation.
        for candidates, displacement in [
            (["1e4932", "1e308"], "0.49"),
            (["1e-4930", "1e-307"], "0.0001"),
        ]:
            for sigma in candidates:
                probe = self.invoke("--sigma", sigma, "--offset", "0",
                                    "--displacement", "0")
                if probe.returncode == 0:
                    break
            else:
                self.fail("no test value fits the platform's long double range")
            with self.subTest(sigma=sigma, displacement=displacement):
                process = self.invoke("--sigma", sigma, "--offset", "0",
                                      "--displacement", displacement)
                self.assertEqual(process.returncode, 1)
                self.assertIn("overflows or underflows", process.stderr)
                self.assertEqual(process.stdout, "")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--binary", type=Path, default=BINARY)
    options, remaining = parser.parse_known_args()
    BINARY = options.binary.resolve()
    unittest.main(argv=[sys.argv[0], *remaining])
