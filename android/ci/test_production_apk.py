import unittest
from unittest.mock import patch
from types import SimpleNamespace
import verify_production_apk as v

class APKChecks(unittest.TestCase):
    def setUp(self):
        self.maps='AIza'+'A'*35
        self.key='sb_publishable_test_public_value'
        self.args=[f'Signer #1 certificate SHA-1 digest: {v.SHA1}\nSigner #1 certificate SHA-256 digest: {v.SHA256}',
                   "package: name='com.familycaragent.app' versionCode='2' versionName='1.0.0'\nsdkVersion:'34'\ntargetSdkVersion:'36'",
                   f'E: meta-data\n A: name="com.google.android.geo.API_KEY"\n A: value="{self.maps}"',
                   '"family-car-agent" "249909620080" "1:249909620080:android:c0f07c3b74400bfaee33b5"',
                   b'https://family-car-agent.onrender.com https://xrgijytfigcuxmdktvmd.supabase.co com.familycaragent.app://auth/callback '+self.key.encode(),
                   self.maps,self.key]
    def test_valid(self):
        v.verify_outputs(*self.args)
    def test_reject_modified_evidence(self):
        for index, replacement in [(0,'wrong signer'),(1,self.args[1].replace("'2'","'1'")),
                                   (1,self.args[1]+' application-debuggable'),(1,self.args[1].replace("'34'","'23'")),
                                   (2,''),(3,'"family-car-agent-dev"'),(4,b'wrong'),(5,''),(6,'sb_publishable_ci_fixture')]:
            with self.subTest(index=index):
                args=list(self.args); args[index]=replacement
                with self.assertRaises(v.VerificationError) as error: v.verify_outputs(*args)
                self.assertNotIn(self.maps,str(error.exception)); self.assertNotIn(self.key,str(error.exception))
    def test_reject_dev_endpoint_and_fixture(self):
        for value in [b'family-car-agent-dev.onrender.com',b'jouhqvbxhsvkluwkqmdg.supabase.co',b'sb_publishable_ci_fixture']:
            args=list(self.args);args[4]+=value
            with self.assertRaises(v.VerificationError):v.verify_outputs(*args)
    def test_tool_failure_is_sanitized(self):
        with patch.object(v.subprocess,'run',return_value=SimpleNamespace(returncode=1,stdout=self.maps,stderr=self.key)):
            with self.assertRaisesRegex(v.VerificationError,'^artifact_tool_failed$'):v.tool('unused')

if __name__=='__main__':unittest.main()
