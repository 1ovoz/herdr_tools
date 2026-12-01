"""Install two real Windows archives into a disposable Herdr profile."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('previous',type=Path)
    parser.add_argument('current',type=Path)
    parser.add_argument('--features', help='Install the previous archive with a specific comma-separated feature selection')
    parser.add_argument('--same-version', action='store_true', help='Verify replacement of a published build with updated Usage code')
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='herdr-upgrade-') as tmp:
        root=Path(tmp)
        profile=root/'profile'
        (profile/'layouts').mkdir(parents=True)
        layout=profile/'layouts'/'main.json'
        shutil.copyfile(Path(__file__).parent/'fixtures/main.json',layout)
        keys=profile/'keys.json'
        keys.write_bytes(b'{"global":{"ctrl-w":"user.binding"}}')
        settings=profile/'settings.json'
        settings.write_bytes(b'{"fixture":"user settings"}')
        shared=profile/'shared.json'
        shared.write_text(json.dumps({'herdr-kit-usage.source.codex':{'host':None},
                                      'herdr-kit-usage.source.claude':{'host':'lab'}}), encoding='utf8')
        agents=profile/'mods'/'agents'
        agents.mkdir(parents=True)
        (agents/'mod.json').write_text('{"place":"none"}',encoding='utf8')
        (agents/'main.js').write_text('import { View, div } from "gpui-kit";\nexport default class Agents extends View { render() { return div(); } }\n',encoding='utf8')
        originals={p:p.read_bytes() for p in (keys,layout,settings,shared,agents/'mod.json',agents/'main.js')}
        state=profile/'data'/'herdr-mod-kit'/'install.json'
        for label,archive in [('previous',args.previous),('current',args.current)]:
            with ZipFile(archive) as zipped:
                assert zipped.testzip() is None
                zipped.extractall(root/label)
        def run(label,action,*options):
            tool=root/label/'Herdr-Mod-Kit'/'kit.py'
            subprocess.run([sys.executable,'-B','-X','utf8',str(tool),action,
                            '--app-home',str(profile),*options],check=True)
        selection=('--features',args.features) if args.features else ()
        run('previous','install','--usage-machine','previous-machine',*selection)
        old=json.loads(state.read_text(encoding='utf8'))
        run('current','install')
        new=json.loads(state.read_text(encoding='utf8'))
        if args.same_version:
            assert old['version'] == new['version']
            usage = Path('mods/herdr-kit-usage/main.js')
            current = (root/'current'/'Herdr-Mod-Kit'/usage).read_bytes()
            assert (root/'previous'/'Herdr-Mod-Kit'/usage).read_bytes() != current
            assert (profile/usage).read_bytes() == current
        else:
            assert old['version'] != new['version']
        assert new['features']==old['features'] and new['usage_machine']=='previous-machine'
        assert (profile/'mods'/'herdr-kit-version'/'main.js').is_file()
        kit_layout=json.loads((profile/'layouts'/'herdr-mod-kit.json').read_text(encoding='utf8'))
        def nodes(value):
            if isinstance(value,dict):
                yield value
                for child in value.values():
                    yield from nodes(child)
            elif isinstance(value,list):
                for child in value:
                    yield from nodes(child)
        assert any(n.get('mod')=='herdr-kit-version' and n['props']['version']==new['version']
                   for n in nodes(kit_layout))
        package=root/'current'/'Herdr-Mod-Kit'
        if (package/'mods'/'herdr-kit-agents').is_dir():
            assert kit_layout['toast']=='herdr-kit-version'
            assert any(n.get('mod')=='herdr-kit-agents' for n in nodes(kit_layout))
            for name, files in {'herdr-kit-agents':('mod.json','main.js'),
                                'herdr-kit-version':('mod.json','main.js','toast.js','unread.js')}.items():
                for filename in files:
                    path=Path('mods')/name/filename
                    assert (profile/path).read_bytes()==(package/path).read_bytes()
            for filename in ('document-annotations.js','document-play.js'):
                path=Path('mods')/'herdr-kit-pdf'/filename
                if 'pdf' in new['features']:
                    assert (profile/path).read_bytes()==(package/path).read_bytes()
                else:
                    assert not (profile/path).exists()
        assert (state.parent/'backups'/new['backup']/'install.json').is_file()
        run('current','install')
        run('current','diagnose')
        assert all(p.read_bytes()==value for p,value in originals.items())
        print(f"Verified {old['version']} -> {new['version']} -> reinstall ({','.join(new['features'])}); keys, settings, layout, stock Agents and usage sources preserved.")


if __name__=='__main__':
    main()
