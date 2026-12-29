import unittest
import io
import json
import os
from pathlib import Path
import ssl
import tempfile
import time
import urllib.error
from unittest.mock import patch
import collect

class Limits(unittest.TestCase):
    def test_reject_expired_or_invalid_headers_before_network(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,{'CODEX_HOME':directory}), \
                patch.object(collect.sys,'platform','linux'), patch.object(collect.urllib.request,'build_opener') as build:
            for invalid in ({'access_token':'fixture\nline'}, {'expiresAt':1},
                            {'account_id':42}, {'account_id':'abc\r\ninvalid'}):
                with self.subTest(case=list(invalid)):
                    auth={'tokens':{'access_token':'fixture',**invalid}}
                    (Path(directory)/'auth.json').write_text(json.dumps(auth))
                    self.assertEqual(collect.collect('codex'),{'error':'구독 로그인 필요'})
                    build.assert_not_called()
                    build.reset_mock()

    def test_antigravity_reads_each_group_and_window_independently(self):
        report = ("Claude and GPT models\tWeekly Limit Remaining\t25%\t1970-01-01T00:00:00Z\n"
                  "Gemini Models\tFive Hour Limit Remaining\t87.25%\t2030-01-01T00:00:00Z\n"
                  "Gemini Models\tWeekly Limit Remaining\t100%\tbad\n"
                  "Claude and GPT models\tFive Hour Limit Remaining\t103%\tbad\n")
        groups = collect.antigravity_windows(report)
        self.assertEqual(groups, {
            'gemini': {'five_hour': {'used': 12.75, 'reset': 1893456000},
                       'weekly': {'used': 0, 'reset': None}},
            'claude_gpt': {'weekly': {'used': 75, 'reset': None}}})
    def test_credentials_use_verified_tls_and_redirects_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,{'CODEX_HOME':directory}):
            (Path(directory)/'auth.json').write_text(json.dumps({'tokens':{'access_token':'fixture'}}))
            with patch.object(collect.urllib.request,'build_opener') as build:
                build.return_value.open.return_value=io.BytesIO(b'{"rate_limit":{}}')
                collect.collect('codex')
                policy,https=build.call_args.args
                self.assertIsNone(policy.redirect_request(None,None,302,'',{},'https://example.invalid'))
                self.assertTrue(https._context.check_hostname)
                self.assertEqual(https._context.verify_mode,ssl.CERT_REQUIRED)
                self.assertGreaterEqual(https._context.minimum_version,ssl.TLSVersion.TLSv1_2)
                request=build.return_value.open.call_args.args[0]
                self.assertEqual(request.full_url,'https://chatgpt.com/backend-api/wham/usage')
    def test_macos_claude_cache_uses_snapshot_time_and_expires(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': tmp}), \
                patch.object(collect.sys, 'platform', 'darwin'), patch.object(collect.time, 'time', return_value=10000):
            path = Path(tmp) / '.claude.json'
            cache = {'fetchedAtMs': 9900000, 'utilization': {'seven_day': {'utilization': 24}}}
            path.write_text(json.dumps({'cachedUsageUtilization': cache}))
            self.assertEqual(collect.collect('claude'), {'used': 24, 'reset': None, 'at': 9900})
            cache['fetchedAtMs'] = 6000000
            path.write_text(json.dumps({'cachedUsageUtilization': cache}))
            self.assertEqual(collect.collect('claude')['code'], 'claude_usage_cache_unavailable')

    def test_macos_codex_cli_quota_selects_the_week(self):
        data = {'rateLimits': {'primary': {'usedPercent': 67, 'windowDurationMins': 10080, 'resetsAt': 987},
                               'secondary': {'usedPercent': 2, 'windowDurationMins': 300}}}
        self.assertEqual(collect.codex_cli_week(data), {'used': 67, 'reset': 987})

    def test_macos_fallback_accepts_a_stale_credential_file(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True), \
                patch.object(collect.sys, 'platform', 'darwin'), patch.object(collect.time, 'time', return_value=10000), \
                patch.object(collect.Path, 'home', return_value=Path(tmp)), \
                patch.object(collect, 'mac_codex_quota', return_value={'used': 19}), \
                patch.object(collect, 'mac_claude_snapshot', return_value={'used': 24}), \
                patch.object(collect.urllib.request, 'build_opener') as build:
            auth = Path(tmp) / '.codex/auth.json'
            credentials = Path(tmp) / '.claude/.credentials.json'
            auth.parent.mkdir()
            credentials.parent.mkdir()
            auth.write_text('{"tokens":{}}')
            credentials.write_text(json.dumps({'claudeAiOauth': {'accessToken': 'fixture', 'expiresAt': 9900000}}))
            self.assertEqual(collect.collect('codex'), {'used': 19})
            self.assertEqual(collect.collect('claude'), {'used': 24})
            build.assert_not_called()
            auth.write_text('{"tokens":{"access_token":"fixture"}}')
            build.return_value.open.side_effect = urllib.error.HTTPError('fixture', 401, 'expired', {}, io.BytesIO())
            self.assertEqual(collect.collect('codex'), {'used': 19})
            build.return_value.open.side_effect = urllib.error.HTTPError('fixture', 429, 'limit', {'Retry-After': '90'}, io.BytesIO())
            self.assertEqual(collect.collect('codex')['retry_after'], 90)

    @unittest.skipIf(os.name == 'nt', 'Homebrew paths require a POSIX host')
    def test_macos_uses_apple_silicon_homebrew_agy(self):
        exe = Path('/opt/homebrew/bin/agy')
        with patch.object(collect.sys, 'platform', 'darwin'), \
                patch.object(collect.Path, 'is_file', lambda path: path == exe), \
                patch.object(collect.os, 'access', return_value=True), \
                patch.object(collect.subprocess, 'Popen') as popen, \
                patch.object(collect.os, 'killpg', create=True):
            process = popen.return_value.__enter__.return_value
            process.communicate.return_value = ('Gemini Models\tWeekly Limit Remaining\t75%\n', '')
            process.returncode = 0
            self.assertEqual(collect.collect_antigravity()['groups']['gemini']['weekly']['used'], 25)
            self.assertEqual(popen.call_args.args[0][0], str(exe))

    @unittest.skipUnless(os.name == 'nt', 'Windows LocalAppData executable path')
    def test_windows_uses_local_app_data_agy(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {'LOCALAPPDATA': home}), \
                patch.object(collect.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = 'Gemini Models\tWeekly Limit Remaining\t75%\n'
            self.assertEqual(collect.collect_antigravity()['groups']['gemini']['weekly']['used'], 25)
            self.assertEqual(run.call_args.args[0][0], str(Path(home) / 'agy/bin/agy.exe'))

    @unittest.skipIf(os.name == 'nt', 'macOS CLI fixture uses a POSIX executable')
    def test_codex_cli_fallback_only_requests_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            executable = home / '.local/bin/codex'
            executable.parent.mkdir(parents=True)
            executable.write_text("""#!/usr/bin/env python3
import json, sys
assert sys.argv[1:] == ['app-server']
for method in ('initialize', 'initialized', 'account/rateLimits/read'):
    request = json.loads(sys.stdin.readline())
    assert request['method'] == method
    if 'id' in request:
        result = {} if method == 'initialize' else {
            'rateLimits': {'secondary': {'windowDurationMins': 10080, 'usedPercent': 31, 'resetsAt': 222}}}
        print(json.dumps({'id': request['id'], 'result': result}), flush=True)
""")
            executable.chmod(0o700)
            self.assertEqual(collect.mac_codex_quota(home), {'used': 31, 'reset': 222, 'via': 'cli'})

    @unittest.skipIf(os.name == 'nt', 'macOS CLI fixture uses a POSIX executable')
    def test_codex_timeout_releases_a_child_holding_the_output_pipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            executable = home / '.local/bin/codex'
            executable.parent.mkdir(parents=True)
            executable.write_text("""#!/usr/bin/env python3
import subprocess, sys, time
subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(4)'])
time.sleep(4)
""")
            executable.chmod(0o700)
            start = time.monotonic()
            with patch.object(collect, 'CODEX_CLI_TIMEOUT', 0.5):
                self.assertEqual(collect.mac_codex_quota(home)['code'], 'codex_cli_unavailable')
            self.assertLess(time.monotonic() - start, 3)

    def test_retry_after_supports_seconds_and_http_date(self):
        self.assertEqual(collect.retry_after('87', 0),87)
        self.assertEqual(collect.retry_after('Thu, 01 Jan 1970 00:02:00 GMT', 20),100)
        self.assertIsNone(collect.retry_after('invalid',0))
    def test_fable_uses_scoped_limit_not_weekly_share(self):
        data = {'seven_day': {'utilization': 48}, 'weekly_scoped_shares': [{'used_percent_of_weekly': 37}], 'limits': [{'kind': 'weekly_scoped', 'percent': 73, 'resets_at': '2030-01-01T00:00:00Z', 'scope': {'model': {'display_name': 'Fable'}}}]}
        self.assertEqual(collect.normalize('claude', data)['fable'], {'used': 73, 'reset': 1893456000})
    def test_invalid_fable_does_not_hide_total(self):
        data = {'seven_day': {'utilization': 48}, 'limits': [{'kind': 'weekly_scoped', 'percent': 'bad', 'scope': {'model': {'display_name': 'Fable'}}}]}
        self.assertEqual(collect.normalize('claude', data)['used'], 48)
        self.assertNotIn('fable', collect.normalize('claude', data))
    def test_codex_selects_week_by_duration(self):
        data = {'rate_limit': {'primary_window': {'used_percent': 9, 'limit_window_seconds': 604800, 'reset_at': 1900000000}, 'secondary_window': {'used_percent': 5, 'limit_window_seconds': 18000}}}
        self.assertEqual(collect.normalize('codex', data), {'used': 9, 'reset': 1900000000})
    def test_claude_zero_and_iso_reset(self):
        self.assertEqual(collect.normalize('claude', {'seven_day': {'utilization': 0, 'resets_at': '2030-01-01T00:00:00Z'}}), {'used': 0, 'reset': 1893456000})
    def test_missing_week_is_unavailable(self):
        with self.assertRaises(ValueError): collect.normalize('codex', {'rate_limit': {'primary_window': {'used_percent': 3, 'limit_window_seconds': 18000}}})
    def test_invalid_percent(self):
        for n in [True, -1, float('nan'), 'token-secret']:
            with self.assertRaises(ValueError): collect.normalize('claude', {'seven_day': {'utilization': n}})
    def test_over_limit_and_bad_reset(self):
        self.assertEqual(collect.normalize('claude', {'seven_day': {'utilization': 110, 'resets_at': 'bad'}}), {'used': 110, 'reset': None})

if __name__ == '__main__': unittest.main()
