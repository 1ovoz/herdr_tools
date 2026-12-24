"""Run on lab; stdout contains only quota data, never credentials or responses."""
import concurrent.futures
import datetime
import email.utils
import json
import math
import os
import selectors
import shutil
import signal
import subprocess
import ssl
import sys
from pathlib import Path
import time
import urllib.error
import urllib.request

CODEX_CLI_TIMEOUT = 12

def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

def normalize(provider, data):
    if provider == 'codex':
        windows = data.get('rate_limit') or {}
        week = next((w for w in windows.values() if isinstance(w, dict) and w.get('limit_window_seconds') == 604800), {})
        used, reset = week.get('used_percent'), week.get('reset_at')
    else:
        week = data.get('seven_day') or {}
        used, reset = week.get('utilization'), week.get('resets_at')
        try:
            reset = datetime.datetime.fromisoformat(reset.replace('Z', '+00:00')).timestamp()
        except (AttributeError, TypeError, ValueError, OverflowError):
            reset = None
    if not number(used) or used < 0:
        raise ValueError('weekly quota unavailable')
    result = {'used': used, 'reset': reset if number(reset) and reset > 0 else None}
    if provider == 'claude':
        for limit in data.get('limits') or []:
            if not isinstance(limit, dict) or limit.get('kind') != 'weekly_scoped':
                continue
            model = ((limit.get('scope') or {}).get('model') or {})
            if str(model.get('display_name', '')).casefold() != 'fable':
                continue
            value = limit.get('percent')
            if number(value) and value >= 0:
                result['fable'] = normalize('claude', {'seven_day': {'utilization': value, 'resets_at': limit.get('resets_at')}})
                break
    return result

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def retry_after(value, now):
    if not value:
        return None
    try:
        delay = float(value)
    except ValueError:
        try:
            delay = email.utils.parsedate_to_datetime(value).timestamp() - now
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0, math.ceil(delay)) if math.isfinite(delay) else None

def antigravity_windows(report):
    names = {'gemini models': 'gemini', 'claude and gpt models': 'claude_gpt'}
    windows = {'weekly limit remaining': 'weekly', 'five hour limit remaining': 'five_hour'}
    groups = {}
    for line in report.splitlines():
        fields = [field.strip() for field in line.split('\t')]
        if len(fields) not in (3, 4):
            continue
        group = names.get(fields[0].casefold())
        window = windows.get(fields[1].casefold())
        if not group or not window or not fields[2].endswith('%'):
            continue
        try:
            left = float(fields[2][:-1])
        except ValueError:
            continue
        if not 0 <= left <= 100:
            continue
        reset = None
        if len(fields) == 4:
            try:
                stamp = datetime.datetime.fromisoformat(fields[3].replace('Z', '+00:00'))
                if stamp.tzinfo and stamp.timestamp() > 0:
                    reset = stamp.timestamp()
            except (ValueError, OSError, OverflowError):
                pass
        groups.setdefault(group, {})[window] = {'used': round(100 - left, 2), 'reset': reset}
    return groups

def mac_cli(home, name):
    candidates = (home / '.local/bin' / name, Path('/opt/homebrew/bin') / name, Path('/usr/local/bin') / name)
    return next((path for path in candidates if path.is_file() and os.access(path, os.X_OK)), None)


def stop_cli_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        process.kill()


def collect_antigravity():
    home = Path.home()
    if os.name == 'nt':
        exe = Path(os.environ.get('LOCALAPPDATA', home / 'AppData' / 'Local')) / 'agy/bin/agy.exe'
    elif sys.platform == 'darwin':
        exe = mac_cli(home, 'agy')
    else:
        exe = home / '.local/bin/agy'
        if not exe.is_file():
            exe = shutil.which('agy', path=os.defpath) or exe
    try:
        if exe is None:
            raise FileNotFoundError
        command = [str(exe), '--print', '/usage', '--print-timeout', '12s']
        if sys.platform == 'darwin':
            with subprocess.Popen(command, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, start_new_session=True, encoding='utf-8', errors='replace') as process:
                try:
                    stdout, _ = process.communicate(timeout=17)
                finally:
                    stop_cli_group(process)
            code = process.returncode
        else:
            result = subprocess.run(command, cwd=home, stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=17, encoding='utf-8', errors='replace',
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            stdout, code = result.stdout, result.returncode
    except FileNotFoundError:
        return {'code': 'agy_missing', 'error': 'Install Antigravity CLI'}
    except subprocess.TimeoutExpired:
        return {'code': 'agy_timeout', 'error': 'Antigravity timed out'}
    if code:
        return {'code': 'agy_unavailable', 'error': 'Check agy /usage on this machine'}
    groups = antigravity_windows(stdout)
    if not groups:
        return {'code': 'agy_no_quota', 'error': 'Antigravity quota unavailable'}
    return {'groups': groups}

def mac_claude_snapshot(home):
    # Claude Code saves its own /usage response here, including the observation time.
    missing = {'code': 'claude_usage_cache_unavailable', 'error': 'Open /usage in Claude Code on this Mac'}
    path = Path(os.environ.get('CLAUDE_CONFIG_DIR') or home) / '.claude.json'
    try:
        with path.open(encoding='utf8') as stream:
            cache = json.loads(stream.read(8 * 1024**2 + 1)).get('cachedUsageUtilization') or {}
        observed = cache.get('fetchedAtMs')
        if not number(observed) or not 0 <= time.time() - observed / 1000 < 3600:
            return missing
        data = cache['utilization']
        if not data.get('seven_day'):
            week = next(entry for entry in data.get('limits', []) if entry.get('kind') == 'weekly_all')
            data = {**data, 'seven_day': {'utilization': week.get('percent'), 'resets_at': week.get('resets_at')}}
        result = normalize('claude', data)
        if result['reset'] and result['reset'] <= time.time():
            return missing
        return {**result, 'at': observed / 1000}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, StopIteration):
        return missing


def codex_cli_week(response):
    limits = response['rateLimits']
    week = next((limits.get(key) for key in ('primary', 'secondary')
                 if (limits.get(key) or {}).get('windowDurationMins') == 10080), {})
    return normalize('codex', {'rate_limit': {'weekly': {'limit_window_seconds': 604800,
                      'used_percent': week.get('usedPercent'), 'reset_at': week.get('resetsAt')}}})


def mac_codex_quota(home):
    # Ask the signed-in CLI for quota when it manages credentials in Keychain.
    exe = mac_cli(home, 'codex')
    unavailable = {'code': 'codex_cli_unavailable', 'error': 'Check the signed-in Codex CLI on this Mac', 'via': 'cli'}
    if exe is None:
        return unavailable
    try:
        process = subprocess.Popen([str(exe), 'app-server'], cwd=home, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return unavailable
    with process, selectors.DefaultSelector() as ready:
        deadline = time.monotonic() + CODEX_CLI_TIMEOUT
        buffer = b''
        try:
            ready.register(process.stdout, selectors.EVENT_READ)
            def request(message):
                nonlocal buffer
                process.stdin.write((json.dumps(message) + '\n').encode('utf8'))
                process.stdin.flush()
                if 'id' not in message:
                    return
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('CLI reply timed out')
                    if b'\n' not in buffer:
                        if len(buffer) >= 1024 * 1024 or not ready.select(remaining):
                            raise ValueError('incomplete CLI reply')
                        chunk = os.read(process.stdout.fileno(), 65536)
                        if not chunk:
                            raise ValueError('incomplete CLI reply')
                        buffer += chunk
                        continue
                    line, _, buffer = buffer.partition(b'\n')
                    if len(line) > 1024 * 1024:
                        raise ValueError('CLI reply is too large')
                    reply = json.loads(line)
                    if reply.get('id') == message['id']:
                        return reply['result']
            request({'id': 1, 'method': 'initialize', 'params': {
                'clientInfo': {'name': 'herdr-mod-kit', 'version': '1'}}})
            request({'method': 'initialized'})
            response = request({'id': 2, 'method': 'account/rateLimits/read', 'params': {}})
            return {**codex_cli_week(response), 'via': 'cli'}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return unavailable
        finally:
            stop_cli_group(process)


def valid_header(value):
    return isinstance(value,str) and bool(value) and value.isascii() and value.isprintable() and not any(c.isspace() for c in value)

def collect(provider):
    try:
        if provider == 'antigravity':
            return collect_antigravity()
        home = Path.home()
        mac = sys.platform == 'darwin'
        fallback = mac_codex_quota if provider == 'codex' else mac_claude_snapshot
        if provider == 'codex':
            path = Path(os.environ.get('CODEX_HOME', str(home / '.codex'))) / 'auth.json'
            url = 'https://chatgpt.com/backend-api/wham/usage'
        else:
            path = Path(os.environ.get('CLAUDE_CONFIG_DIR', str(home / '.claude'))) / '.credentials.json'
            url = 'https://api.anthropic.com/api/oauth/usage'
        try:
            auth = json.loads(path.read_text())
        except (FileNotFoundError, PermissionError, ValueError):
            if mac:
                return fallback(home)
            raise
        section = 'tokens' if provider == 'codex' else 'claudeAiOauth'
        tokens = auth.get(section) if isinstance(auth, dict) else None
        tokens = tokens if isinstance(tokens, dict) else {}
        token = tokens.get('access_token' if provider == 'codex' else 'accessToken')
        expires = tokens.get('expiresAt')
        account=tokens.get('account_id') if provider=='codex' else None
        if (not valid_header(token) or (account is not None and not valid_header(account)) or
                (number(expires) and expires <= time.time() * 1000)):
            if mac:
                return fallback(home)
            return {'error': '구독 로그인 필요'}
        if provider == 'codex':
            headers = {'Authorization': 'Bearer ' + token}
            if account:
                headers['ChatGPT-Account-Id'] = account
        else:
            headers = {'Authorization': 'Bearer ' + token, 'anthropic-beta': 'oauth-2025-04-20'}
        headers['User-Agent'] = 'Herdr-Lab-Usage/1.0'
        request = urllib.request.Request(url, headers=headers)
        tls=ssl.create_default_context()
        tls.minimum_version=ssl.TLSVersion.TLSv1_2
        opener=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=tls))
        with opener.open(request, timeout=12) as response:
            raw = response.read(1048577)
        if len(raw) > 1048576:
            return {'error': '응답 크기 초과'}
        return normalize(provider, json.loads(raw))
    except FileNotFoundError:
        return {'error': 'lab 로그인 파일 없음'}
    except urllib.error.HTTPError as error:
        error.close()
        if sys.platform == 'darwin' and error.code == 401:
            return fallback(home)
        if error.code == 429:
            return {'error': 'Rate limited', 'status': 429, 'retry_after': retry_after(error.headers.get('Retry-After') if error.headers else None, time.time())}
        return {'error': {401: 'lab 재로그인 필요', 403: '사용량 조회 거부', 429: '요청 제한 · 잠시 후 재시도'}.get(error.code, '조회 오류 HTTP ' + str(error.code))}
    except ValueError:
        return {'error': '주간 사용량 확인 불가'}
    except Exception:
        return {'error': 'lab 사용량 연결 실패'}

def main():
    providers = [provider for provider in ('codex', 'claude', 'antigravity') if not sys.argv[1:] or provider in sys.argv[1:]]
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        results = dict(zip(providers, pool.map(collect, providers)))
    print(json.dumps({'at': time.time(), **results}, ensure_ascii=False))

if __name__ == '__main__':
    main()
