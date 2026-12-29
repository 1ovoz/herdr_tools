"""Smoke-test a staged editor locally and through a simulated SSH transport."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import uuid


HOST = 'editor-smoke-loopback'
MARKERS = ('editor-smoke-body', '편집검증본문')
SCRIPT = Path(__file__).resolve()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_private(data, surface):
    for marker in MARKERS:
        for spelling in (marker, json.dumps(marker)[1:-1]):
            require(spelling.encode('utf-8') not in data, f'Editor body leaked to {surface}')


def bridge_worker(bridge, args):
    # Translate only the Core command envelope. The packaged host program is
    # passed as one argument to Python, with the original binary stdio pipes.
    popen = subprocess.Popen

    def loopback(command, **options):
        check_private('\0'.join(command).encode('utf-8'), 'Core argv')
        require(len(command) == 11 and command[:3] == [HOST, 'exec', '--timeout']
                and command[3].isdigit() and command[4:10] == [
                    '--on', HOST, '-i', 'python3', '-I', '-c'], 'Unexpected Core command')
        child = [sys.executable, '-I', '-B', '-c', command[10]]
        check_private('\0'.join(child).encode('utf-8'), 'host argv')
        return popen(child, **options)

    sys.path.insert(0, str(bridge.parent))
    sys.argv = [str(bridge), *args]
    with patch.object(subprocess, 'Popen', new=loopback):
        runpy.run_path(str(bridge), run_name='__main__')


def check_transport(bridge, root, remote):
    from edit_fixture import create_document
    root.mkdir()
    temp = root / 'temp'
    temp.mkdir()
    home = root / 'profile'
    state = str(root / 'state')
    env = dict(os.environ, TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
               XDG_STATE_HOME=state, LOCALAPPDATA=state, PYTHONIOENCODING='utf-8')
    entry = [str(SCRIPT), '--bridge', str(bridge)] if remote else [str(bridge)]

    def call(action, source, expected='ok', **fields):
        request = dict(action=action, source=str(source), job=uuid.uuid4().hex, **fields)
        if remote:
            request['on'] = HOST
        command = [sys.executable, '-B', *entry, '--hc', HOST, '--home', str(home),
                   '--request', json.dumps(request)]
        check_private('\0'.join(command).encode('utf-8'), 'bridge argv')
        result = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=45)
        check_private(result.stderr, 'bridge stderr')
        if action != 'text':
            check_private(result.stdout, 'bridge response')
        require(result.returncode == 0, f'{action} process failed ({result.returncode})')
        reply = json.loads(result.stdout)
        status = 'ok' if reply.get('ok') is True else reply.get('code')
        require(status == expected, f'{action} failed with unexpected status')
        return reply

    for name, prefix, newline, bom in (('.env', 'VALUE=', '\r\n', b''),
                                       ('note.md', '# ', '\n', b'\xef\xbb\xbf')):
        source = root / name
        versions = [f'{prefix}{MARKERS[0]} {MARKERS[1]} {index}\n' for index in range(4)]
        create_document(source, bom + versions[0].replace('\n', newline).encode('utf-8'))
        opened = call('text', source)
        require(opened.get('text') == versions[0] and bool(opened.get('editToken')),
                f'{name} did not open with the expected text and edit token')
        initial_token = opened['editToken']

        def save(text, token, expected='ok'):
            handoff = call('edit-prepare', source)
            body = Path(handoff['path'])
            require(body.parent.parent.resolve() == temp.resolve(), 'Handoff escaped test directory')
            body.write_text(json.dumps(dict(text=text, editToken=token)), encoding='utf-8')
            saved = call('save-text', source, expected, ticket=handoff['ticket'])
            require(not body.parent.exists(), 'Handoff directory remains after save')
            require(not list(root.glob('.herdr-edit-*.part')), 'Save staging file remains')
            if expected == 'ok':
                require(source.read_bytes() == bom + text.replace('\n', newline).encode('utf-8'),
                        f'{name} save changed the expected bytes')
            return saved

        first = save(versions[1], initial_token)
        second = save(versions[2], first['editToken'])
        require(len({initial_token, first['editToken'], second['editToken']}) == 3, 'Edit token did not advance')
        save(versions[3], initial_token, 'edit_conflict')
        require(source.read_bytes() == bom + versions[2].replace('\n', newline).encode('utf-8'),
                f'{name} stale edit overwrote the saved bytes')
        reopened = call('text', source)
        require(reopened.get('text') == versions[2] and reopened.get('editToken') == second['editToken'],
                f'{name} did not reopen with the latest text and token')

    logs = list((home / 'data' / 'herdr-mod-kit' / 'logs').glob('*.jsonl'))
    require(bool(logs), 'Bridge produced no diagnostic log')
    for log in logs:
        check_private(log.read_bytes(), 'bridge log')
    require(not list(temp.glob('herdr-edit-*')), 'Editor handoff remains')


def cpu_time():
    if os.name == 'posix':
        import resource
        children = resource.getrusage(resource.RUSAGE_CHILDREN)
        return time.process_time() + children.ru_utime + children.ru_stime
    return time.process_time()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path)
    bridge = parser.parse_args().kit.resolve() / 'common' / 'bridge.py'
    require(bridge.is_file() and bridge.with_name('file_host.py').is_file(), 'Staged editor files are missing')
    with tempfile.TemporaryDirectory(prefix='herdr editor-') as directory:
        root = Path(directory).resolve()
        for label, remote in (('local', False), ('remote-stdio-loopback', True)):
            wall, cpu = time.perf_counter(), cpu_time()
            check_transport(bridge, root / label, remote)
            scope = 'runner + waited children' if os.name == 'posix' else 'runner only'
            print(f'{label}: passed; wall {time.perf_counter() - wall:.3f}s, CPU {cpu_time() - cpu:.3f}s ({scope})')
    print('Remote transport used a local Python child over stdio. No SSH server was contacted.')


if __name__ == '__main__':
    if len(sys.argv) > 2 and sys.argv[1] == '--bridge':
        bridge_worker(Path(sys.argv[2]), sys.argv[3:])
    else:
        sys.path.insert(0, str(SCRIPT.parents[1] / 'personal-files'))
        main()
