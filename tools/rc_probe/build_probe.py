"""Manual Codemagic job for the standalone Apple Development probe only."""
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROJECT = HERE / "SandboxProbe.xcodeproj"
BUNDLE = "com.familycaragent.app.dev"
IPA = "FCA-RevenueCat-Probe-Development.ipa"
CERT = "FCA_IOS_DEV_CERT_P12_BASE64"
PROFILE = "FCA_DEV_PROFILE_BASE64"
PASSWORD = "FCA_IOS_DEV_CERT_P12_PASSWORD"
spec = importlib.util.spec_from_file_location("signing", ROOT / "ios/Checks/sign-fca-dev.py")
signing = importlib.util.module_from_spec(spec)
sys.path.insert(0, str(ROOT / "ios/Checks"))
try:
    spec.loader.exec_module(signing)
finally:
    sys.path.pop(0)
require = signing.require
call = signing.call


# Only emit fixed descriptions and probe source coordinates. Xcode can echo
# command lines, secret values, certificate subjects and paths even on error lines.
DIAGNOSTICS = (
    ("doesn't include signing certificate", "profile excludes signing certificate"),
    ("capability", "capability error"),
    ("entitlement", "entitlement error"),
    ("has expired", "expiration reported"),
    ("no profiles for", "no matching provisioning profile"),
    ("no profile for team", "no matching profile for team"),
    ("no signing certificate", "signing certificate unavailable"),
    ("requires a development team", "missing development team"),
    ("conflicting provisioning settings", "conflicting provisioning settings"),
    ("errsecinternalcomponent", "codesign errSecInternalComponent"),
    ("user interaction is not allowed", "keychain interaction denied"),
    ("provisioning profile", "provisioning profile error"),
    ("no such module", "module not found"),
    ("missing package product", "package product missing"),
    ("ambiguous", "ambiguous reference"),
    ("has no member", "member unavailable"),
    ("cannot find", "unresolved reference"),
    ("cannot convert", "type conversion failed"),
    ("cannot be inferred", "type inference failed"),
    ("unable to type-check", "type checker complexity limit"),
    ("isolation", "actor isolation violation"),
    ("actor-isolated", "actor isolation violation"),
    ("sendable", "Sendable constraint"),
    ("is only available", "API availability"),
    ("argument label", "argument label mismatch"),
    ("missing argument", "missing argument"),
    ("extra argument", "extra argument"),
    ("undefined symbols", "undefined symbols"),
    ("duplicate symbol", "duplicate symbol"),
    ("linker command failed", "linker failed"),
    ("command codesign failed", "codesign failed"),
)


def unknown_context(line):
    # Never echo arbitrary words, quoted values or paths, even in compiler errors.
    terms = ("fatal", "swiftc", "clang", "ld", "codesign", "xcodebuild", "package",
             "module", "framework", "library", "symbol", "architecture", "arm64",
             "target", "deployment", "version", "SDK", "plist", "resource", "file",
             "certificate", "identity", "keychain", "profile", "signing", "permission",
             "missing", "invalid", "incompatible", "unsupported", "denied", "required",
             "expected", "unexpected", "conflict", "multiple", "duplicate", "failed",
             "type", "protocol", "conformance", "initializer", "closure", "generic",
             "parameter", "property", "method", "async", "await", "throws", "actor",
             "MainActor", "access", "inaccessible", "deprecated", "unavailable")
    line = re.sub(r"""'[^']*'|"[^"]*"|\S*[@/=]\S*""", " ", line)
    words = set(re.findall(r"[a-z0-9_]+", line.lower()))
    return [term for term in terms if term.lower() in words][:10]


def build_diagnostics(output):
    findings, phases = [], []
    failed_commands = False
    for line in output.decode("utf-8", errors="replace").splitlines():
        line = re.sub(r"\x1b\[[0-9;]*m", "", line)
        if line.strip() == "The following build commands failed:":
            failed_commands = True
            continue
        phase = re.match(r"\s*(SwiftCompile|SwiftEmitModule|CodeSign|Ld|ProcessInfoPlistFile|"
                         r"ProcessProductPackaging|CompileSwift|CompileC|SwiftDriver|"
                         r"SwiftDriverJobDiscovery|CompileAssetCatalog|CopySwiftLibs|"
                         r"PhaseScriptExecution|Validate|GenerateDSYMFile)\b", line)
        if phase:
            phases.append(phase[1])
            if failed_commands:
                item = "Failed command: " + phase[1]
                if item not in findings and len(findings) < 12:
                    findings.append(item)
        if re.match(r"^\s*ld:\s*warning:", line, re.I):
            continue
        if not re.search(r"\berror:|^ld:|^Undefined symbols|errSecInternalComponent|"
                         r"User interaction is not allowed", line, re.I):
            continue
        location = re.search(r"(?:^|/)((?:Probe|Catalog)\.swift:[0-9]{1,6}(?::[0-9]{1,5})?):", line)
        where = location[1] if location else "Xcode"
        lower = line.lower()
        reason = next((label for pattern, label in DIAGNOSTICS if pattern in lower),
                      "unclassified error")
        symbols = [s for s in ("RevenueCat", "StoreKit", "SwiftUI", "Purchases",
                               "CustomerInfo", "StoreProduct", "AppTransaction",
                               "fetchCurrent", "logHandler", "SandboxProbe")
                   if re.search(r"\b" + s + r"\b", line)]
        context = unknown_context(line) if reason == "unclassified error" else []
        item = " ".join([where, reason, *symbols, *context])
        if item not in findings and len(findings) < 12:
            findings.append(item)
    if phases:
        findings.append("Last observed build phase: " + phases[-1])
    return findings or ["No recognized Xcode diagnostic"]


def compile_probe(*args):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        for finding in build_diagnostics(result.stdout):
            print("Probe diagnostic:", finding, file=sys.stderr)
        raise signing.SignError(f"Build failed (exit {result.returncode})")


def guard(env):
    require(env.get("CM_BRANCH") == "develop" and env.get("CM_TRIGGER_SOURCE") == "api"
            and env.get("CM_PULL_REQUEST") == "false" and not env.get("CM_TAG")
            and bool(env.get("CM_BUILD_STARTED_BY")), "Manual develop build required")


@contextmanager
def credentials(tmp):
    p12 = tmp / "dev.p12"
    profile_file = tmp / "dev.mobileprovision"
    signing.decode_secret(CERT, p12)
    signing.decode_secret(PROFILE, profile_file)
    password = os.environ.pop(PASSWORD)
    require(bool(password), "Missing password")
    for name in (CERT, PROFILE):
        os.environ.pop(name)
    profile = plistlib.loads(call("Profile", "security", "cms", "-D", "-i", str(profile_file)))
    allowed, _ = signing.verify_profile(profile)
    uuid.UUID(profile["UUID"])
    entitlements = {key: allowed[key] for key in (
        "application-identifier", "com.apple.developer.team-identifier",
        "get-task-allow", "keychain-access-groups")}
    original = signing.get_user_keychains()
    chain = tmp / "probe.keychain-db"
    pin = secrets.token_urlsafe(32)
    try:
        call("Create", "security", "create-keychain", "-p", pin, str(chain))
        call("Unlock", "security", "unlock-keychain", "-p", pin, str(chain))
        call("Timeout", "security", "set-keychain-settings", "-lut", "1500", str(chain))
        call("Certificate import", "security", "import", str(p12), "-k", str(chain),
             "-P", password, "-T", "/usr/bin/codesign")
        p12.unlink()
        call("Signing access", "security", "set-key-partition-list", "-S",
             "apple-tool:,apple:,codesign:", "-s", "-k", pin, str(chain))
        signing.set_user_keychains([str(chain), *original])
        identity = signing.signing_identity(chain, profile["DeveloperCertificates"])
        # Prove private key access before spending time resolving packages.
        check = tmp / "signing-preflight"
        shutil.copyfile("/usr/bin/true", check)
        check.chmod(0o755)
        call("Preflight signing", "codesign", "--force", "--sign", identity,
             "--keychain", str(chain), "--timestamp=none", str(check))
        call("Preflight verification", "codesign", "--verify", "--strict", str(check))
        yield chain, identity, profile_file.read_bytes(), entitlements
    finally:
        try:
            signing.set_user_keychains(original)
        finally:
            if chain.exists():
                call("Delete", "security", "delete-keychain", str(chain))


def validate(info, ent):
    require(info["CFBundleIdentifier"] == BUNDLE and info["CFBundleExecutable"] == "SandboxProbe"
            and info["CFBundleSupportedPlatforms"] == ["iPhoneOS"], "Wrong target")
    require(ent["application-identifier"] == signing.TEAM + "." + BUNDLE
            and ent["com.apple.developer.team-identifier"] == signing.TEAM
            and ent["get-task-allow"] is True, "Wrong signing scope")
    require(set(ent) <= {"application-identifier", "com.apple.developer.team-identifier",
                         "get-task-allow", "keychain-access-groups"}, "Unexpected capability")
    require(all(group == signing.TEAM + "." + BUNDLE
                for group in ent.get("keychain-access-groups", [])), "Shared keychain")


def sign_probe(app, chain, identity, profile, entitlements, tmp):
    validate(signing.app_info(app), entitlements)
    require(not any(p.is_symlink() for p in app.rglob("*")), "Unexpected symlink")
    with (app / "embedded.mobileprovision").open("xb") as stream:
        stream.write(profile)
    rights = tmp / "probe-entitlements.plist"
    rights.write_bytes(plistlib.dumps(entitlements))
    args = ("codesign", "--force", "--sign", identity, "--keychain", str(chain),
            "--timestamp=none")
    nested = (p for p in app.rglob("*") if p.suffix in (".framework", ".dylib"))
    for item in sorted(nested, key=lambda p: len(p.parts), reverse=True):
        call("Nested code signing", *args, str(item))
    call("Application signing", *args, "--entitlements", str(rights), str(app))


def verify(app, identity, profile, entitlements):
    call("Verify", "codesign", "--verify", "--deep", "--strict", str(app))
    actual = signing.signed_entitlements(app)
    validate(signing.app_info(app), actual)
    require(actual == entitlements, "Signed entitlements mismatch")
    require((app / "embedded.mobileprovision").read_bytes() == profile, "Profile mismatch")
    call("Signer", "codesign", "--verify", "--strict", "-R",
         f'=certificate leaf = H"{identity}"', str(app))
    require(call("Architecture", "xcrun", "lipo", "-archs",
                 str(app / "SandboxProbe")).strip() == b"arm64", "Wrong architecture")
    for path in app.rglob("*"):
        require(not path.is_symlink() and path.suffix.lower() not in
                {".p12", ".p8", ".pem", ".key", ".cer", ".env", ".xcconfig"}
                and path.name != "GoogleService-Info.plist", "Unexpected resource")
        if path.is_file() and path.name != "embedded.mobileprovision":
            data = path.read_bytes()
            require(b"-----BEGIN PRIVATE KEY" not in data and
                    b"-----BEGIN RSA PRIVATE KEY" not in data, "Private key material")


def build():
    guard(os.environ)
    os.umask(0o077)
    os.chdir(ROOT)
    require(call("CPU", "uname", "-m").strip() == b"arm64", "Wrong host")
    require(call("Xcode", "xcodebuild", "-version").splitlines()[0] == b"Xcode 26.6",
            "Wrong Xcode")
    sha = call("Source", "git", "rev-parse", "HEAD").decode().strip()
    require(sha == os.environ["CM_COMMIT"], "Source mismatch")
    out = ROOT / "probe-output"
    require(not out.exists(), "Output already exists")
    with tempfile.TemporaryDirectory() as scratch:
        tmp = Path(scratch)
        print("Development certificate and profile preflight", flush=True)
        with credentials(tmp) as (chain, identity, profile, entitlements):
            print("Checking catalog and project", flush=True)
            call("Project", "plutil", "-lint", str(PROJECT / "project.pbxproj"))
            call("Catalog", "xcrun", "swiftc", str(HERE / "Catalog.swift"),
                 str(HERE / "checks/main.swift"), "-o", str(tmp / "check"))
            call("Run checks", str(tmp / "check"))
            print("Resolving RevenueCat", flush=True)
            project = ["xcodebuild", "-project", str(PROJECT), "-scheme", "SandboxProbe",
                       "-derivedDataPath", str(tmp / "derived")]
            call("Resolve", *project, "-resolvePackageDependencies")
            print("Compiling iPhone Debug before signing", flush=True)
            compile_probe(*project, "-configuration", "Debug", "-destination",
                 "generic/platform=iOS", "-disableAutomaticPackageResolution",
                 "ARCHS=arm64", "CODE_SIGNING_ALLOWED=NO", "CODE_SIGNING_REQUIRED=NO",
                 "build")
            payload = tmp / "Payload"
            payload.mkdir()
            app = payload / "SandboxProbe.app"
            shutil.move(tmp / "derived/Build/Products/Debug-iphoneos/SandboxProbe.app", app)
            print("Signing probe with verified Development identity", flush=True)
            sign_probe(app, chain, identity, profile, entitlements, tmp)
            print("Verifying signed application", flush=True)
            verify(app, identity, profile, entitlements)
            call("Package", "ditto", "-c", "-k", "--keepParent", str(payload), str(tmp / IPA))
            with zipfile.ZipFile(tmp / IPA) as archive:
                require(archive.testzip() is None and
                        "Payload/SandboxProbe.app/SandboxProbe" in archive.namelist(), "IPA invalid")
        digest = hashlib.sha256((tmp / IPA).read_bytes()).hexdigest()
        out.mkdir()
        (out / "verification.json").write_text(json.dumps(dict(
            commit=sha, architecture="arm64", configuration="Debug", bundle=BUNDLE,
            signature_verified=True, profile_matched=True, sha256=digest)))
        (out / "sha256.txt").write_text(f"{digest}  {IPA}\n")
        shutil.copyfile(tmp / IPA, out / IPA)
        print("Verified Development probe IPA")


if __name__ == "__main__":
    try:
        build()
    except Exception as error:
        print("Probe failed:", str(error) if isinstance(error, signing.SignError)
              else type(error).__name__, file=sys.stderr)
        sys.exit(1)
