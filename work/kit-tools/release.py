from pathlib import Path
import argparse
import re
import shutil
import sys
from zipfile import ZIP_DEFLATED, ZipFile

workspace=Path(__file__).resolve().parents[2]
kit=workspace/'work'/'herdr-mod-kit'
sys.path.insert(0,str(kit))
from kit import VERSION, check_package, hash_file, payload_records
parser=argparse.ArgumentParser()
parser.add_argument('--out-dir',type=Path,default=workspace/'outputs')
outputs=parser.parse_args().out_dir
outputs.mkdir(parents=True,exist_ok=True)
root_files=['kit.py','payload.json','Install-Windows.cmd','Diagnose-Windows.cmd','README.md','AGENT_INSTALL.md',
            'licenses/Herdr-Apache-2.0.txt','licenses/LobeHub-MIT.txt']
records=payload_records()
check_package(records)
selected=[kit/name for name in (*root_files,*records)]
blocked=re.compile(rb'(?:[A-Z]:[\\/]+Users[\\/]+|/home/)[\w.-]+[\\/]|sk-[A-Za-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----', re.IGNORECASE)
for p in selected:
    if p.suffix.lower() in {'.js','.py','.cmd','.md','.json','.txt','.svg'}:
        assert not blocked.search(p.read_bytes()),p
    assert p.name not in {'runtime.json','auth.json','.credentials.json','shared.json','settings.json'},p
assert any(p.name=='pdfium.dll' for p in selected)
assert any('licenses' in p.parts and '.dist-info' in str(p) for p in selected)
archive=outputs/f'Herdr-Mod-Kit-Windows-x64-v{VERSION}.zip'
with ZipFile(archive,'w',compression=ZIP_DEFLATED,compresslevel=8) as zip_file:
    for p in sorted(selected):
        name='Herdr-Mod-Kit/'+p.relative_to(kit).as_posix()
        if p==kit/'kit.py':
            original=p.read_bytes()
            needle=b'PAYLOAD_SHA256 = None'
            if original.count(needle)!=1:raise ValueError('missing manifest anchor')
            zip_file.writestr(name,original.replace(needle, b"PAYLOAD_SHA256 = '"+hash_file(kit/'payload.json').encode()+b"'"))
        else:
            zip_file.write(p,name)
with ZipFile(archive) as zip_file:
    assert zip_file.testzip() is None
    print(f'Archive validated with {len(zip_file.namelist())} entries and {archive.stat().st_size:,} bytes')
shutil.copyfile(kit/'AGENT_INSTALL.md',outputs/'Herdr-GPT-설치-안내.md')
