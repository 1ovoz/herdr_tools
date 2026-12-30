"""Install two archives for the current platform into a disposable Herdr profile."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile


def nodes(value):
    if isinstance(value,dict):
        yield value
        for child in value.values():
            yield from nodes(child)
    elif isinstance(value,list):
        for child in value:
            yield from nodes(child)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('previous',type=Path)
    parser.add_argument('current',type=Path)
    parser.add_argument('--features', help='Install the previous archive with a specific comma-separated feature selection')
    parser.add_argument('--same-version', action='store_true', help='Verify replacement of a published build with the same version')
    parser.add_argument('--current-layout', type=Path, help='Replace the source profile layout before installing the current archive')
    parser.add_argument('--app', type=Path, help='Use an alternate Herdr desktop executable')
    parser.add_argument('--resized-layout', action='store_true', help='Verify a locally resized layout survives upgrade and reinstall')
    parser.add_argument('--editor-files', action='store_true', help='Exercise existing Herdr editor metadata in the installed profile')
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='herdr-upgrade-') as tmp:
        root=Path(tmp)
        profile=root/'profile'
        (profile/'layouts').mkdir(parents=True)
        layout=profile/'layouts'/'main.json'
        shutil.copyfile(Path(__file__).parent/'fixtures/main.json',layout)
        keys=profile/'keys.json'
        shortcut='cmd-w' if sys.platform=='darwin' else 'ctrl-w'
        keys.write_text(json.dumps({'global':{shortcut:'user.binding'}}),encoding='utf8')
        settings=profile/'settings.json'
        settings.write_bytes(b'{"fixture":"user settings"}')
        shared=profile/'shared.json'
        shared.write_text(json.dumps({'herdr-kit-usage.source.codex':{'host':None},
                                      'herdr-kit-usage.source.claude':{'host':'lab'}}), encoding='utf8')
        agents=profile/'mods'/'agents'
        agents.mkdir(parents=True)
        (agents/'mod.json').write_text('{"place":"none"}',encoding='utf8')
        (agents/'main.js').write_text('import { View, div } from "gpui-kit";\nexport default class Agents extends View { render() { return div(); } }\n',encoding='utf8')
        spaces=profile/'mods'/'spaces'
        shutil.copytree(agents,spaces)
        stock_storage=profile/'data'/'spaces'/'store.json'
        stock_storage.parent.mkdir(parents=True)
        folded='[null,"lab"]'
        stock_storage.write_text(json.dumps({'machines.folded':folded,'machines.reconnecting':'{}'}),encoding='utf8')
        clicks=profile/'layouts'/'.state'/'herdr-mod-kit.json'
        clicks.parent.mkdir()
        clicks.write_text('{}',encoding='utf8')
        originals={p:p.read_bytes() for p in (keys,layout,settings,shared,clicks,stock_storage,*agents.iterdir(),*spaces.iterdir())}
        state=profile/'data'/'herdr-mod-kit'/'install.json'
        for label,archive in [('previous',args.previous),('current',args.current)]:
            with ZipFile(archive) as zipped:
                assert zipped.testzip() is None
                if sys.platform=='darwin':
                    # Preserve the decoder and launcher modes from the shipped archive.
                    subprocess.run(['/usr/bin/ditto','-x','-k',archive,root/label],check=True)
                else:
                    zipped.extractall(root/label)
        def run(label,action,*options):
            tool=root/label/'Herdr-Mod-Kit'/'kit.py'
            app=('--herdr-app',str(args.app.resolve())) if args.app else ()
            subprocess.run([sys.executable,'-B','-X','utf8',str(tool),action,
                            '--app-home',str(profile),*app,*options],check=True)
        selection=('--features',args.features) if args.features else ()
        run('previous','install','--usage-machine','previous-machine',*selection)
        old=json.loads(state.read_text(encoding='utf8'))
        if args.editor_files:
            fixture=Path(__file__).resolve().parents[1]/'personal-files'
            for folder in (profile/'mods').glob('herdr-kit-*'):
                for name in ('gpui-kit.d.ts','jsconfig.json'):
                    target=folder/name
                    if not target.exists():
                        shutil.copyfile(fixture/name,target)
                    originals[target]=target.read_bytes()
        installed=profile/'layouts'/'herdr-mod-kit.json'
        prior_layout=json.loads(installed.read_text(encoding='utf8'))
        if args.resized_layout:
            sidebar=next(node for node in nodes(prior_layout) if node.get('id')=='sidebar')
            sidebar['size']={'px':321}
            installed.write_text(json.dumps(prior_layout,indent=2)+'\n',encoding='utf8')
        prior_bytes=installed.read_bytes()
        if args.current_layout:
            shutil.copyfile(args.current_layout,layout)
            originals[layout]=layout.read_bytes()
        run('current','install')
        new=json.loads(state.read_text(encoding='utf8'))
        previous_package=root/'previous'/'Herdr-Mod-Kit'
        package=root/'current'/'Herdr-Mod-Kit'
        spaces_module=Path('mods/herdr-kit-spaces/main.js')
        spaces_refresh=(package/spaces_module).is_file() and not (previous_package/spaces_module).is_file()
        if args.same_version:
            assert old['version'] == new['version']
            changed=[]
            for module in (package/'mods').glob('*/*.js'):
                path=module.relative_to(package)
                if path.as_posix() not in new['files']:continue
                previous=previous_package/path
                if not previous.exists() or previous.read_bytes()!=module.read_bytes():
                    changed.append(path)
                    assert (profile/path).read_bytes()==module.read_bytes(), path
            installer_changed=(previous_package/'kit.py').read_bytes()!=(package/'kit.py').read_bytes()
            assert changed or installer_changed, 'Expected the same-version build to update a module or the installer'
        else:
            assert old['version'] != new['version']
        assert new['features']==old['features'] and new['usage_machine']=='previous-machine'
        assert (profile/'mods'/'herdr-kit-version'/'main.js').is_file()
        kit_layout=json.loads(installed.read_text(encoding='utf8'))
        if args.current_layout and not args.resized_layout:
            source_layout=json.loads(layout.read_text(encoding='utf-8-sig'))
            assert kit_layout.get('options')==source_layout.get('options')
            assert kit_layout.get('preview')==source_layout.get('preview')
        assert any(n.get('mod')=='herdr-kit-version' and n['props']['version']==new['version']
                   for n in nodes(kit_layout))
        if (package/'mods'/'herdr-kit-agents').is_dir():
            assert kit_layout['toast']=='herdr-kit-version'
            assert any(n.get('mod')=='herdr-kit-agents' for n in nodes(kit_layout))
            for name, files in {'herdr-kit-agents':('mod.json','main.js'),
                                'herdr-kit-version':('mod.json','main.js','toast.js','unread.js')}.items():
                for filename in files:
                    path=Path('mods')/name/filename
                    assert (profile/path).read_bytes()==(package/path).read_bytes()
            bell=Path('mods')/'herdr-kit-version'/'bell.svg'
            if (package/bell).is_file():
                assert (profile/bell).read_bytes()==(package/bell).read_bytes()
            for filename in ('document-annotations.js','document-play.js'):
                path=Path('mods')/'herdr-kit-pdf'/filename
                if 'pdf' in new['features']:
                    assert (profile/path).read_bytes()==(package/path).read_bytes()
                else:
                    assert not (profile/path).exists()
        backup=state.parent/'backups'/new['backup']
        assert (backup/'install.json').is_file()
        if spaces_refresh:
            space_block=next(node for node in nodes(kit_layout) if node.get('id')=='spaces')
            assert space_block['content']['mod']=='herdr-kit-spaces'
            new_store=profile/'data'/'herdr-kit-spaces'/'store.json'
            assert json.loads(new_store.read_text(encoding='utf8'))=={'machines.folded':folded}
            new_store.write_text(json.dumps({'machines.folded':'[]'}),encoding='utf8')
        if args.resized_layout:
            old_spaces=next(node for node in nodes(prior_layout) if node.get('id')=='spaces')
            old_spaces['content']['mod']='herdr-kit-spaces'
            migrate_usage=(old['version'] in ('1.9.4','1.9.5')
                           and new['version'] in ('1.9.6','1.9.7','1.9.8','1.9.9','2.0.0','2.0.1')
                           and 'usage' in new['features'])
            for node in nodes(prior_layout):
                if migrate_usage:
                    if node.get('id')=='herdr-kit-status' and node.get('size')=={'px':28}:
                        node['size']={'px':30}
                    if node.get('id')=='herdr-kit-usage':
                        if node.get('size')=={'px':600}:
                            node['size']={'weight':6}
                        if node.get('min')==590:node['min']=80
                if node.get('mod')=='herdr-kit-version' and node.get('props',{}).get('version')==old['version']:
                    node['props']['version']=new['version']
            assert kit_layout==prior_layout
            if installed.read_bytes()!=prior_bytes:
                assert (backup/'layouts'/'herdr-mod-kit.json').read_bytes()==prior_bytes
        run('current','install')
        run('current','diagnose')
        if spaces_refresh:
            assert json.loads(new_store.read_text(encoding='utf8'))=={'machines.folded':'[]'}
        if args.resized_layout:
            assert json.loads(installed.read_text(encoding='utf8'))==kit_layout
        for path,value in originals.items():
            assert path.read_bytes()==value, path.relative_to(profile)
        print(f"Verified {old['version']} -> {new['version']} -> reinstall ({','.join(new['features'])}); keys, settings, layouts, stock Agents, stock Spaces and usage sources preserved.")


if __name__=='__main__':
    main()
