"""Run the same platform checks from an isolated checkout and a fresh RUNNER_TEMP."""
import argparse
import os
from pathlib import Path
import platform
import subprocess
import sys
import unittest
from zipfile import ZipFile

TOOLS = Path(__file__).resolve().parent
WORK = TOOLS.parent
ROOT = WORK.parent
TEMP = Path(os.environ['RUNNER_TEMP']).resolve() / 'herdr-checks'
KIT = TEMP / 'Herdr-Mod-Kit'
WINDOWS = sys.platform == 'win32'


def run(*args):
    print('+', *args, flush=True)
    subprocess.run(args, cwd=ROOT, check=True)


def python(script, *args):
    run(sys.executable, '-B', '-X', 'utf8', TOOLS / script, *args)


def build():
    expected = 'amd64' if WINDOWS else 'arm64'
    print(platform.platform(), platform.machine(), sys.version, flush=True)
    if sys.platform not in ('win32', 'darwin') or platform.machine().lower() != expected:
        raise RuntimeError('Use a Windows x64 or macOS arm64 host')
    TEMP.mkdir()
    # Installer tests and the layout checks also consume the Windows template on Mac.
    python('stage.py')
    python('check-layout.py')
    if WINDOWS:
        python('release.py', '--out-dir', TEMP)
        archive, = TEMP.glob('*.zip')
        with ZipFile(archive) as package:
            package.extractall(TEMP)
    else:
        stage = TEMP / 'build' / KIT.name
        python('stage.py', '--macos-dir', stage)
        archive = TEMP / 'Herdr-Mod-Kit-macOS.zip'
        run('/usr/bin/ditto', '-c', '-k', '--keepParent', '--norsrc', stage, archive)
        run('/usr/bin/ditto', '-x', '-k', archive, TEMP)
        for name in ('Install-macOS.command', 'Diagnose-macOS.command', 'common/macos_decoder'):
            if not os.access(KIT / name, os.X_OK):
                raise RuntimeError(f'Archive did not preserve executable bit on {name}')
    sys.path.insert(0, str(KIT))
    import kit
    if not kit.PAYLOAD_SHA256 or kit.PACKAGE_TARGET != ('windows-x64' if WINDOWS else 'macos-arm64'):
        raise RuntimeError('Unexpected installer identity')
    manifest = kit.payload_records()
    kit.check_package(manifest)
    print(f'{kit.PACKAGE_TARGET}: {len(manifest)} verified files')


class Verified(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = set()

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.add(test.id())


def host():
    # Test host-side behavior with synthetic files, without a configured SSH account.
    os.environ['XDG_STATE_HOME'] = str(TEMP / 'host-state')
    sys.path.insert(0, str(WORK / 'personal-files'))
    required = {
        'test_archive.FolderDownload.test_case_colliding_siblings_return_an_error_before_publication',
        'test_bridge.Transfers.test_overwrite_preserves_owner_and_named_access_acl',
        'test_bridge.Transfers.test_remote_upload_verifies_and_publishes_across_hosts',
        'test_bridge.Transfers.test_remote_source_mutation_does_not_publish',
        'test_edit_text.TextEdits.test_embedded_host_accepts_multiline_edits_via_stdin',
        'test_edit_text.TextEdits.test_external_write_during_staging_is_not_published',
    }
    suite = unittest.TestLoader().loadTestsFromNames(sorted(required))
    result = unittest.TextTestRunner(verbosity=2, resultclass=Verified).run(suite)
    if not result.wasSuccessful() or required != result.passed:
        raise RuntimeError(f'File host checks not passed: {sorted(required - result.passed)}')


def tests():
    # A platform-specific check silently skipped on its intended host must fail CI.
    required = {
        'test_edit_text.TextEdits.test_embedded_host_accepts_multiline_edits_via_stdin',
        'test_pdf.Pdf.test_two_page_render_and_zoom',
        'test_install.Reinstall.test_install_lock_blocks_second_installer_and_releases',
    }
    if WINDOWS:
        required.update({
            'test_edit_text.TextEdits.test_save_retains_windows_acl',
            'test_edit_text.TextEdits.test_windows_default_owner_policy',
            'test_edit_text.TextEdits.test_save_retains_windows_alternate_data_streams',
            'test_folder_edits.FolderEdits.test_delete_removes_junction_without_visiting_its_target',
            'test_bridge.Transfers.test_zone_preserved_on_local_download_and_files_copy',
            'test_pdf.Pdf.test_pdfium_never_loads_in_the_bridge',
            'test_install.Reinstall.test_permanent_lock_rolls_back_prior_change',
            'test_collect.Limits.test_windows_uses_local_app_data_agy',
        })
    else:
        required.update({
            'test_edit_text.TextEdits.test_save_retains_macos_quarantine_and_acl',
            'test_macos_install.MacStagedKit.test_install_reinstall_and_diagnose_in_isolated_profile',
            'test_macos_decoder.AppleDecoder.test_image_alpha_orientation_and_clip_pixels',
            'test_qa_launcher.QALauncher.test_fresh_isolated_profiles_and_failed_install',
        })
    failed = []
    for folder in ('personal-files', 'kit-tools', 'lab-usage'):
        suite = unittest.TestLoader().discover(str(WORK / folder), pattern='test_*.py')
        result = unittest.TextTestRunner(verbosity=2, resultclass=Verified).run(suite)
        required.difference_update(result.passed)
        if not result.wasSuccessful() or not result.testsRun:
            failed.append(folder)
    if required or failed:
        raise RuntimeError(f'Failed suites: {failed}. Required checks not passed: {sorted(required)}')


def ui():
    run('node', '--version')
    for script in sorted(WORK.glob('*/test*.mjs')):
        run('node', script)
    mods = KIT / 'mods'
    pdf = mods / 'herdr-kit-pdf'
    common = KIT / 'common'
    for source, args in [
        ('personal-tabs/test_layout.mjs', [mods / 'herdr-kit-tabs/main.js']),
        ('kit-tools/test-sheet-options.mjs', ['--staged', KIT]),
        ('personal-files/test_ui.mjs', [mods / 'herdr-kit-files/main.js']),
        ('personal-files/test_annotations.mjs', [pdf]),
        ('personal-files/test_pdf_ui.mjs', [pdf / 'main.js']),
        ('personal-files/test_groups.mjs', [common / 'document-drag.js', pdf / 'main.js']),
        ('personal-files/test_edit_actions.mjs', [common / 'actions.js']),
        ('lab-usage/test_sources.mjs', [mods / 'herdr-kit-usage/main.js']),
    ]:
        run('node', WORK / source, *args)
    for name in ('main.js', 'unread.js', 'toast.js'):
        if (WORK / 'kit-version' / name).read_bytes() != (mods / 'herdr-kit-version' / name).read_bytes():
            raise RuntimeError('The packaged notification module differs from the tested source')
    sys.path.insert(0, str(KIT))
    import kit
    profile = TEMP / 'link-profile'
    for mod in (kit.MODS['transfer'], kit.LINKS_MOD):
        kit.stage_mod(kit.payload_records(), mod, profile / 'mods' / mod)
    run('node', TOOLS / 'check-tabs-and-links.cjs', profile)


def smoke():
    python('check-file-actions.py', KIT / 'common/bridge.py')
    sys.path.insert(0, str(KIT))
    import kit
    kit.check_package(kit.payload_records())
    if not kit.renderer_check(KIT / 'mods/herdr-kit-pdf', KIT / 'common'):
        raise RuntimeError('Native renderer did not produce expected pixels and selectable text')
    print('Native renderer passed the packaged PDF probe')
    python('check-editor.py', KIT)


if __name__ == '__main__':
    commands = {'build': build, 'tests': tests, 'ui': ui, 'smoke': smoke, 'host': host}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=commands)
    options = parser.parse_args()
    commands[options.step]()
