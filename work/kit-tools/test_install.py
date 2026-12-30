import copy
import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

work = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(work / 'herdr-mod-kit'))
import kit


class HtmlPreviewInstallation(unittest.TestCase):
    def test_browser_helper_follows_document_viewer(self):
        self.assertIn('html_preview.py', kit.helper_files(('pdf',)))
        self.assertNotIn('html_preview.py', kit.helper_files(('transfer',)))


class KitLayout(unittest.TestCase):
    def test_sheet_layout_supports_all_feature_combinations(self):
        source=kit.read_json(Path(__file__).parent/'fixtures'/'sheet-main.json')
        original={node['id']:node for node in kit.nodes(source)}
        for count in range(len(kit.FEATURES)+1):
            for features in combinations(kit.FEATURES,count):
                with self.subTest(features=features):
                    layout=kit.make_layout(copy.deepcopy(source),features)
                    blocks={node['id']:node for node in kit.nodes(layout)}
                    self.assertEqual(len(blocks),sum(1 for _ in kit.nodes(layout)))
                    for key in ('options','preview'):
                        self.assertEqual(layout[key],source[key])
                    for key in ('sidebar-top','sidebar-footer','sheet-left-margin','sheet-right-margin'):
                        self.assertEqual(blocks[key],original[key])
                    self.assertEqual(blocks['sidebar']['size'],original['sidebar']['size'])
                    self.assertEqual(blocks['spaces']['content']['mod'],kit.SPACES_MOD if features else 'sheet-side')
                    self.assertEqual(blocks['agents']['content']['mod'],kit.AGENTS_MOD if features else 'sheet-side')
                    self.assertEqual(blocks['tabs']['content']['mod'],
                                     kit.TABS_MOD if {'pdf','tabs'}.intersection(features) else 'sheet-tabs')
                    self.assertEqual(blocks['main']['content']['pane']['header']['content']['mod'],
                                     kit.MODS['tabs'] if 'tabs' in features else 'sheet-pane')
                    if {'transfer','pdf'}.intersection(features):
                        self.assertEqual(blocks['files']['content']['mod'],kit.MODS['transfer'])
                        self.assertEqual(blocks['files']['content']['props'],
                                         {'bare':True,'transfer':'transfer' in features,'pdf':'pdf' in features})
                    else:
                        self.assertEqual(blocks['files'],original['files'])
                    self.assertEqual(kit.LINKS_MOD in layout.get('link_handlers',[]),'pdf' in features)
                    self.assertEqual(kit.MODS['usage'] in blocks,'usage' in features)
                    self.assertEqual(kit.VERSION_MOD in blocks,bool(features))
                    if features:
                        status=blocks['herdr-kit-status']
                        self.assertIs(status['children'][-1],blocks[kit.VERSION_MOD])
                        self.assertEqual(layout['toast'],kit.VERSION_MOD)
                        self.assertEqual(status['size'],blocks['sidebar-footer']['size'])
                        self.assertIs(blocks['work']['children'][-1],status)
                        self.assertNotIn('work-bottom',blocks)
                    else:
                        self.assertEqual(layout,source)

    def test_sheet_layout_uses_custom_footer_height_and_preserves_custom_bottom_row(self):
        source=kit.read_json(Path(__file__).parent/'fixtures'/'sheet-main.json')
        blocks={node['id']:node for node in kit.nodes(source)}
        blocks['sidebar-footer']['size']={'px':28}
        blocks['work-bottom']['size']={'px':12}
        layout=kit.make_layout(copy.deepcopy(source),('usage',))
        work=next(node for node in kit.nodes(layout) if node['id']=='work')
        spacer,status=work['children'][-2:]
        self.assertEqual(spacer,blocks['work-bottom'])
        self.assertEqual(status['size'],{'px':28})

    def test_sheet_layout_rejects_a_conflicting_status_identifier(self):
        source=kit.read_json(Path(__file__).parent/'fixtures'/'sheet-main.json')
        work=next(node for node in kit.nodes(source) if node['id']=='work')
        work['children'].append({'id':'herdr-kit-version','type':'block','content':{'mod':'files'}})
        with self.assertRaisesRegex(kit.KitError,'status_layout_conflict'):
            kit.make_layout(source,('usage',))

    def test_usage_upgrade_keeps_custom_dimensions(self):
        base=kit.read_json(Path(__file__).parent/'fixtures'/'main.json')
        layout=kit.make_layout(base,('usage',))
        sections={node['id']:node for node in kit.nodes(layout)}
        row,usage=sections['herdr-kit-status'],sections[kit.MODS['usage']]
        defaults=row['size'],usage['size'],usage['min']
        row['size'],usage['size'],usage['min']={'px':28},{'px':600},590
        self.assertTrue(kit.update_usage_dimensions(layout))
        self.assertEqual((row['size'],usage['size'],usage['min']),defaults)
        custom={'px':35},{'px':640},395
        row['size'],usage['size'],usage['min']=custom
        self.assertFalse(kit.update_usage_dimensions(layout))
        self.assertEqual((row['size'],usage['size'],usage['min']),custom)
        usage['max']=760
        usage['size'],usage['min']={'px':600},580
        kit.update_usage_dimensions(layout)
        self.assertEqual(usage['max'],760)
        self.assertEqual(usage['min'],580)

    def test_spaces_agents_and_notification_routes_are_selected_with_any_feature(self):
        for features in ((), *((feature,) for feature in kit.FEATURES)):
            with self.subTest(features=features):
                base = kit.read_json(Path(__file__).parent / 'fixtures' / 'main.json')
                base['toast'] = 'toast'
                layout = kit.make_layout(base, features)
                blocks = {node['id']:node for node in kit.nodes(layout)}
                self.assertEqual(blocks['agents']['content']['mod'], 'herdr-kit-agents' if features else 'agents')
                self.assertEqual(blocks['spaces']['content']['mod'], 'herdr-kit-spaces' if features else 'spaces')
                self.assertEqual(layout['toast'], 'herdr-kit-version' if features else 'toast')
                self.assertEqual('herdr-kit-agents' in kit.enabled_mods(features), bool(features))
                self.assertEqual('herdr-kit-spaces' in kit.enabled_mods(features), bool(features))
                if features:
                    self.assertGreaterEqual(blocks['herdr-kit-version']['size']['px'], 88)


class Reinstall(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.package = root / 'package'
        self.profile = root / 'profile'
        self.common = self.package / 'common'
        self.common.mkdir(parents=True)
        for name in ('kit_log.py', 'bridge.py','file_host.py', *kit.DOCUMENT_MODULES):
            (self.common / name).write_text(name)
        for name in kit.enabled_mods(('usage', 'transfer', 'tabs')):
            mod = self.package / 'mods' / name
            mod.mkdir(parents=True)
            (mod / 'main.js').write_text('old module')
            for item in kit.LAYOUT_MOD_FILES.get(name,()):
                if item!='main.js':(mod/item).write_text('fixture')
        (self.profile / 'layouts').mkdir(parents=True)
        shutil.copyfile(Path(__file__).parent / 'fixtures' / 'main.json', kit.system_layout(self.profile))
        known=[item.relative_to(self.package).as_posix() for item in self.package.rglob('*') if item.is_file()]
        self.stack.enter_context(patch.object(kit,'payload_records',side_effect=lambda:
            {key:kit.hash_file(self.package/key) for key in known}))
        self.stack.enter_context(patch.object(kit, 'ROOT', self.package))
        self.stack.enter_context(patch.object(kit, 'version', return_value='0.1.17'))
        self.stack.enter_context(patch.object(kit, 'native_check', return_value=(True, 'ok')))
        self.stack.enter_context(redirect_stdout(io.StringIO()))
        self.install()
        self.target = self.profile / kit.HELPERS / 'bridge.py'
        self.state_file = self.target.parent.parent / 'install.json'

    def install(self, features=('transfer',)):
        options = SimpleNamespace(features=features, usage_machine=None, activate=False)
        kit.install(options, self.profile, 'test-app', 'test-core')

    def test_identical_open_file_keeps_original_timestamp(self):
        os.utime(self.target, (1_600_000_000, 1_600_000_000))
        stamp = self.target.stat().st_mtime_ns
        with self.target.open('rb'):
            self.install()
        self.assertEqual(self.target.stat().st_mtime_ns, stamp)
        self.assertEqual(kit.read_json(self.state_file)['files'][self.target.relative_to(self.profile).as_posix()],
                         kit.hash_file(self.target))

    def test_upgrade_preserves_feature_selection_and_machine(self):
        state=kit.read_json(self.state_file)
        state.update(version='1.3.0',usage_machine='my-machine')
        kit.write_json(self.state_file,state)
        (self.common/'bridge.py').write_text('new helper')
        self.install(None)
        result=kit.read_json(self.state_file)
        self.assertEqual((result['features'],result['usage_machine']),(['transfer'],'my-machine'))
        self.assertEqual(result['version'],kit.VERSION)
        before=list((self.state_file.parent/'backups').iterdir())
        self.install(None)
        self.assertEqual(list((self.state_file.parent/'backups').iterdir()),before)

    def test_old_backups_are_pruned_and_the_current_one_kept(self):
        backups=self.state_file.parent/'backups'
        for round in range(8):
            (self.common/'bridge.py').write_text(f'helper {round}')
            self.install(None)
        kept=sorted(item.name for item in backups.iterdir())
        self.assertEqual(len(kept),5)
        self.assertIn(kit.read_json(self.state_file)['backup'],kept)
        self.assertEqual((backups/kept[-1]/kit.HELPERS/'bridge.py').read_text(),'helper 6')
        note=backups/'my-notes';note.mkdir()
        (self.common/'bridge.py').write_text('helper 9')
        self.install(None)
        self.assertTrue(note.is_dir(),'Only the installer\'s own dated folders are removed')
        self.assertEqual(len(list(backups.iterdir())),6)

    def test_owned_modification_is_preserved(self):
        before=self.state_file.read_bytes()
        self.target.write_text('local edit')
        with self.assertRaisesRegex(kit.KitError,'local_file_conflict'):
            self.install(None)
        self.assertEqual(self.target.read_text(),'local edit')
        self.assertEqual(self.state_file.read_bytes(),before)

    def test_same_version_upgrade_preserves_resized_layout_and_stock_spaces(self):
        layout_path = self.profile/'layouts/herdr-mod-kit.json'
        layout = kit.read_json(layout_path)
        spaces = next(node for node in kit.nodes(layout) if node['id']=='spaces')
        spaces['content']['mod'] = 'spaces'
        kit.write_json(layout_path, layout)
        state = kit.read_json(self.state_file)
        state['files']['layouts/herdr-mod-kit.json'] = kit.hash_file(layout_path)
        kit.write_json(self.state_file, state)

        stock = self.profile/'mods/spaces/main.js'
        stock.parent.mkdir(parents=True)
        stock.write_bytes(b'local Spaces code')
        sidebar = next(node for node in kit.nodes(layout) if node['id']=='sidebar')
        sidebar['size'] = {'px': 321}
        kit.write_json(layout_path, layout)
        resized = layout_path.read_bytes()
        self.install(None)
        spaces['content']['mod'] = 'herdr-kit-spaces'
        self.assertEqual(kit.read_json(layout_path), layout)
        backup = kit.read_json(self.state_file)['backup']
        self.assertEqual((self.state_file.parent/'backups'/backup/'layouts/herdr-mod-kit.json').read_bytes(), resized)
        self.assertEqual(stock.read_bytes(), b'local Spaces code')
        self.install(None)
        self.assertEqual(kit.read_json(layout_path), layout)

        with self.assertRaisesRegex(kit.KitError,'local_file_conflict'):
            self.install(('transfer','tabs'))
        self.assertEqual(kit.read_json(layout_path), layout)

    def test_upgrade_does_not_replace_custom_spaces_route(self):
        layout_path = self.profile/'layouts/herdr-mod-kit.json'
        layout = kit.read_json(layout_path)
        spaces = next(node for node in kit.nodes(layout) if node['id']=='spaces')
        spaces['content']['mod'] = 'my-spaces'
        kit.write_json(layout_path, layout)
        before = layout_path.read_bytes()
        self.install(None)
        self.assertEqual(layout_path.read_bytes(), before)
        self.install(None)
        self.assertEqual(layout_path.read_bytes(), before)

    def test_same_version_upgrade_aligns_legacy_sheet_status(self):
        main=kit.system_layout(self.profile)
        source=(Path(__file__).parent/'fixtures'/'sheet-main.json').read_bytes()
        main.write_bytes(source)
        self.install(('usage','transfer'))
        layout_path=self.profile/'layouts/herdr-mod-kit.json'
        fixed=kit.read_json(layout_path)
        old_spacer=next(node for node in kit.nodes(kit.read_json(main)) if node['id']=='work-bottom')
        for edited_height,spacer_height,expected_height in ((30,8,32),(40,12,40)):
            with self.subTest(status=edited_height,spacer=spacer_height):
                legacy=copy.deepcopy(fixed)
                blocks={node['id']:node for node in kit.nodes(legacy)}
                sidebar, work, status=(blocks[key] for key in ('sidebar','work','herdr-kit-status'))
                work['children']=[child for child in work['children'] if child['id']!='work-bottom']
                sidebar['size']={'px':321}
                status['size']={'px':edited_height}
                spacer={**old_spacer,'size':{'px':spacer_height}}
                work['children'].append(spacer)
                kit.write_json(layout_path,legacy)
                before=layout_path.read_bytes()

                self.install(None)
                work['children'].remove(spacer)
                if spacer_height!=8:
                    work['children'].insert(-1,spacer)
                status['size']={'px':expected_height}
                self.assertEqual(kit.read_json(layout_path),legacy)
                self.assertEqual(main.read_bytes(),source)
                state=kit.read_json(self.state_file)
                self.assertTrue(state['layout_customized'])
                backup=self.state_file.parent/'backups'/state['backup']/'layouts'/layout_path.name
                self.assertEqual(backup.read_bytes(),before)
                self.install(None)
                self.assertEqual(kit.read_json(layout_path),legacy)

    def test_195_upgrade_preserves_customized_194_layout_and_updates_version_label(self):
        layout_path = self.profile/'layouts/herdr-mod-kit.json'
        with patch.object(kit, 'VERSION', '1.9.4'):
            self.install(None)
            layout = kit.read_json(layout_path)
            sidebar = next(node for node in kit.nodes(layout) if node.get('id')=='sidebar')
            sidebar['size'] = {'px': 321}
            spaces = next(node for node in kit.nodes(layout) if node.get('id')=='spaces')
            spaces['content']['mod'] = 'my-spaces'
            kit.write_json(layout_path, layout)
            self.install(None)
            self.assertTrue(kit.read_json(self.state_file)['layout_customized'])
        previous = layout_path.read_bytes()
        label = next(node for node in kit.nodes(layout) if node.get('id')==kit.VERSION_MOD)
        label['content']['props']['version'] = '1.9.5'

        with patch.object(kit, 'VERSION', '1.9.5'):
            self.install(None)
            self.assertEqual(kit.read_json(layout_path), layout)
            state = kit.read_json(self.state_file)
            self.assertTrue(state['layout_customized'])
            backup = self.state_file.parent/'backups'/state['backup']/'layouts'/layout_path.name
            self.assertEqual(backup.read_bytes(), previous)
            self.install(None)
            self.assertEqual(kit.read_json(layout_path), layout)

    def test_199_upgrade_preserves_user_layout_and_only_migrates_old_usage_defaults(self):
        with patch.object(kit, 'VERSION', '1.9.9'):
            self.check_layout_upgrade(('1.9.4', '1.9.5', '1.9.6', '1.9.7', '1.9.8'))

    def test_201_upgrade_preserves_user_layout_settings_and_updates_version_label(self):
        self.assertEqual(kit.VERSION, '2.0.1')
        self.check_layout_upgrade(('1.9.4', '1.9.5', '1.9.6', '1.9.7', '1.9.8', '1.9.9', '2.0.0'))

    def check_layout_upgrade(self, previous_versions):
        self.install(('usage', 'transfer'))
        path = self.profile/'layouts/herdr-mod-kit.json'
        original = kit.read_json(path)
        state = kit.read_json(self.state_file)
        state['usage_machine'] = 'my-machine'
        user_files = {
            self.profile/'keys.json': b'{"global":{"ctrl-w":"user.binding"}}',
            self.profile/'settings.json': b'{"fixture":"user settings"}',
            self.profile/'shared.json': b'{"herdr-kit-usage.source.claude":{"host":"lab"}}',
        }
        for file, data in user_files.items():
            file.write_bytes(data)
        user_files[kit.system_layout(self.profile)] = kit.system_layout(self.profile).read_bytes()
        for previous in previous_versions:
            with self.subTest(previous=previous):
                layout = copy.deepcopy(original)
                blocks = {node['id']: node for node in kit.nodes(layout)}
                blocks['sidebar']['size'] = {'px': 321}
                blocks['spaces']['content']['mod'] = 'my-spaces'
                label = blocks[kit.VERSION_MOD]['content']['props']
                label['version'] = previous
                status = blocks['herdr-kit-status']
                usage = blocks[kit.MODS['usage']]
                status['size'], usage['size'], usage['min'] = {'px': 28}, {'px': 600}, 590
                kit.write_json(path, layout)
                before = path.read_bytes()
                kit.write_json(self.state_file, {**state, 'version': previous})

                with self.subTest(target=kit.VERSION):
                    self.install(None)
                    label['version'] = kit.VERSION
                    if previous in ('1.9.4', '1.9.5'):
                        status['size'], usage['size'], usage['min'] = {'px': 30}, {'weight': 6}, 80
                    self.assertEqual(kit.read_json(path), layout)
                    result = kit.read_json(self.state_file)
                    self.assertEqual(result['version'], kit.VERSION)
                    self.assertEqual(result['features'], state['features'])
                    self.assertEqual(result['usage_machine'], 'my-machine')
                    self.assertTrue(result['layout_customized'])
                    backup = self.state_file.parent/'backups'/result['backup']/'layouts'/path.name
                    self.assertEqual(backup.read_bytes(), before)
                    upgraded = path.read_bytes()
                    self.install(None)
                    self.assertEqual(path.read_bytes(), upgraded)
                    for file, data in user_files.items():
                        self.assertEqual(file.read_bytes(), data)

    def test_copy_stock_machine_folding_only_to_new_spaces_stores(self):
        stock = self.profile/'data/spaces'
        usual = stock/'store.json'
        with_props = stock/'store-0123456789abcdef.json'
        kit.write_json(usual, {'machines.folded':'[null,"lab"]','machines.reconnecting':'{}'})
        kit.write_json(with_props, {'machines.folded':'["lab"]'})
        before = {item:item.read_bytes() for item in (usual,with_props)}
        self.install(None)
        clone = self.profile/'data/herdr-kit-spaces'
        self.assertEqual(kit.read_json(clone/usual.name), {'machines.folded':'[null,"lab"]'})
        self.assertEqual(kit.read_json(clone/with_props.name), {'machines.folded':'["lab"]'})
        kit.write_json(clone/usual.name, {'machines.folded':'[]'})
        self.install(None)
        self.assertEqual(kit.read_json(clone/usual.name), {'machines.folded':'[]'})
        for item,value in before.items():
            self.assertEqual(item.read_bytes(),value)

    def test_extra_package_file_is_refused_before_native_execution(self):
        for name in ('unlisted.js', 'gpui-kit.d.ts', 'jsconfig.json', 'tsconfig.json'):
            with self.subTest(name=name):
                rogue=self.package/'mods'/kit.MODS['transfer']/name
                rogue.write_text('test sentinel')
                try:
                    with patch.object(kit,'PAYLOAD_SHA256','package pin'), patch.object(kit,'native_check') as check:
                        with self.assertRaisesRegex(kit.KitError,'unexpected_file'):
                            self.install()
                        check.assert_not_called()
                finally:
                    rogue.unlink()

    def test_reinstall_preserves_unmanaged_editor_metadata(self):
        folders=(self.profile/'mods'/'herdr-kit-version', self.profile/'mods'/'herdr-kit-files')
        metadata={folder/name:contents for folder in folders for name,contents in (
            ('gpui-kit.d.ts', b'declare const gpui: unknown;\n'),
            ('jsconfig.json', b'{"compilerOptions":{"checkJs":true}}\n'),
            ('tsconfig.json', b'{"compilerOptions":{"noEmit":true}}\n'),
        )}
        for path,contents in metadata.items():
            path.write_bytes(contents)
        stamps={path:path.stat().st_mtime_ns for path in metadata}
        (self.package/'mods'/'herdr-kit-version'/'main.js').write_text('upgraded module')

        self.install()

        self.assertEqual((folders[0]/'main.js').read_text(), 'upgraded module')
        owned=kit.read_json(self.state_file)['files']
        for path,contents in metadata.items():
            self.assertEqual(path.read_bytes(), contents)
            self.assertEqual(path.stat().st_mtime_ns, stamps[path])
            self.assertNotIn(path.relative_to(self.profile).as_posix(), owned)

    def test_diagnose_executes_verified_mods_without_profile_editor_metadata(self):
        mod=self.profile/'mods'/'herdr-kit-version'
        names=('gpui-kit.d.ts', 'jsconfig.json', 'tsconfig.json')
        for name in names:
            (mod/name).write_text('profile-only editor metadata')
        core=self.profile/'test-core.exe'
        core.touch()
        runtime=self.profile/kit.HELPERS/'runtime.json'
        config=kit.read_json(runtime)
        config['hc']=str(core)
        kit.write_json(runtime,config)

        def check_scratch(exe, home, path, verbose=False):
            self.assertNotEqual(home,self.profile)
            self.assertTrue((path/'main.js').is_file())
            for name in names:
                self.assertFalse((path/name).exists())
            return True,'ok'

        options=SimpleNamespace(features=None,verbose=False,hc=str(core))
        with patch.object(kit,'native_check',side_effect=check_scratch) as check:
            self.assertEqual(kit.diagnose(options,self.profile,'test-app'),0)
            self.assertIn('herdr-kit-version',{call.args[2].name for call in check.call_args_list})

    def test_editor_metadata_must_be_a_regular_file_in_installed_mod_root(self):
        metadata=self.profile/'mods'/'herdr-kit-version'/'jsconfig.json'
        metadata.mkdir()
        with self.assertRaisesRegex(kit.KitError,'unexpected_file'):
            self.install()
        metadata.rmdir()
        outside=self.profile/'editor.json'
        outside.touch()
        os.link(outside,metadata)
        with self.assertRaisesRegex(kit.KitError,'linked_install_path'):
            self.install()

    def test_editor_metadata_in_helper_directory_is_refused(self):
        (self.target.parent/'jsconfig.json').touch()
        with self.assertRaisesRegex(kit.KitError,'unexpected_file'):
            self.install()

    def test_diagnose_checks_release_before_running_changed_installed_files(self):
        mod=self.profile/'mods'/kit.MODS['transfer']/'main.js'
        mod.write_text('changed module')
        state=kit.read_json(self.state_file)
        state['files'][mod.relative_to(self.profile).as_posix()]=kit.hash_file(mod)
        kit.write_json(self.state_file,state)
        with patch.object(kit,'native_check') as check:
            self.assertEqual(kit.diagnose(SimpleNamespace(features=None,verbose=False),self.profile,'test-app'),1)
        check.assert_not_called()

    def test_extra_installed_file_blocks_diagnosis(self):
        rogue=self.target.parent/'os.py'
        rogue.write_text('test sentinel')
        with patch.object(kit,'native_check') as check:
            self.assertEqual(kit.diagnose(SimpleNamespace(features=None,verbose=False),self.profile,'test-app'),1)
        check.assert_not_called()

    def test_edit_before_replace_aborts_and_rollback_keeps_later_edit(self):
        (self.common/'kit_log.py').write_text('upgrade first')
        (self.common/'bridge.py').write_text('upgrade second')
        logger=self.target.parent/'kit_log.py'
        prior_state=self.state_file.read_bytes()
        original=kit.copy_atomic
        def concurrent_edit(src,dst,*args,**kwargs):
            if dst==self.target:
                self.target.write_text('concurrent target edit')
                logger.write_text('concurrent edit after install')
            return original(src,dst,*args,**kwargs)
        with patch.object(kit,'copy_atomic',side_effect=concurrent_edit), self.assertRaisesRegex(kit.KitError,'conflict'):
            self.install()
        self.assertEqual(self.target.read_text(),'concurrent target edit')
        self.assertEqual(logger.read_text(),'concurrent edit after install')
        self.assertEqual(self.state_file.read_bytes(),prior_state)

    def test_legacy_python_cache_is_backed_up(self):
        old=self.target.parent/'__pycache__'/'bridge.cpython-312.pyc'
        old.parent.mkdir()
        old.write_bytes(b'prior generated cache')
        self.install()
        backup=self.state_file.parent/'backups'/kit.read_json(self.state_file)['backup']
        self.assertFalse(old.exists())
        self.assertEqual((backup/old.relative_to(self.profile)).read_bytes(),b'prior generated cache')

    def test_extra_helper_remains_untouched_on_install(self):
        extra=self.target.parent/'local.py'
        extra.write_text('local')
        with self.assertRaisesRegex(kit.KitError,'unexpected_file'):
            self.install()
        self.assertEqual(extra.read_text(),'local')

    def test_linked_managed_file_is_refused_before_diagnosis(self):
        # A hard link has the expected content hash but aliases an unrelated object.
        link=self.profile/'outside.py'
        os.link(self.target,link)
        with patch.object(kit,'native_check') as check:
            self.assertEqual(kit.diagnose(SimpleNamespace(features=None,verbose=False),self.profile,'test-app'),1)
        check.assert_not_called()

    def test_runtime_custom_core_requires_the_same_independent_selection(self):
        trusted=self.profile/'custom-core.exe'
        trusted.write_bytes(b'test only')
        runtime=self.target.parent/'runtime.json'
        config=kit.read_json(runtime)
        config['hc']=str(trusted)
        kit.write_json(runtime,config)
        other=self.profile/'different.exe'
        other.write_bytes(b'test only')
        options=SimpleNamespace(features=('transfer',),verbose=False,hc=str(other))
        with patch.object(kit,'native_check') as check:
            self.assertEqual(kit.diagnose(options,self.profile,'test-app'),1)
        check.assert_not_called()
        options.hc=str(trusted)
        with patch.object(kit,'native_check',return_value=(True,'ok')) as check:
            self.assertEqual(kit.diagnose(options,self.profile,'test-app'),0)
            self.assertTrue(check.called)
            self.assertTrue(all(self.profile not in Path(call.args[2]).parents for call in check.call_args_list))

    def test_install_lock_blocks_second_installer_and_releases(self):
        with kit.install_lock(self.profile):
            with self.assertRaisesRegex(kit.KitError,'install_busy'):
                self.install(None)
        self.install(None)

    def when_windows_denies_replace(self, target, on_denial):
        actual = os.replace
        def replace(source, destination):
            try:
                return actual(source, destination)
            except PermissionError:
                if Path(destination) == target:
                    on_denial()
                raise
        return patch.object(kit.os, 'replace', replace)

    @unittest.skipUnless(os.name == 'nt', 'Windows file sharing')
    def test_changed_file_updates_after_reader_releases(self):
        (self.common / 'bridge.py').write_bytes(b'updated helper')
        with self.target.open('rb') as reader, self.when_windows_denies_replace(self.target, reader.close):
            self.install()
        self.assertEqual(self.target.read_bytes(), b'updated helper')
        backup = self.state_file.parent / 'backups' / kit.read_json(self.state_file)['backup']
        self.assertEqual((backup / kit.HELPERS / 'bridge.py').read_bytes(), b'bridge.py')

    @unittest.skipUnless(os.name == 'nt', 'Windows file sharing')
    def test_permanent_lock_rolls_back_prior_change(self):
        (self.common / 'kit_log.py').write_bytes(b'changed before failure')
        (self.common / 'bridge.py').write_bytes(b'locked update')
        previous_state = self.state_file.read_bytes()
        with self.target.open('rb'), self.assertRaises(PermissionError):
            self.install()
        self.assertEqual(self.state_file.read_bytes(), previous_state)
        self.assertEqual((self.target.parent / 'kit_log.py').read_bytes(), b'kit_log.py')
        self.assertEqual(self.target.read_bytes(), b'bridge.py')
        self.assertEqual(list(self.target.parent.glob('*.tmp')), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows file sharing')
    def test_key_edit_during_retry_is_preserved(self):
        keys = self.profile / 'keys.json'
        keys.write_bytes(b'{}')
        previous_state = self.state_file.read_bytes()
        with keys.open('r+b') as editor:
            def save_edit():
                editor.write(b'{"global":{"ctrl-w":"other"}}')
                editor.close()
            with self.when_windows_denies_replace(keys, save_edit):
                with self.assertRaisesRegex(kit.KitError, 'tabs_keys_changed'):
                    self.install(('transfer', 'tabs'))
        self.assertEqual(kit.read_json(keys), {'global': {'ctrl-w': 'other'}})
        self.assertEqual(self.state_file.read_bytes(), previous_state)
        self.assertFalse((self.profile / 'mods' / kit.MODS['tabs'] / 'main.js').exists())
        self.install(('transfer', 'tabs'))
        self.assertEqual(kit.read_json(self.state_file)['features'], ['transfer', 'tabs'])
        self.assertEqual(kit.read_json(keys), {'global': {'ctrl-w': 'other'}})


if __name__ == '__main__':
    unittest.main()
