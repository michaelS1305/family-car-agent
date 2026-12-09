"""Validate Codemagic Development inputs before compilation; never log inputs."""
import importlib.util
import os
from pathlib import Path
import plistlib
import secrets
import sys
import tempfile

import firebase_dev_config

spec = importlib.util.spec_from_file_location("fca_signing", Path(__file__).with_name("sign-fca-dev.py"))
signing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(signing)


def preflight():
    stage = "Development signing inputs"
    try:
        with tempfile.TemporaryDirectory(prefix="fca-secret-preflight-") as directory:
            root = Path(directory)
            for name, filename in (
                ("FCA_IOS_DEV_CERT_P12_BASE64", "certificate.p12"),
                ("FCA_DEV_PROFILE_BASE64", "profile.mobileprovision"),
            ):
                stage = f"{name}: Base64"
                signing.decode_secret(name, root / filename)
            stage = "FCA_IOS_DEV_CERT_P12_PASSWORD: presence"
            password = os.environ.get("FCA_IOS_DEV_CERT_P12_PASSWORD", "")
            signing.require(bool(password), "Missing password")
            stage = "Firebase Development configuration"
            firebase_dev_config.decode(root / "GoogleService-Info.plist")
            stage = "Development profile decoding and entitlements"
            profile = plistlib.loads(signing.call(
                "Provisioning profile decoding", "security", "cms", "-D", "-i",
                str(root / "profile.mobileprovision")))
            signing.verify_profile(profile)
            keychain = root / "preflight.keychain-db"
            key_password = secrets.token_urlsafe(32)
            stage = "Reading original keychain search list"
            original_keychains = signing.get_user_keychains()
            try:
                stage = "Temporary validation keychain"
                signing.call("Temporary Keychain creation", "security", "create-keychain",
                             "-p", key_password, str(keychain))
                signing.call("Temporary Keychain unlock", "security", "unlock-keychain",
                             "-p", key_password, str(keychain))
                stage = "P12 opening with Development password"
                signing.call("Certificate import", "security", "import",
                             str(root / "certificate.p12"), "-k", str(keychain),
                             "-P", password, "-T", "/usr/bin/codesign")
                stage = "Valid signing identity matching Development profile"
                signing.signing_identity(keychain, profile["DeveloperCertificates"])
            finally:
                try:
                    signing.set_user_keychains(original_keychains)
                finally:
                    if keychain.exists():
                        signing.call("Temporary Keychain deletion", "security", "delete-keychain", str(keychain))
        print("PASS: Development Base64 inputs, P12/password, profile identity/entitlements and Firebase")
    except Exception:
        # Never include exception text, subprocess output, paths or input values.
        print(f"Codemagic preflight failed: {stage}; private details suppressed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(preflight())
