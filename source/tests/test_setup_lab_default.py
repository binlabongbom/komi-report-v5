"""No live-device logins: exercise the local test-candidate allowlist."""
import unittest

from services.setup_lab_default import candidate


class LabFactoryCandidateTests(unittest.TestCase):
    def setUp(self):
        self.entry = {"host": "192.0.2.10", "serial": "LAB-TEST", "model": "KONICA MINOLTA bizhub C450i",
                      "tls_mode": "fingerprint", "tls_fingerprint": "a" * 64}
        self.env = {"KOMI_SETUP_LAB_PRINTER_HOST": "192.0.2.10", "KOMI_SETUP_LAB_PRINTER_SERIAL": "LAB-TEST",
                    "KOMI_SETUP_LAB_PRINTER_SHA256": "a" * 64,
                    "KOMI_SETUP_LAB_FACTORY_PASSWORD": "mock-candidate"}

    def test_disabled_unless_explicitly_configured(self):
        self.assertEqual(candidate(self.entry, {}), "")

    def test_accepts_only_matching_identity(self):
        self.assertEqual(candidate(self.entry, self.env), "mock-candidate")
        for field, value in {"host": "192.0.2.11", "serial": "OTHER", "model": "bizhub C550i",
                             "tls_mode": "insecure", "tls_fingerprint": "b" * 64, "is_virtual": True,
                             "password": "local-override"}.items():
            with self.subTest(field=field):
                self.assertEqual(candidate({**self.entry, field: value}, self.env), "")

    def test_enrolled_printer_gets_packaged_default_without_password_setting(self):
        from pathlib import Path

        key = "KOMI_SETUP_LAB_FACTORY_PASSWORD"
        sample = Path(__file__).resolve().parents[1] / ".env.example"
        expected = next(line.partition("=")[2] for line in sample.read_text("utf8").splitlines()
                        if line.startswith(key + "="))
        enrolled = {k: v for k, v in self.env.items() if k != key}
        self.assertTrue(expected and candidate(self.entry, enrolled) == expected)
        self.assertEqual(candidate(self.entry, {**enrolled, key: ""}), "")
        self.assertEqual(candidate(self.entry, self.env), "mock-candidate")

    def test_packaged_default_still_requires_full_device_identity(self):
        enrolled = {k: v for k, v in self.env.items() if k != "KOMI_SETUP_LAB_FACTORY_PASSWORD"}
        for missing in enrolled:
            with self.subTest(missing=missing):
                self.assertEqual(candidate(self.entry, {k: v for k, v in enrolled.items() if k != missing}), "")
        for field, value in {"host": "192.0.2.11", "serial": "OTHER", "model": "bizhub C550i",
                             "tls_mode": "insecure", "tls_fingerprint": "b" * 64, "is_virtual": True,
                             "password": "local-override"}.items():
            with self.subTest(field=field):
                self.assertEqual(candidate({**self.entry, field: value}, enrolled), "")

    def test_invalid_pin_is_rejected_even_if_it_matches_configuration(self):
        self.assertEqual(candidate({**self.entry, "tls_fingerprint": "invalid"},
                                   {**self.env, "KOMI_SETUP_LAB_PRINTER_SHA256": "invalid"}), "")


if __name__ == "__main__":
    unittest.main()
