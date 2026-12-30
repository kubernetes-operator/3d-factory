"""Review account password boundaries and compatibility with existing hashes."""
from argparse import Namespace
import base64
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gateway.review.auth import Accounts
from gateway.review.cli import execute_review
from workers.cad.design import ROOT
from workers.cad.storage import FactoryError, write_json


def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


class ReviewPasswordTests(unittest.TestCase):
    def test_cli_creation_and_change_share_length_limits(self):
        with TemporaryDirectory(dir=ROOT / "var/verification") as folder:
            root = Path(folder)
            args = Namespace(action="user", username="reviewer", role=["viewer"])
            accounts = Accounts(root)

            def save(password):
                with patch("gateway.review.cli.ROOT", root), patch("sys.stdin.isatty", return_value=True), patch(
                    "gateway.review.cli.getpass", side_effect=[password, password]
                ):
                    return execute_review(args)

            with self.assertRaisesRegex(FactoryError, "8 and 256"):
                save("a" * 7)
            self.assertFalse(accounts.path.exists())
            self.assertEqual(save("a" * 8)["state"], "ACCOUNT_SAVED")
            self.assertEqual(accounts.authenticate(basic("reviewer", "a" * 8)), ("reviewer", {"viewer"}))
            before = accounts.path.read_bytes()
            for password in ("b" * 7, "b" * 257):
                with self.subTest(length=len(password)), self.assertRaisesRegex(FactoryError, "8 and 256"):
                    save(password)
                self.assertEqual(accounts.path.read_bytes(), before)
            save("한" * 256)
            self.assertEqual(accounts.authenticate(basic("reviewer", "한" * 256)), ("reviewer", {"viewer"}))
            self.assertIsNone(accounts.authenticate(basic("reviewer", "a" * 8)))

    def test_cli_check_distinguishes_missing_account_and_incorrect_password(self):
        with TemporaryDirectory(dir=ROOT / "var/verification") as folder:
            root = Path(folder)
            args = Namespace(action="check", username="reviewer", verify=True)
            with patch("gateway.review.cli.ROOT", root), patch("sys.stdin.isatty", return_value=True), patch(
                "gateway.review.cli.getpass", side_effect=["incorrect", "review-test-password"]
            ) as prompt:
                self.assertEqual(execute_review(args)["state"], "ACCOUNT_MISSING")
                prompt.assert_not_called()
                Accounts(root).put("reviewer", "review-test-password", ["designer", "print"])
                self.assertEqual(execute_review(args)["state"], "INVALID_PASSWORD")
                result = execute_review(args)
                self.assertEqual(result["state"], "AUTHENTICATED")
                self.assertEqual(result["roles"], ["designer", "print"])
                self.assertEqual(set(result), {"state", "store", "roles"})

    def test_existing_salted_scrypt_credentials_authenticate_without_rewrite(self):
        with TemporaryDirectory(dir=ROOT / "var/verification") as folder:
            accounts = Accounts(Path(folder))
            password = "legacy-fixture-password"
            salt = bytes(range(16))
            digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()
            write_json(accounts.path, {"legacy": {"salt": salt.hex(), "hash": digest, "roles": ["designer"]}})
            before = accounts.path.read_bytes()
            self.assertEqual(accounts.authenticate(basic("legacy", password)), ("legacy", {"designer"}))
            self.assertIsNone(accounts.authenticate(basic("legacy", "wrong-password")))
            self.assertEqual(accounts.path.read_bytes(), before)
