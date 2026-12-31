"""Read-only GitHub discovery and verification. No signing or upload in this module."""
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ios/Checks'))
from testflight_upload import UploadError, build_number, require, verify_artifact

REPO = 'michaelS1305/family-car-agent'
IPA = 'FamilyCarAgent-Production.ipa'
REPORT = 'fca-production-signing-report.json'
TEAM = 'GT43M39TLK'
LIMIT = 512 * 1024 * 1024


def api(path, binary=False):
    response = subprocess.run(['gh', 'api', 'repos/' + REPO + '/' + path],
                              capture_output=True, timeout=120, check=True)
    return response.stdout if binary else json.loads(response.stdout)


def number(s):
    require(re.fullmatch('[1-9][0-9]{0,18}', s), 'invalid_numeric_input')
    return int(s)


def trusted(run, sha, expected_build):
    require(run['repository']['full_name'] == REPO and run['head_repository']['full_name'] == REPO
            and run['event'] == 'push' and run['head_branch'] == 'main'
            and run['path'] == '.github/workflows/ios.yml' and run['head_sha'] == sha
            and run['run_attempt'] == 1 and run['conclusion'] == 'success'
            and run['status'] == 'completed', 'untrusted_source')
    require(build_number(str(run['run_number'])) == expected_build, 'wrong_source_build')


def eligible(jobs):
    required = {'iOS validation': 'success', 'Build and sign FCA Production IPA': 'success',
                'iOS required': 'success', 'Upload verified Production IPA to TestFlight': 'skipped'}
    for name, state in required.items():
        require([j['conclusion'] for j in jobs if j['name'] == name] == [state],
                'missing_gate_or_previous_automatic_attempt')


def artifact(items, artifact_id, sha, now):
    matches = [a for a in items if a['name'] == 'ios-production-ipa-' + sha]
    require(len(matches) == 1, 'ambiguous_or_missing_artifact')
    a = matches[0]
    require(a['id'] == artifact_id and not a['expired'] and 0 < a['size_in_bytes'] <= LIMIT
            and dt.datetime.fromisoformat(a['expires_at'].replace('Z', '+00:00')) > now,
            'wrong_or_expired_artifact')
    require(re.fullmatch('sha256:[a-f0-9]{64}', a.get('digest') or ''), 'no_archive_digest')
    return a


def safe_zip(z):
    seen = set()
    require(0 < len(z.infolist()) <= 20000 and sum(i.file_size for i in z.infolist()) <= LIMIT,
            'archive_limit')
    for entry in z.infolist():
        require(entry.orig_filename == entry.filename, 'unsafe_archive')
        name = entry.filename.rstrip('/')
        parts = name.split('/')
        require(not set(parts).intersection(('', '.', '..')) and '\\' not in name
                and ':' not in name and name.casefold() not in seen
                and not stat.S_ISLNK(entry.external_attr >> 16), 'unsafe_archive')
        seen.add(name.casefold())


def unpack(raw, meta, folder):
    require(len(raw) <= LIMIT and 'sha256:' + hashlib.sha256(raw).hexdigest() == meta['digest'],
            'archive_digest_mismatch')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        safe_zip(z)
        require(sorted(z.namelist()) == sorted([IPA, REPORT]), 'artifact_layout')
        for name in (IPA, REPORT):
            with (folder/name).open('xb') as out:
                out.write(z.read(name))


def signature(ipa, version, now):
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(ipa) as z:
        safe_zip(z)
        apps = [s for s in z.namelist() if re.fullmatch(r'Payload/[^/]+\.app/Info.plist', s)]
        require(len(apps) == 1, 'invalid_app')
        info = plistlib.loads(z.read(apps[0]))
        require(info['CFBundleShortVersionString'] == version, 'version_mismatch')
        clean = {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin'}
        def tool(*cmd):
            return subprocess.run(cmd, check=True, capture_output=True, timeout=90, env=clean)
        tool('/usr/bin/ditto', '-x', '-k', str(ipa), tmp)
        app = str((Path(tmp)/apps[0]).parent)
        tool('/usr/bin/codesign', '--verify', '--deep', '--strict', app)
        details = tool('/usr/bin/codesign', '-dv', '--verbose=4', app).stderr.decode().splitlines()
        require('TeamIdentifier=' + TEAM in details and
                any(s.startswith('Authority=Apple Distribution:') for s in details), 'wrong_signer')
        profile = plistlib.loads(tool('/usr/bin/security', 'cms', '-D', '-i',
                                       app + '/embedded.mobileprovision').stdout)
        ent = profile['Entitlements']
        require(profile['TeamIdentifier'] == [TEAM] and 'ProvisionedDevices' not in profile
                and not profile.get('ProvisionsAllDevices') and not ent.get('get-task-allow')
                and ent['application-identifier'] == TEAM + '.com.familycaragent.app'
                and ent['aps-environment'] == 'production'
                and profile['ExpirationDate'].replace(tzinfo=dt.timezone.utc) > now, 'invalid_profile')


def manual_source(env, folder, now):
    run_id = number(env['SOURCE_RUN'])
    aid = number(env['SOURCE_ARTIFACT'])
    sha, build = env['SOURCE_SHA'], env['SOURCE_BUILD']
    require(re.fullmatch('[a-f0-9]{40}', sha) and env['CONFIRM'] == 'true'
            and env['GITHUB_ACTOR'] == REPO.split('/')[0], 'owner_confirmation_required')
    base = f'actions/runs/{run_id}'
    run = api(base)
    trusted(run, sha, build)
    require(run['id'] == run_id and run['workflow_id'] == api('actions/workflows/ios.yml')['id'],
            'wrong_workflow')
    require(api('compare/' + sha + '...main')['status'] in ('identical', 'ahead'), 'not_main_ancestor')
    eligible(api(base + '/jobs?per_page=100')['jobs'])
    meta = artifact(api(base + '/artifacts?per_page=100')['artifacts'], aid, sha, now)
    # One manual attempt per producer. A cancelled or uncertain attempt requires investigation.
    history = api('actions/workflows/ios-testflight-manual.yml/runs?per_page=100&created=%3E%3D' +
                  run['created_at'][:10])
    title = 'TestFlight source ' + str(run_id)
    require(history['total_count'] == len(history['workflow_runs'])
            and [str(x['id']) for x in history['workflow_runs'] if x['display_title'] == title]
            == [env['GITHUB_RUN_ID']], 'manual_attempt_unknown_or_duplicate')
    unpack(api(f'actions/artifacts/{aid}/zip', binary=True), meta, folder)
    return build


def prepare(env, folder, manual):
    require(env['GITHUB_REPOSITORY'] == REPO and env['GITHUB_REF'] == 'refs/heads/main'
            and env['GITHUB_RUN_ATTEMPT'] == '1'
            and env['GITHUB_EVENT_NAME'] == ('workflow_dispatch' if manual else 'push'), 'invalid_context')
    now = dt.datetime.now(dt.timezone.utc)
    if manual:
        folder.mkdir()
        build = manual_source(env, folder, now)
    else:
        build = build_number(env['GITHUB_RUN_NUMBER'])
    ipa = verify_artifact(folder, build)
    with zipfile.ZipFile(ipa) as z:
        info = next(s for s in z.namelist() if re.fullmatch(r'Payload/[^/]+\.app/Info.plist', s))
        version = plistlib.loads(z.read(info))['CFBundleShortVersionString']
    signature(ipa, env['SOURCE_VERSION'] if manual else version, now)
    with open(env['GITHUB_OUTPUT'], 'a') as out:
        print('build=' + build, file=out)
        print('sha256=' + hashlib.sha256(ipa.read_bytes()).hexdigest(), file=out)
    print(f'Production signature verified: {version} ({build})')


def discover():
    """Read-only CLI shortlist. No IPA download or access to Apple credentials."""
    for r in api('actions/workflows/ios.yml/runs?branch=main&event=push&status=success&per_page=30')['workflow_runs']:
        base = f"actions/runs/{r['id']}"
        for item in api(base + '/artifacts?per_page=100')['artifacts']:
            if item['expired'] or item['name'] != 'ios-production-ipa-' + r['head_sha']:
                continue
            try:
                build = build_number(str(r['run_number']))
                trusted(r, r['head_sha'], build)
                eligible(api(base + '/jobs?per_page=100')['jobs'])
                artifact([item], item['id'], r['head_sha'], dt.datetime.now(dt.timezone.utc))
            except UploadError:
                continue
            print(r['id'], item['id'], r['head_sha'], build, item['expires_at'])


if __name__ == '__main__':
    try:
        if sys.argv[1:] == ['list']:
            discover()
            sys.exit(0)
        require(sys.argv[1] in ('manual', 'automatic'), 'invalid_mode')
        prepare(os.environ, Path(os.environ['RUNNER_TEMP'])/'testflight-input', sys.argv[1] == 'manual')
    except UploadError as error:
        sys.exit(str(error))
    except Exception:
        sys.exit('Production verification failed. No upload attempted.')
