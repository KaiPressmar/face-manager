#!/usr/bin/env python3

"""Create, use, and check the Ed25519 key that signs Face Manager updates.

The private key never appears in output. `sign` reads it from the
UPDATE_SIGNING_KEY environment variable; `verify` and `configured` use the
public keys embedded in backend/services/update_signing.py.
"""

import argparse
import importlib.util
import os
import sys
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "backend" / "services" / "update_signing.py"
KEY_ENVIRONMENT = "UPDATE_SIGNING_KEY"


def load_signing():
    # Loaded by path so the tool needs neither the backend package nor its
    # dependencies beyond cryptography.
    spec = importlib.util.spec_from_file_location("face_manager_update_signing", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def generate(signing, arguments):
    path = Path(arguments.private_key_out)
    private_key = signing.generate_private_key()
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print(f"Refusing to overwrite {path}.", file=sys.stderr)
        return 1
    with os.fdopen(descriptor, "w", encoding="ascii") as output:
        output.write(f"{private_key}\n")
    public_key = signing.public_key_for(private_key)
    print(f"Private key written to {path} (keep it offline; never commit it).")
    print(f"Public key: {public_key}")
    print("Line for backend/services/update_signing.py:")
    print(f'UPDATE_SIGNING_PUBLIC_KEYS: tuple[str, ...] = ("{public_key}",)')
    return 0


def sign(signing, arguments):
    private_key = os.environ.get(KEY_ENVIRONMENT, "").strip()
    if not private_key:
        print(f"{KEY_ENVIRONMENT} is not set.", file=sys.stderr)
        return 1
    try:
        signature = signing.sign_update(private_key, arguments.asset, arguments.sha256)
    except ValueError as error:
        print(f"Cannot sign: {error}", file=sys.stderr)
        return 1
    print(signature)
    return 0


def verify(signing, arguments):
    if not signing.signing_required():
        print("No update signing public keys are configured.", file=sys.stderr)
        return 1
    if arguments.signature_file:
        signature = Path(arguments.signature_file).read_text(encoding="ascii").rstrip("\r\n")
    else:
        signature = arguments.signature
    if not signing.verify_update_signature(arguments.asset, arguments.sha256, signature):
        print(f"Invalid signature for {arguments.asset}.", file=sys.stderr)
        return 1
    print(f"Valid signature for {arguments.asset}.")
    return 0


def configured(signing, _arguments):
    print(str(signing.signing_required()).lower())
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser("generate", help="create a new key pair")
    command.add_argument("--private-key-out", required=True, help="new file for the private key")
    command.set_defaults(handler=generate)

    command = commands.add_parser("sign", help=f"sign an asset with the key in {KEY_ENVIRONMENT}")
    command.add_argument("--asset", required=True, help="release asset file name")
    command.add_argument("--sha256", required=True, help="lowercase SHA-256 of the asset")
    command.set_defaults(handler=sign)

    command = commands.add_parser("verify", help="check a signature against the embedded public keys")
    command.add_argument("--asset", required=True, help="release asset file name")
    command.add_argument("--sha256", required=True, help="lowercase SHA-256 of the asset")
    source = command.add_mutually_exclusive_group(required=True)
    source.add_argument("--signature", help="base64 signature")
    source.add_argument("--signature-file", help="file with the base64 signature")
    command.set_defaults(handler=verify)

    command = commands.add_parser("configured", help="print whether public keys are configured")
    command.set_defaults(handler=configured)

    arguments = parser.parse_args(argv)
    return arguments.handler(load_signing(), arguments)


if __name__ == "__main__":
    sys.exit(main())
