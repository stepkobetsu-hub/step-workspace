import json
import os
import unittest
from unittest.mock import patch
from probe import missing_keys, request_allowed, run_probe, ORIGINS

class GuardTests(unittest.TestCase):
    def test_credentials_are_only_read_from_environment(self):
        self.assertEqual(missing_keys('kfront', {'KFRONT_LOGIN_ID':'example'}), ['KFRONT_PASSWORD'])

    def test_cross_origin_or_insecure_transmission_is_blocked(self):
        self.assertFalse(request_allowed('https://unrelated.example/login','POST','login',ORIGINS['kfront']))
        self.assertFalse(request_allowed('http://sec.kfront.jp/login','POST','login',ORIGINS['kfront']))
        self.assertFalse(request_allowed(ORIGINS['kfront']+'/anything','DELETE','login',ORIGINS['kfront']))
        self.assertFalse(request_allowed(ORIGINS['kfront']+'/anything','POST','read',ORIGINS['kfront']))
        self.assertTrue(request_allowed(ORIGINS['kfront']+'/login','POST','login',ORIGINS['kfront']))

class ResultTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_credentials_do_not_attempt_a_browser(self):
        with patch.dict(os.environ, {}, clear=True), patch('probe.async_playwright', side_effect=AssertionError('must not run')):
            result=await run_probe()
        self.assertEqual([r['code'] for r in result['results']], ['credentials_missing','credentials_missing'])
        self.assertEqual(result['mode'], 'read_only')

    async def test_exception_cannot_leak_secret_input(self):
        secret='dummy-test-secret-do-not-return'
        with patch.dict(os.environ, {'KFRONT_LOGIN_ID':'dummy','KFRONT_PASSWORD':secret},clear=True), patch('probe.async_playwright',side_effect=RuntimeError(secret)):
            result=await run_probe('kfront')
        self.assertEqual(result['results'][0]['code'],'browser_or_site_error')
        self.assertNotIn(secret,json.dumps(result))

    async def test_unknown_target_cannot_choose_an_arbitrary_url(self):
        result=await run_probe('https://unrelated.example')
        self.assertEqual(result['results'][0]['code'],'target_invalid')

if __name__=='__main__': unittest.main()
