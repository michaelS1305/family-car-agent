"""No network/Gradle/sleeps: download, integrity and version compatibility regressions."""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import time
from pathlib import Path
import ssl
import tempfile
import unittest
import urllib.error
from unittest.mock import Mock, patch
import prepare_robolectric_runtime as runtime

class Response(io.BytesIO):
    status = 200
    def __init__(self, data=b'valid jar', length=None):
        super().__init__(data)
        self.headers = {'Content-Length': str(len(data) if length is None else length)}

class RuntimeChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.cleanup_directory)
        self.directory = Path(self.temp.name)
        self.artifact = dict(runtime.load_manifest()['artifacts'][0], sha512=hashlib.sha512(b'valid jar').hexdigest(), sha256=hashlib.sha256(b'valid jar').hexdigest())
        self.sleep = Mock()
        self.logs = io.StringIO()
        self.capture = contextlib.redirect_stdout(self.logs); self.capture.__enter__(); self.addCleanup(self.capture.__exit__, None, None, None)

    def cleanup_directory(self):
        # Single-use Gradle daemons can still be releasing DLL handles on Windows.
        for attempt in range(30):
            try:
                self.temp.cleanup()
                return
            except PermissionError:
                if attempt == 29: raise
                time.sleep(0.2)

    def prepare(self, opener):
        return runtime.prepare(self.artifact, self.directory, opener, self.sleep)

    def error(self, code):
        return urllib.error.HTTPError(runtime.source(self.artifact),code,'DO_NOT_LOG',{},None)

    def test_success_and_verified_reuse(self):
        opener=Mock(return_value=Response()); path=self.prepare(opener)
        self.assertEqual(path.read_bytes(), b'valid jar')
        self.prepare(opener); self.assertEqual(opener.call_count,1)
        self.assertFalse(list(self.directory.glob('*.partial')))
        self.assertIn('verified_existing',self.logs.getvalue())

    def test_complete_warm_cache_never_contacts_network(self):
        artifacts=[dict(a, sha512=self.artifact['sha512'], sha256=self.artifact['sha256']) for a in runtime.load_manifest()['artifacts']]
        for a in artifacts: (self.directory/runtime.filename(a)).write_bytes(b'valid jar')
        network=Mock(side_effect=AssertionError('Network forbidden on warm cache'))
        for a in artifacts: runtime.prepare(a,self.directory,network,self.sleep)
        network.assert_not_called(); self.sleep.assert_not_called()

    def test_partial_cache_downloads_only_missing_sdk(self):
        artifacts=[dict(a, sha512=self.artifact['sha512'], sha256=self.artifact['sha256']) for a in runtime.load_manifest()['artifacts']]
        (self.directory/runtime.filename(artifacts[0])).write_bytes(b'valid jar')
        network=Mock(return_value=Response())
        for a in artifacts: runtime.prepare(a,self.directory,network,self.sleep)
        network.assert_called_once_with(runtime.source(artifacts[1]))
        self.assertEqual(len(list(self.directory.glob('*.jar'))),2)

    def test_cache_cannot_supply_its_own_checksum(self):
        target=self.directory/runtime.filename(self.artifact)
        target.write_bytes(b'corrupt')
        target.with_suffix('.jar.sha512').write_text(hashlib.sha512(b'corrupt').hexdigest())
        network=Mock()
        with self.assertRaisesRegex(runtime.PreparationError,'existing_integrity_failed'): self.prepare(network)
        network.assert_not_called()

    def test_checksum_mismatch_fails_closed(self):
        opener=Mock(return_value=Response(b'corrupt'))
        with self.assertRaisesRegex(runtime.PreparationError,'checksum_mismatch'): self.prepare(opener)
        self.assertEqual(list(self.directory.iterdir()),[]); self.sleep.assert_not_called()

    def test_partial_download(self):
        with self.assertRaisesRegex(runtime.PreparationError,'partial_download'):
            self.prepare(Mock(return_value=Response(length=999)))
        self.assertEqual(list(self.directory.iterdir()),[]); self.sleep.assert_not_called()

    def test_modified_existing_never_used(self):
        (self.directory/runtime.filename(self.artifact)).write_bytes(b'changed')
        opener=Mock()
        with self.assertRaisesRegex(runtime.PreparationError,'existing_integrity_failed'): self.prepare(opener)
        opener.assert_not_called(); self.sleep.assert_not_called()

    def test_transient_then_success(self):
        for code in (429,502,503,504):
            with self.subTest(code=code):
                opener=Mock(side_effect=[self.error(code),Response()])
                path=self.prepare(opener); path.unlink()
                self.assertEqual(opener.call_count,2)
                self.sleep.assert_called_with(60)
                self.assertIn(f'http_status={code}',self.logs.getvalue())

    def test_retry_exhaustion(self):
        opener=Mock(side_effect=self.error(429))
        with self.assertRaises(runtime.PreparationError): self.prepare(opener)
        self.assertEqual(opener.call_count,3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list],[60,120])
        self.assertEqual(list(self.directory.iterdir()),[])

    def test_permanent_http_no_retry(self):
        for code in (301,400,401,403,404,500):
            opener=Mock(side_effect=self.error(code))
            with self.assertRaises(runtime.PreparationError): self.prepare(opener)
            self.assertEqual(opener.call_count,1)
        self.sleep.assert_not_called()
        self.assertNotIn('DO_NOT_LOG',self.logs.getvalue())

    def test_tls_transport_and_unclassified_no_retry(self):
        for error in (ssl.SSLError('PRIVATE'),urllib.error.URLError(ssl.SSLError('PRIVATE')),
                      urllib.error.URLError('PRIVATE'),RuntimeError('PRIVATE')):
            opener=Mock(side_effect=error)
            with self.assertRaises(runtime.PreparationError): self.prepare(opener)
            self.assertEqual(opener.call_count,1)
        self.sleep.assert_not_called(); self.assertNotIn('PRIVATE',self.logs.getvalue())

    def test_interrupted_read_cleanup(self):
        response=Response(); response.read=Mock(side_effect=runtime.http.client.IncompleteRead(b'part',99))
        with self.assertRaisesRegex(runtime.PreparationError,'partial_download'): self.prepare(Mock(return_value=response))
        self.assertEqual(list(self.directory.iterdir()),[]); self.sleep.assert_not_called()

    def test_one_exact_redirect_only(self):
        from email.message import Message
        url = runtime.source(self.artifact)
        mirror = url.replace('repo.maven.apache.org', 'repo1.maven.org')
        def redirect(*targets):
            headers = Message()
            for target in targets:
                headers['Location'] = target
            return urllib.error.HTTPError(url,302,'PRIVATE',headers,None)
        with patch.object(urllib.request,'build_opener') as build:
            get = build.return_value.open
            for target in (url, mirror.replace('https:', 'http:'), mirror+'?token=PRIVATE',
                           mirror.replace('.org/', '.org.other/'), mirror+'x', mirror.replace('://','://user@')):
                get.reset_mock()
                get.side_effect = [redirect(target), AssertionError('denied target requested')]
                with self.assertRaisesRegex(runtime.PreparationError,'redirect_302_denied'):
                    runtime.fetch(url)
                get.assert_called_once_with(url,timeout=120)
            get.side_effect = [redirect(mirror,mirror), AssertionError('ambiguous target requested')]
            with self.assertRaises(runtime.PreparationError):
                runtime.fetch(url)
            get.reset_mock()
            get.side_effect = [redirect(mirror),redirect(url)]
            with self.assertRaisesRegex(runtime.PreparationError,'http_failure'):
                self.prepare(runtime.fetch)
            self.assertEqual(get.call_count,2)
            get.reset_mock()
            get.side_effect = [redirect(mirror),Response()]
            self.assertEqual(self.prepare(runtime.fetch).read_bytes(), b'valid jar')
            self.assertEqual(get.call_count,2)
            get.assert_called_with(mirror,timeout=120)
            self.assertNotIn('PRIVATE',self.logs.getvalue())

    def test_each_digest_required(self):
        for k in ('sha256','sha512'):
            with patch.dict(self.artifact,{k:'0'*len(self.artifact[k])}):
                with self.assertRaisesRegex(runtime.PreparationError,'checksum_mismatch'):
                    self.prepare(Mock(return_value=Response()))
                self.assertFalse(list(self.directory.iterdir()))
                target=self.directory/runtime.filename(self.artifact)
                target.write_bytes(b'valid jar')
                with self.assertRaisesRegex(runtime.PreparationError,'existing_integrity_failed'):
                    self.prepare(Mock())
                target.unlink()

    def test_legacy_four_files_rechecked_before_migration(self):
        manifest=runtime.load_manifest()
        group=[dict(a,sha256=self.artifact['sha256'],sha512=self.artifact['sha512'])
               for a in runtime.all_artifacts(manifest)]
        for a in group:
            path=self.directory/runtime.filename(a)
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b'valid jar')
        with patch.object(runtime,'verified', wraps=runtime.verified) as verify:
            network=Mock(side_effect=AssertionError('legacy hit must not download'))
            for a in group:
                runtime.prepare(a,self.directory,network)
            self.assertEqual(verify.call_count,4)
            network.assert_not_called()
        path.write_bytes(b'tampered')
        with self.assertRaisesRegex(runtime.PreparationError,'existing_integrity_failed'):
            runtime.prepare(group[-1],self.directory,network)

    def test_timeout_no_retry(self):
        network=Mock(side_effect=TimeoutError('PRIVATE'))
        with self.assertRaisesRegex(runtime.PreparationError,'timeout'):
            self.prepare(network)
        self.assertEqual(network.call_count,1)
        self.assertNotIn('PRIVATE',self.logs.getvalue())

    def test_no_redirect(self):
        self.assertIsNone(runtime.NoRedirect().redirect_request(None,None,302,'',{},'https://untrusted.invalid'))

    def test_artifact_version_and_sdk_compatibility(self):
        root=Path(__file__).resolve().parents[1]
        manifest=runtime.load_manifest()
        self.assertIn('org.robolectric:robolectric:'+manifest['robolectric_version'],(root/'android/app/build.gradle.kts').read_text())
        self.assertEqual([(a['sdk'],a['version']) for a in manifest['artifacts']],
                         [(35,'15-robolectric-13954326-i7'),(36,'16-robolectric-13921718-i7')])
        import re
        sdks=set()
        for path in (root/'android/app/src/test').rglob('*.kt'):
            for match in re.findall(r'@Config\(sdk\s*=\s*\[([^]]+)\]',path.read_text(encoding='utf-8')):
                sdks.update(int(x.strip()) for x in match.split(','))
        self.assertEqual(sdks,{a['sdk'] for a in manifest['artifacts']})
        self.assertIn('targetSdk = 36',(root/'android/app/build.gradle.kts').read_text())
        for a in manifest['artifacts']:
            self.assertTrue(runtime.source(a).startswith('https://repo.maven.apache.org/maven2/'))

    def test_gradle_init_requires_verified_files_and_sets_test_jvm(self):
        source=Path(__file__).with_name('robolectric-offline.init.gradle').read_text()
        for required in ('withType(Test).configureEach',"task.systemProperty('robolectric.dependency.dir'",
                         "task.systemProperty('robolectric.offline', 'true')",'network fallback disabled',
                         "MessageDigest.getInstance('SHA-512')",'artifact.sha512'):
            self.assertIn(required,source)


    def test_native_warm_cache_and_cold_retry(self):
        for original in runtime.load_manifest()['native_artifacts']:
            with self.subTest(extension=original['extension']):
                a = dict(original, sha512=self.artifact['sha512'], sha256=self.artifact['sha256'])
                network = Mock(side_effect=[self.error(429), Response()])
                path = runtime.prepare(a, self.directory, network, self.sleep)
                self.assertEqual(network.call_count, 2)
                self.sleep.assert_called_with(60)
                forbidden = Mock(side_effect=AssertionError('warm native cache must not download'))
                runtime.prepare(a, self.directory, forbidden, self.sleep)
                forbidden.assert_not_called()
                path.write_bytes(b'corrupt')
                with self.assertRaisesRegex(runtime.PreparationError, 'existing_integrity_failed'):
                    runtime.prepare(a, self.directory, forbidden, self.sleep)
                forbidden.assert_not_called()
                path.unlink()
                with self.assertRaisesRegex(runtime.PreparationError, 'checksum_mismatch'):
                    runtime.prepare(a, self.directory, Mock(return_value=Response(b'bad')), self.sleep)
                self.assertFalse(path.exists())

    def test_native_manifest_rejects_other_coordinates(self):
        from unittest.mock import patch
        original = runtime.load_manifest()
        for field, value in [('module', 'other'), ('version', '1.0.19'), ('extension', '../jar'), ('sha512', 'bad')]:
            manifest = json.loads(json.dumps(original))
            manifest['native_artifacts'][0][field] = value
            with patch.object(runtime.MANIFEST.__class__, 'read_text', return_value=json.dumps(manifest)):
                with self.assertRaisesRegex(runtime.PreparationError, 'invalid_manifest'):
                    runtime.load_manifest()

    @unittest.skipUnless(os.environ.get('FCA_TEST_GRADLE'), 'Set FCA_TEST_GRADLE to an installed Gradle executable for offline integration')
    def test_gradle_cold_cache_exact_coordinate_and_integrity(self):
        # Real Gradle, no Android SDK/plugin/network. Resolve from two local repositories.
        root = self.directory
        (root / '.github').mkdir()
        project = root / 'android'; project.mkdir()
        verified = root / 'verified'
        ordinary = root / 'ordinary'
        def publish(repo, group, module, version, payload):
            folder = repo / group.replace('.', '/') / module / version
            folder.mkdir(parents=True, exist_ok=True)
            jar = folder / f'{module}-{version}.jar'; jar.write_bytes(payload)
            pom = folder / f'{module}-{version}.pom'
            pom.write_text(f'<project><modelVersion>4.0.0</modelVersion><groupId>{group}</groupId><artifactId>{module}</artifactId><version>{version}</version></project>')
            return jar, pom
        jar, pom = publish(verified, 'org.robolectric', 'nativeruntime-dist-compat', '1.0.18', b'verified native')
        publish(ordinary, 'org.robolectric', 'nativeruntime-dist-compat', '1.0.18', b'wrong repository')
        publish(ordinary, 'org.robolectric', 'nativeruntime-dist-compat', '1.0.19', b'other version')
        publish(ordinary, 'example', 'unrelated', '1.0', b'ordinary dependency')
        manifest = runtime.load_manifest()
        for a, file in zip(manifest['native_artifacts'], [jar, pom]):
            a['sha512'] = runtime.digest(file)
            a['sha256'] = hashlib.sha256(file.read_bytes()).hexdigest()
        (root / '.github/robolectric_runtime.json').write_text(json.dumps(manifest))
        (project / 'settings.gradle').write_text("dependencyResolutionManagement { repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS); repositories { maven { url = uri('" + ordinary.as_posix() + "') } } }\nrootProject.name = 'offline-native-check'\n")
        build = """plugins { id 'base' }
configurations { probe }
dependencies {
 probe 'org.robolectric:nativeruntime-dist-compat:1.0.18'
 probe 'example:unrelated:1.0'
}
tasks.register('verify') { doLast {
 def files = configurations.probe.files
 assert files.find { it.name == 'nativeruntime-dist-compat-1.0.18.jar' }.text == 'verified native'
 assert files.find { it.name == 'unrelated-1.0.jar' }.text == 'ordinary dependency'
 println 'EXACT_NATIVE_AND_ORDINARY_OK'
} }
"""
        (project / 'build.gradle').write_text(build)
        script = Path(__file__).with_name('robolectric-offline.init.gradle').resolve()
        env = dict(os.environ, FCA_ROBOLECTRIC_RUNTIME_DIR=str(verified))
        def run(home):
            command = [os.environ['FCA_TEST_GRADLE'], '--offline', '--no-daemon', '--no-watch-fs', '--console=plain', '-g', str(root/home), '-I', str(script), 'verify']
            return subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=180)
        first = run('gradle-empty-1')
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertIn('EXACT_NATIVE_AND_ORDINARY_OK', first.stdout)
        # Changed Gradle file, another entirely empty Gradle home, same verified artifacts.
        (project / 'build.gradle').write_text(build + '\n// changed build configuration\n')
        second = run('gradle-empty-2')
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        # Other version is not captured by exclusiveContent.
        (project / 'build.gradle').write_text(build.replace('1.0.18', '1.0.19').replace('verified native', 'other version'))
        other = run('gradle-empty-2')
        self.assertEqual(other.returncode, 0, other.stdout + other.stderr)
        # Recheck even when Gradle itself is warm; neither corruption nor absence can fall back.
        for file in (jar, pom):
            data = file.read_bytes(); file.write_bytes(b'corrupt')
            failed = run('gradle-empty-2')
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('Native runtime integrity failed', failed.stdout + failed.stderr)
            file.write_bytes(data)
        jar.unlink()
        missing = run('gradle-empty-2')
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn('network fallback disabled', missing.stdout + missing.stderr)

if __name__=='__main__': unittest.main()
