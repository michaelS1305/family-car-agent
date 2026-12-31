"""Offline policy, provenance, archive and signature boundary tests."""
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch, Mock
import zipfile

import yaml
import verify_delivery as v
from component_scope import focused_checks, classify
from check_workflows import evaluate

ROOT = Path(__file__).parent
NOW = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
SHA = 'a' * 40


def archive(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


class Delivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.env = dict(SOURCE_RUN='7', SOURCE_ARTIFACT='42', SOURCE_SHA=SHA, SOURCE_BUILD='1000.1.23',
                        CONFIRM='true', GITHUB_ACTOR=v.REPO.split('/')[0], GITHUB_RUN_ID='77')
        self.run = dict(id=7, run_number=123, status='completed', event='push', run_attempt=1,
                        workflow_id=5, path='.github/workflows/ios.yml', head_sha=SHA,
                        repository=dict(full_name=v.REPO), head_repository=dict(full_name=v.REPO),
                        head_branch='main', conclusion='success', created_at='2026-12-31T00:00:00Z')
        self.jobs = [dict(name=n, conclusion='success') for n in
                     ('iOS validation', 'Build and sign FCA Production IPA', 'iOS required')]
        self.jobs.append(dict(name='Upload verified Production IPA to TestFlight', conclusion='skipped'))
        self.raw = archive({v.IPA: b'unchanged', v.REPORT: b'{}'})
        self.item = dict(id=42, name='ios-production-ipa-' + SHA, size_in_bytes=len(self.raw),
                         expired=False, expires_at='2027-01-07T00:00:00Z',
                         digest='sha256:' + hashlib.sha256(self.raw).hexdigest())
        self.history = [dict(id=77, display_title='TestFlight source 7')]

    def fake(self, path, binary=False):
        if binary:
            self.assertEqual(path, 'actions/artifacts/42/zip')
            return self.raw
        if 'manual.yml' in path:
            return dict(total_count=len(self.history), workflow_runs=self.history)
        return {'actions/runs/7': self.run, 'actions/workflows/ios.yml': dict(id=5),
                'compare/'+SHA+'...main': dict(status='identical'),
                'actions/runs/7/jobs?per_page=100': dict(jobs=self.jobs),
                'actions/runs/7/artifacts?per_page=100': dict(artifacts=[self.item])}[path]

    def test_manual_no_rebuild(self):
        with patch.object(v, 'api', self.fake):
            self.assertEqual(v.manual_source(self.env, self.folder, NOW), '1000.1.23')
        self.assertEqual((self.folder/v.IPA).read_bytes(), b'unchanged')

    def test_previous_or_ambiguous_attempt(self):
        self.history.append(dict(id=10, display_title='TestFlight source 7'))
        with patch.object(v, 'api', self.fake), self.assertRaisesRegex(v.UploadError, 'duplicate'):
            v.manual_source(self.env, self.folder, NOW)

    def test_untrusted_input(self):
        for k, bad in [('SOURCE_RUN','7;id'), ('SOURCE_ARTIFACT','41'), ('CONFIRM','false'),
                       ('SOURCE_BUILD','1.0.0'), ('SOURCE_SHA','b'*40), ('GITHUB_ACTOR','other')]:
            with self.subTest(k=k), patch.object(v, 'api', self.fake), self.assertRaises(v.UploadError):
                v.manual_source({**self.env,k:bad}, self.folder, NOW)

    def test_origin(self):
        for k,bad in [('event','pull_request'),('head_branch','develop'),('run_attempt',2),
                      ('status','in_progress'),('path','fork.yml'),('conclusion','failure'),
                      ('head_repository',dict(full_name='other/repo'))]:
            with self.subTest(k=k),self.assertRaises(v.UploadError):
                v.trusted({**self.run,k:bad}, SHA, '1000.1.23')

    def test_preconditions(self):
        for j in self.jobs:
            for status in ('cancelled','success','skipped','failure',None):
                if j['conclusion'] != status:
                    with patch.dict(j,conclusion=status),self.assertRaises(v.UploadError):
                        v.eligible(self.jobs)

    def test_expires_or_wrong_delivery(self):
        for values in [[], [self.item]*2, [dict(self.item,expired=True)],
                       [dict(self.item,expires_at=NOW.isoformat())], [dict(self.item,name='dev')],
                       [dict(self.item,digest=None)]]:
            with self.assertRaises(v.UploadError):
                v.artifact(values,42,SHA,NOW)

    def test_zip_and_integrity(self):
        with self.assertRaisesRegex(v.UploadError,'digest'):
            v.unpack(self.raw+b'!',self.item,self.folder)
        for path in ('../file','/abs','a/../b','file\\name'):
            with zipfile.ZipFile(io.BytesIO(archive({path.replace(chr(92),'~'):b''}).replace(b'file~name',b'file\\name'))) as z,self.assertRaises(v.UploadError):
                v.safe_zip(z)

    def test_signature_boundary(self):
        ipa=self.folder/v.IPA
        ipa.write_bytes(archive({'Payload/App.app/Info.plist':plistlib.dumps({'CFBundleShortVersionString':'1.0.0'})}))
        profile=dict(TeamIdentifier=[v.TEAM],ExpirationDate=dt.datetime(2027,1,2),
                     Entitlements={'application-identifier':v.TEAM+'.com.familycaragent.app','aps-environment':'production'})
        signer=('TeamIdentifier='+v.TEAM+'\nAuthority=Apple Distribution: Fixture').encode()
        def call(cmd, **kwargs):
            self.assertTrue(kwargs['check'])
            return Mock(stdout=plistlib.dumps(profile), stderr=signer)
        with patch.object(v.subprocess,'run',side_effect=call):
            v.signature(ipa,'1.0.0',NOW)
            for change in (dict(TeamIdentifier=['wrong']),dict(ProvisionedDevices=['dev']),
                           dict(ExpirationDate=dt.datetime(2026,1,1)),dict(Entitlements={'get-task-allow':True})):
                with patch.dict(profile,change), self.assertRaises(v.UploadError):
                    v.signature(ipa,'1.0.0',NOW)
            with self.assertRaises(v.UploadError):
                v.signature(ipa,'1.0.1',NOW)
            signer=b'TeamIdentifier=foreign'
            with self.assertRaises(v.UploadError):
                v.signature(ipa,'1.0.0',NOW)


class Policy(unittest.TestCase):
    def test_dependencies(self):
        for p in ('android/ui/OnboardingModel.kt','ios/Auth/EntryModel.swift','backend/legal_acceptance.py'):
            self.assertTrue(focused_checks([p])['legal_contract'])
        self.assertTrue(focused_checks(['android/ui/ChatScreen.kt'])['resource_contract'])
        self.assertFalse(classify(['android/ui/ChatScreen.kt'])['ios']['release'])

    def test_workflow_integrity(self):
        for f in (ROOT/'workflows').glob('*.yml'):
            data=yaml.load(f.read_text(),Loader=yaml.BaseLoader)
            for job in data['jobs'].values():
                for step in job['steps']:
                    if 'uses' in step and not step['uses'].startswith('./'):
                        self.assertRegex(step['uses'],r'@[a-f0-9]{40}$')
                    self.assertNotIn('${{ inputs.',step.get('run',''))
                    self.assertNotIn('${{ github.event.',step.get('run',''))

    def test_intel_dispatch_only(self):
        spec = yaml.load((ROOT/'workflows/ios-dev-intel-experiment.yml').read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(list(spec['on']), ['workflow_dispatch'])
        for job in spec['jobs'].values():
            for event, branch, enabled in [('push','develop','true'), ('workflow_dispatch','main','true'),
                                            ('workflow_dispatch','develop',''), ('workflow_dispatch','develop','true')]:
                ctx = dict(github=dict(event_name=event, ref='refs/heads/'+branch, repository=v.REPO),
                           vars=dict(FCA_DEV_SIGN_ENABLED=enabled))
                self.assertEqual(evaluate(job['if'],ctx), (event,branch,enabled)==('workflow_dispatch','develop','true'))

    def test_exclusive_delivery(self):
        def jobs(name):
            return yaml.load((ROOT/'workflows'/(name+'.yml')).read_text(),Loader=yaml.BaseLoader)['jobs']
        auto, backup = jobs('ios')['testflight'], jobs('ios-testflight-manual')['upload']
        for job, field in [(auto,'github.run_id'),(backup,'inputs.source_run')]:
            self.assertEqual(job['concurrency'], {'group':'testflight-source-${{ '+field+' }}',
                                                   'cancel-in-progress':'false'})
        self.assertIn('github.run_attempt',backup['if'])
        self.assertIn('GITHUB_RUN_ATTEMPT',str(auto['steps']))
        self.assertIn('SOURCE_RUN: ${{ inputs.source_run }}',(ROOT/'workflows/ios-testflight-manual.yml').read_text())
        self.assertEqual(len({v.build_number(str(i)) for i in range(1,10002)}),10001)
        self.assertEqual(v.build_number('89999999'),'9999.99.99')
        with self.assertRaises(v.UploadError):
            v.build_number('90000000')

    def test_pr_offline_boundary(self):
        spec=yaml.load((ROOT/'workflows/ios.yml').read_text(),Loader=yaml.BaseLoader)
        self.assertIn('presentation_only',spec['jobs']['scope']['outputs'])
        steps=spec['jobs']['ios']['steps']
        cond=next(s['if'] for s in steps if 'run-vehicle-queue-checks.sh' in s.get('run',''))
        for event in ('push','pull_request','workflow_dispatch'):
            for flag in ('true','false',''):
                ctx=dict(github=dict(event_name=event),needs=dict(scope=dict(outputs=dict(presentation_only=flag))))
                self.assertEqual(evaluate(cond,ctx),not (event=='pull_request' and flag=='true'))
        colors='ios/Sources/FamilyCarAgent/Appearance/FCAColors.swift'
        self.assertTrue(focused_checks([colors])['presentation_only'])
        for paths in ([],[colors,'unknown'],[colors,'ios/Sources/FamilyCarAgent/Auth/AuthCore.swift']):
            self.assertFalse(focused_checks(paths)['presentation_only'])
        for name in ('vehicle-queue','return-location','native-return-location','vehicle-sync','native-device-setup'):
            source=(ROOT.parent/'ios/Checks'/('run-'+name+'-checks.sh')).read_text()
            self.assertNotRegex(source, r'FCAColors|AppAppearance|ChatNativeAdCard')

    def test_manual_release(self):
        text=(ROOT/'workflows/ios-testflight-manual.yml').read_text()
        data=yaml.load(text,Loader=yaml.BaseLoader)
        job=data['jobs']['upload']
        self.assertEqual(set(data['on']['workflow_dispatch']['inputs']),{'source_run','artifact','version','sha','build','confirm'})
        self.assertIn('github.actor == github.repository_owner',job['if'])
        self.assertIn('refs/heads/main',job['if'])
        self.assertEqual(job['concurrency']['cancel-in-progress'],'false')
        self.assertNotRegex(text,r'49108259929|1000\.2\.91|xcodebuild|sign-fca-dev|--sign|assert ')
        self.assertNotIn('FCA_ASC',str(job['steps'][:-1]))

    def test_android_assembly(self):
        jobs=yaml.load((ROOT/'workflows/android.yml').read_text(),Loader=yaml.BaseLoader)['jobs']
        steps=jobs['android']['steps']
        apk=[s for s in steps if 'assembleDevDebug' in str(s) or 'android-development-' in str(s)]
        self.assertEqual(len(apk),2)
        for step in apk:
            self.assertIn("github.event_name == 'workflow_dispatch'",step['if'])
        self.assertNotIn('bundleProdRelease',str(steps))
        self.assertIn('bundleProdRelease',str(jobs['production-release']))
        self.assertNotIn('pull_request',jobs['production-release']['if'])


if __name__ == '__main__':
    unittest.main()
