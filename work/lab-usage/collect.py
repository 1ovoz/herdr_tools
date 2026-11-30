"""Run on lab; stdout contains only quota data, never credentials or responses."""
import concurrent.futures
import datetime
import email.utils
import json
import math
import os
import shutil
import subprocess
import ssl
import sys
from pathlib import Path
import time
import urllib.error
import urllib.request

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

def collect_antigravity():
    home = Path.home()
    if os.name == 'nt':
        exe = Path(os.environ.get('LOCALAPPDATA', home / 'AppData' / 'Local')) / 'agy/bin/agy.exe'
    else:
        exe = home / '.local/bin/agy'
        if not exe.is_file():
            exe = shutil.which('agy', path=os.defpath) or exe
    try:
        result = subprocess.run([str(exe), '--print', '/usage', '--print-timeout', '12s'],
                                cwd=home, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=17, encoding='utf-8', errors='replace',
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except FileNotFoundError:
        return {'code': 'agy_missing', 'error': 'Install Antigravity CLI'}
    except subprocess.TimeoutExpired:
        return {'code': 'agy_timeout', 'error': 'Antigravity timed out'}
    if result.returncode:
        return {'code': 'agy_unavailable', 'error': 'Check agy /usage on this machine'}
    groups = antigravity_windows(result.stdout)
    if not groups:
        return {'code': 'agy_no_quota', 'error': 'Antigravity quota unavailable'}
    return {'groups': groups}

def collect(provider):
    try:
        if provider == 'antigravity':
            return collect_antigravity()
        home = Path.home()
        if provider == 'codex':
            path = Path(os.environ.get('CODEX_HOME', str(home / '.codex'))) / 'auth.json'
            auth = json.loads(path.read_text())
            tokens = auth.get('tokens') or {}
            token = tokens.get('access_token')
            headers = {'Authorization': 'Bearer ' + token} if token else {}
            if tokens.get('account_id'):
                headers['ChatGPT-Account-Id'] = tokens['account_id']
            url = 'https://chatgpt.com/backend-api/wham/usage'
        else:
            path = Path(os.environ.get('CLAUDE_CONFIG_DIR', str(home / '.claude'))) / '.credentials.json'
            auth = json.loads(path.read_text())
            token = (auth.get('claudeAiOauth') or {}).get('accessToken')
            headers = {'Authorization': 'Bearer ' + token, 'anthropic-beta': 'oauth-2025-04-20'} if token else {}
            url = 'https://api.anthropic.com/api/oauth/usage'
        if not token:
            return {'error': '구독 로그인 필요'}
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
