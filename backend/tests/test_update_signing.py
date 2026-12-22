import contextlib
import importlib.util
import io
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.services import update_signing


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "update-signing-key.py"
SPEC = importlib.util.spec_from_file_location("update_signing_key", SCRIPT)
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)

ASSET = "FaceManager-Setup-1.2.0.exe"
SHA256 = "ab" * 32


def run(*arguments, environment=None):
    stdout, stderr = io.StringIO(), io.StringIO()
    with (
        patch.dict(os.environ, environment or {}, clear=True),
        contextlib.redirect_stdout(stdout),
        contextlib.redirect_stderr(stderr),
    ):
        code = tool.main(list(arguments))
    return code, stdout.getvalue(), stderr.getvalue()


class UpdateSigningTest(unittest.TestCase):
    def test_configured_public_keys_are_raw_ed25519_keys(self):
        for key in update_signing.UPDATE_SIGNING_PUBLIC_KEYS:
            self.assertEqual(len(update_signing._decode(key, 32, "public key")), 32)

    def test_signature_binds_context_asset_name_and_digest(self):
        self.assertEqual(
            update_signing.signed_message(ASSET, SHA256),
            f"face-manager-update-v1\n{ASSET}\n{SHA256}\n".encode(),
        )
        for name, digest in ((ASSET, SHA256.upper()), (ASSET, "ab"), ("a\nb", SHA256), ("../x", SHA256)):
            with self.subTest(name=name, digest=digest), self.assertRaises(ValueError):
                update_signing.signed_message(name, digest)

    def test_any_configured_key_verifies_for_rotation(self):
        old, new = update_signing.generate_private_key(), update_signing.generate_private_key()
        keys = (update_signing.public_key_for(old), update_signing.public_key_for(new))
        for private_key in (old, new):
            signature = update_signing.sign_update(private_key, ASSET, SHA256)
            self.assertTrue(update_signing.verify_update_signature(ASSET, SHA256, signature, keys))
        self.assertFalse(
            update_signing.verify_update_signature(
                ASSET, SHA256, update_signing.sign_update(old, ASSET, SHA256), keys[1:]
            )
        )
        self.assertFalse(update_signing.verify_update_signature(ASSET, SHA256, "", keys))
        self.assertFalse(
            update_signing.verify_update_signature(ASSET, SHA256, update_signing.sign_update(old, ASSET, SHA256), ())
        )


class UpdateSigningToolTest(unittest.TestCase):
    def test_generate_sign_and_verify_roundtrip_without_printing_the_private_key(self):
        with tempfile.TemporaryDirectory() as folder:
            key_path = Path(folder) / "update-signing.key"
            code, output, _ = run("generate", "--private-key-out", str(key_path))
            self.assertEqual(code, 0)
            private_key = key_path.read_text(encoding="ascii").strip()
            public_key = update_signing.public_key_for(private_key)
            self.assertNotIn(private_key, output)
            self.assertIn(f'UPDATE_SIGNING_PUBLIC_KEYS: tuple[str, ...] = ("{public_key}",)', output)
            if sys.platform != "win32":
                self.assertEqual(stat.S_IMODE(key_path.stat().st_mode), 0o600)

            self.assertEqual(run("generate", "--private-key-out", str(key_path))[0], 1)
            self.assertEqual(key_path.read_text(encoding="ascii").strip(), private_key)

            code, signature, _ = run(
                "sign",
                "--asset",
                ASSET,
                "--sha256",
                SHA256,
                environment={"UPDATE_SIGNING_KEY": private_key},
            )
            self.assertEqual(code, 0)
            self.assertNotIn(private_key, signature)
            signature_path = Path(folder) / f"{ASSET}.sig"
            signature_path.write_text(signature, encoding="ascii")

            with (
                patch.object(tool, "load_signing", return_value=update_signing),
                patch.object(update_signing, "UPDATE_SIGNING_PUBLIC_KEYS", (public_key,)),
            ):
                self.assertEqual(run("configured")[1], "true\n")
                self.assertEqual(
                    run("verify", "--asset", ASSET, "--sha256", SHA256, "--signature-file", str(signature_path))[0], 0
                )
                for asset, digest in (("FaceManager-Setup-1.1.0.exe", SHA256), (ASSET, "cd" * 32)):
                    with self.subTest(asset=asset, digest=digest):
                        self.assertEqual(
                            run("verify", "--asset", asset, "--sha256", digest, "--signature", signature.strip())[0], 1
                        )

    def test_sign_requires_the_environment_key(self):
        code, output, error = run("sign", "--asset", ASSET, "--sha256", SHA256)
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("UPDATE_SIGNING_KEY", error)

    def test_verify_fails_without_configured_keys(self):
        with (
            patch.object(tool, "load_signing", return_value=update_signing),
            patch.object(update_signing, "UPDATE_SIGNING_PUBLIC_KEYS", ()),
        ):
            self.assertEqual(run("configured")[1], "false\n")
            self.assertEqual(run("verify", "--asset", ASSET, "--sha256", SHA256, "--signature", "AA==")[0], 1)


if __name__ == "__main__":
    unittest.main()
