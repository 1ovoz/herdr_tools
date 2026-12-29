"""Bundle the editable sources and matching installers, including macOS when built."""
from pathlib import Path, PurePosixPath
import argparse
from hashlib import sha256
import shutil
import sys
from zipfile import ZIP_DEFLATED, ZipFile


root = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/'work'/'herdr-mod-kit'))
from kit import VERSION
source_files = {
    '.github/workflows': ['herdr-checks.yml'],
    '': ['HANDOFF.md', 'README.md', '.gitignore', '.gitattributes'],
    'docs': ['remote-work.md', 'changes-v1.7.0.md'],
    'docs/screenshots': ['files-menu.png', 'files-drag.png', 'pdf-split.png', 'local-usage.png', 'antigravity-usage.png', 'antigravity-status-bar.png',
                         'usage-sources.png', 'usage-compact.png', 'usage-visibility.png',
                         'markdown-preview.png', 'image-preview.png', 'html-preview.png',
                         'folder-menu.png', 'file-groups.png', 'layout-menu.png', 'delete-confirmation.png',
                         'download-conflict.png', 'html-browser-preview.png', 'transfer-progress.png',
                         'document-annotations.png', 'annotation-reopened.png', 'html-play.png', 'spaces-title-width.png', 'sheet-layout.png'],
    'work': ['package-publish-notes.md'],
    'work/kit-tools': ['stage.py', 'release.py', 'handoff.py', 'verify.py', 'vendor-lock.json',
                       'check-layout.py', 'check-tabs-and-links.cjs', 'check-file-actions.py', 'check-editor.py', 'ci.py', 'test_install.py', 'windows-kit.sh',
                       'check-macos.py', 'herdr-qa', 'test_macos_install.py', 'test_qa_launcher.py',
                       'check-upgrade.py','check-resources.py','check-speed.py','test-sheet-options.mjs',
                       'fixtures/main.json', 'fixtures/sheet-main.json', 'fixtures/updated.pdf','fixtures/preview.md', 'fixtures/preview.html', 'fixtures/field-notes.css', 'fixtures/bee-visits.png'],
    'work/herdr-mod-kit': ['kit.py', 'README.md', 'AGENT_INSTALL.md', 'Install-Windows.cmd',
                           'Diagnose-Windows.cmd', 'Install-macOS.command', 'Diagnose-macOS.command', 'README-macOS.md',
                           'common/kit_log.py',
                           'common/default-windows-keys.json', 'licenses/Herdr-Apache-2.0.txt', 'licenses/LobeHub-MIT.txt'],
    'work/kit-version': ['mod.json','main.js','toast.js','unread.js','bell.svg','test_unread.mjs'],
    'work/kit-agents': ['mod.json','main.js'],
    'work/kit-spaces': ['mod.json','main.js'],
    'work/lab-usage': ['mod.json', 'main.js', 'collect.py', 'codex.svg', 'gemini.svg', 'gemini-claude.svg', 'test_collect.py','test_sources.mjs'],
    'work/personal-files': ['mod.json', 'main.js', 'file-plus.svg', 'folder-plus.svg', 'refresh.svg', 'actions.js', 'git-program.js', 'bridge.py','file_host.py', 'html_preview.py', 'pdf_sandbox.py', 'pdf_worker.cs', 'document-drag.js',
                            'document-flow.js', 'document-view.js', 'document-annotations.js', 'document-play.js', 'pdf-geometry.js', 'fixture.pdf',
                            'macos_decoder.m', 'macos_decoder.py', 'test_macos_decoder.py', 'test_macos_publish.py', 'test_mac_host_changes.py',
                            'test_bridge.py', 'test_edit_bridge.py', 'test_edit_text.py', 'test_edit_actions.mjs', 'edit_fixture.py',
                            'test_folder_edits.py', 'test_archive.py', 'test_html_preview.py', 'test_pdf.py', 'test_ui.mjs', 'test_flow.mjs', 'test_pdf_ui.mjs', 'test_groups.mjs', 'test_annotations.mjs'],
    'work/personal-tabs': ['mod.json', 'main.js', 'test_layout.mjs'],
    'work/personal-pane': ['mod.json', 'main.js'],
    'work/personal-terminal-links': ['mod.json', 'link.js'],
}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out-dir',type=Path,default=root/'outputs')
    out=parser.parse_args().out_dir.resolve()
    installer=out/f'Herdr-Mod-Kit-Windows-x64-v{VERSION}.zip'
    archive=out/f'Herdr-Mod-Kit-Dev-v{VERSION}.zip'
    sources = [root / directory / name for directory, names in source_files.items() for name in names]
    for directory in ('lab-usage', 'personal-files', 'personal-tabs', 'personal-pane'):
        sources.extend(root / 'work' / directory / name for name in ('jsconfig.json', 'gpui-kit.d.ts'))
    # Use the exact runtime and licenses selected for this installer as the build inputs.
    prefix = 'Herdr-Mod-Kit/mods/herdr-kit-pdf/vendor/'
    with ZipFile(installer) as installed:
        for entry in installed.namelist():
            if entry.startswith(prefix):
                name = PurePosixPath(entry.removeprefix(prefix))
                vendor_file = root / 'work' / 'personal-files' / 'vendor' / name
                if vendor_file.read_bytes() != installed.read(entry):
                    raise ValueError(f'Rebuild the installer after changing {name}')
                sources.append(vendor_file)
    mac=out/f'Herdr-Mod-Kit-macOS-arm64-v{VERSION}.zip'
    installers=[installer,mac] if mac.is_file() else [installer]
    sources.extend(installers)
    installer_sum = ''.join(f'{sha256(p.read_bytes()).hexdigest()}  {p.name}\n' for p in installers)
    with ZipFile(archive, 'w', compression=ZIP_DEFLATED, compresslevel=8) as bundle:
        for path in sorted(sources):
            relative='outputs/'+path.name if path in installers else path.relative_to(root).as_posix()
            bundle.write(path, 'Herdr-Mod-Kit-Dev/' + relative)
        bundle.writestr('Herdr-Mod-Kit-Dev/outputs/SHA256SUMS', installer_sum)
    with ZipFile(archive) as bundle:
        if bundle.testzip() is not None:
            raise ValueError('Handoff ZIP integrity check failed')
        print(f'{archive.name}: {len(bundle.namelist())} entries')
    shutil.copyfile(root / 'HANDOFF.md', out / f'Herdr-개발-인계-v{VERSION}.md')
    with (out/'SHA256SUMS').open('w',encoding='ascii',newline='\n') as sums:
        sums.write(installer_sum)
        sums.write(f'{sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n')


if __name__ == '__main__':
    main()
