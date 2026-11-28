"""Verify an existing APK; never prints tool output or credential values."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

SHA1 = '1e874e983fd1be46d7be29ace82301866f7b0ab7'
SHA256 = '85c2fbbec647b0236a0214c7aa19a3948c175ae1af3ffe276e65be77e0a1faed'

class VerificationError(Exception):
    pass

def require(value, reason):
    if not value:
        raise VerificationError(reason)

def tool(*args):
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True)
    require(result.returncode == 0, 'artifact_tool_failed')
    return result.stdout

def verify_outputs(signature, badging, manifest, resources, dex, maps, public_key):
    require(re.fullmatch(r'AIza[A-Za-z0-9_-]{35}', maps) and maps != 'AIza' + '0'*35, 'maps_input_invalid')
    require(public_key and 'fixture' not in public_key, 'public_input_invalid')
    for algorithm, expected in [('SHA-1', SHA1), ('SHA-256', SHA256)]:
        matches = re.findall(r'Signer #\d+ certificate '+algorithm+r' digest: ([0-9a-fA-F]+)', signature)
        require(len(matches) == 1 and matches[0].lower() == expected, 'certificate_mismatch')
    require(re.search(r"package: name='com.familycaragent.app' versionCode='2' versionName='1.0.0'", badging), 'package_version_mismatch')
    require("sdkVersion:'34'" in badging and "targetSdkVersion:'36'" in badging, 'sdk_mismatch')
    require('application-debuggable' not in badging, 'debuggable_apk')
    blocks = re.split(r'\n(?=\s*E:)', manifest)
    require(any('com.google.android.geo.API_KEY' in b and '"'+maps+'"' in b for b in blocks), 'maps_manifest_mismatch')
    for value in ['family-car-agent', '249909620080', '1:249909620080:android:c0f07c3b74400bfaee33b5']:
        require('"'+value+'"' in resources, 'firebase_identity_mismatch')
    for value in ['https://family-car-agent.onrender.com', 'https://xrgijytfigcuxmdktvmd.supabase.co',
                  'com.familycaragent.app://auth/callback', public_key]:
        require(value.encode() in dex, 'runtime_configuration_mismatch')
    for value in ['family-car-agent-dev.onrender.com', 'jouhqvbxhsvkluwkqmdg.supabase.co',
                  'il.fca.companion.dev://auth/callback', 'sb_publishable_ci_fixture']:
        require(value.encode() not in dex, 'nonproduction_configuration')
    require('"family-car-agent-dev"' not in resources and '"452367109329"' not in resources, 'development_firebase')

def main():
    folder = Path('app/build/outputs/apk/prod/release')
    apks = list(folder.glob('*.apk'))
    require(len(apks) == 1, 'apk_count')
    apk = apks[0]
    sdk = Path(os.environ['ANDROID_HOME']) / 'build-tools/36.0.0'
    signature = tool(sdk/'apksigner', 'verify', '--verbose', '--print-certs', apk)
    badging = tool(sdk/'aapt', 'dump', 'badging', apk)
    manifest = tool(sdk/'aapt', 'dump', 'xmltree', apk, 'AndroidManifest.xml')
    resources = tool(sdk/'aapt', 'dump', '--values', 'resources', apk)
    with zipfile.ZipFile(apk) as archive:
        dex = b''.join(archive.read(n) for n in archive.namelist() if re.fullmatch(r'classes\d*\.dex', n))
    verify_outputs(signature, badging, manifest, resources, dex,
                   os.environ['PROD_MAPS_KEY'], os.environ['PROD_SUPABASE_KEY'])
    report = dict(source_commit=os.environ['GITHUB_SHA'], package='com.familycaragent.app',
                  version_name='1.0.0', version_code=2, min_sdk=34, target_sdk=36,
                  certificate_sha1=SHA1, certificate_sha256=SHA256,
                  apk_sha256=hashlib.sha256(apk.read_bytes()).hexdigest(),
                  signature_verified=True, production_configuration_verified=True)
    (folder/'production-apk-report.json').write_text(json.dumps(report, indent=2)+'\n')
    print('Production APK signature, identity, version and configuration verified')

if __name__ == '__main__':
    try:
        main()
    except VerificationError as error:
        sys.exit('Production APK verification failed: '+str(error))
    except Exception:
        sys.exit('Production APK verification failed: unavailable_or_invalid_input')
