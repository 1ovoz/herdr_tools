"""Native decoder coverage with trusted local fixtures, including hosts denying nested Seatbelt."""
from pathlib import Path
import os
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zlib

import bridge


def make_pdf(rotation):
    objects = [
        b'<</Type/Catalog/Pages 2 0 R>>', b'<</Type/Pages/Kids[3 0 R]/Count 1>>',
        (f'<</Type/Page/Parent 2 0 R/MediaBox[0 0 330 290]/CropBox[30 40 230 140]'
         f'/Rotate {rotation}/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>').encode(),
        b'<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>',
    ]
    content = b'1 0 0 rg 40 110 20 20 re f 0 0 0 rg BT /F1 18 Tf 90 60 Td (H) Tj ET'
    objects.append(b'<</Length '+str(len(content)).encode()+b'>>\nstream\n'+content+b'\nendstream')
    data = bytearray(b'%PDF-1.4\n')
    offsets = [0]
    for i, obj in enumerate(objects,1):
        offsets.append(len(data))
        data.extend(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
    start = len(data)
    data.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:
        data.extend(f'{offset:010} 00000 n \n'.encode())
    data.extend(f'trailer\n<</Root 1 0 R/Size {len(offsets)}>>\nstartxref\n{start}\n%%EOF'.encode())
    return bytes(data)


def png_pixels(path):
    data=path.read_bytes()
    width,height=struct.unpack('>II',data[16:24])
    compressed=bytearray()
    pos=8
    while pos<len(data):
        size=struct.unpack_from('>I',data,pos)[0]
        if data[pos+4:pos+8]==b'IDAT':compressed.extend(data[pos+8:pos+8+size])
        pos+=size+12
    rows=zlib.decompress(compressed)
    return [list(struct.iter_unpack('4B', rows[y*(width*4+1)+1:(y+1)*(width*4+1)]))
            for y in range(height)]


@unittest.skipUnless(sys.platform=='darwin','Apple native decoder')
class AppleDecoder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch=tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.scratch.cleanup)
        import macos_decoder
        cls.decoder=macos_decoder
        cls.worker=Path(cls.scratch.name)/'decoder'
        macos_decoder.build_worker(cls.worker)

    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.use(mock.patch.object(self.decoder,'worker_path',return_value=self.worker))

    def use(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def trusted_fixture_worker(self):
        # Only the test harness substitutes the launcher, to exercise PDFKit and ImageIO
        # on CI even when its outer sandbox rejects all new Seatbelt profiles.
        self.use(mock.patch.object(self.decoder,'sandbox_command',side_effect=lambda worker,source:[str(worker)]))

    def test_large_local_pdf_is_rejected_before_worker_start(self):
        document = self.root / 'large.pdf'
        with document.open('wb') as stream:
            stream.truncate(bridge.PDF_CACHE_BYTES + 1)
        with mock.patch('pdf_sandbox.launch') as launch:
            with self.assertRaisesRegex(bridge.Failure, '512 MiB'):
                bridge.render_pdf(document, 0, 400, self.root / 'cache')
            launch.assert_not_called()

    def test_pdf_worker_main_bundle_in_production_sandbox(self):
        # Check the bundle PDFKit's startup code needs, without opening a PDF or starting AppKit.
        # Match the staged worker location. Its helpers directory is separate from the input.
        helpers = self.root / 'helpers'
        helpers.mkdir()
        probe = helpers / 'macos_decoder'
        fixture = self.root / 'probe.pdf'
        fixture.write_bytes(make_pdf(0))
        program = r"""
#include <CoreFoundation/CoreFoundation.h>
#include <errno.h>
#include <stdio.h>
#include <sys/stat.h>

int main(int argc, char **argv) {
    struct stat st;
    int directory_error = stat(argv[1], &st) == 0 ? 0 : errno;
    CFBundleRef bundle = CFBundleGetMainBundle();
    printf("main_bundle=%s worker_directory_stat_errno=%d\n",
           bundle ? "available" : "missing", directory_error);
    return bundle && directory_error == 0 ? 0 : 1;
}
"""
        subprocess.run(['/usr/bin/xcrun', 'clang', '-arch', 'arm64', '-x', 'c', '-',
                        '-framework', 'CoreFoundation', '-o', str(probe)],
                       input=program, text=True, check=True)
        command = self.decoder.sandbox_command(probe, fixture) + [str(helpers.resolve())]
        result = subprocess.run(command, cwd='/', env={'PATH': '/usr/bin:/bin'},
                                text=True, capture_output=True, timeout=10)
        if result.returncode and 'sandbox_apply: Operation not permitted' in result.stderr:
            self.skipTest('Host denies nested Seatbelt. Run this probe from Terminal')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_rotated_cropped_pdf_pixels_and_text_use_the_same_coordinates(self):
        self.trusted_fixture_worker()
        for rotation,red in [(0,(.1,.2)),(90,(.8,.1)),(180,(.9,.8)),(270,(.2,.9))]:
            with self.subTest(rotation=rotation):
                source=self.root/f'{rotation}.pdf'
                source.write_bytes(make_pdf(rotation))
                page=bridge.render_pdf(source,0,400,self.root/'cache',include_sizes=True)
                self.assertEqual(page['sizes'],[[200,100] if rotation in (0,180) else [100,200]])
                pixels=png_pixels(Path(page['image']))
                w,h=page['width'],page['height']
                self.assertEqual(pixels[int(red[1]*h)][int(red[0]*w)],(255,0,0,255))
                char=next(c for c in page['chars'] if c['t']=='H')
                x0,y0,x1,y1=char['r']
                dark=[(x/w,y/h) for y,row in enumerate(pixels) for x,p in enumerate(row) if max(p[:3])<64]
                self.assertGreater(len(dark),30)
                self.assertTrue(all(x0-.01 <= x <= x1+.01 and y0-.01 <= y <= y1+.01 for x,y in dark),char)

    def test_image_alpha_orientation_and_clip_pixels(self):
        self.trusted_fixture_worker()
        from io import BytesIO
        source=self.root/'alpha.png'
        with source.open('wb') as output:
            rows=b'\xff\0\0\x80'*8+b'\0\0\xff\xff'*8
            bridge.write_pdf_png(BytesIO(rows),8,2,output)
        result=bridge.render_image(source,self.root/'cache')
        self.assertEqual((result['width'],result['height']),(8,2))
        pixels=png_pixels(Path(result['image']))
        self.assertEqual((pixels[0][0],pixels[-1][-1]),((255,0,0,128),(0,0,255,255)))
        html=self.root/'html'
        html.mkdir()
        frame=html/('a'*64+'.png')
        frame.write_bytes(source.read_bytes())
        clip=bridge.annotation_clip(self.root,self.root,dict(image=str(frame.relative_to(self.root)),pixels=[2,1,4,1]))
        self.assertEqual(png_pixels(Path(clip['path'])),[[(0,0,255,255)]*4])
        jpeg=self.root/'portrait.jpg'
        subprocess.run(['/usr/bin/sips','-s','format','jpeg',str(source),'--out',str(jpeg)],
                       check=True,capture_output=True)
        data=jpeg.read_bytes()
        exif=b'Exif\0\0II'+struct.pack('<HIHHHIH',42,8,1,274,3,1,6)+b'\0'*6
        jpeg.write_bytes(data[:2]+b'\xff\xe1'+struct.pack('>H',len(exif)+2)+exif+data[2:])
        oriented=bridge.render_image(jpeg,self.root/'cache')
        self.assertEqual((oriented['width'],oriented['height']),(2,8))

    def test_preview_caches_create_and_repair_private_permissions(self):
        self.trusted_fixture_worker()
        from io import BytesIO
        document=self.root/'read.pdf'
        document.write_bytes(make_pdf(0))
        picture=self.root/'read.png'
        with picture.open('wb') as stream:
            bridge.write_pdf_png(BytesIO(b'\xff\0\0\xff'),1,1,stream)
        requests=(('pages',lambda folder:bridge.render_pdf(document,0,400,folder)),
                  ('images',lambda folder:bridge.render_image(picture,folder)))
        previous=os.umask(0o022)
        self.addCleanup(os.umask,previous)
        for name,render in requests:
            with self.subTest(name=name):
                folder=self.root/name
                path=Path(render(folder)['image'])
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode),0o700)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
                before=path.read_bytes()
                folder.chmod(0o755)
                path.chmod(0o644)
                self.assertEqual(Path(render(folder)['image']),path)
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode),0o700)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
                self.assertEqual(path.read_bytes(),before)

    def test_image_preview_rejects_an_existing_aliased_cache(self):
        self.trusted_fixture_worker()
        from io import BytesIO
        source=self.root/'read.png'
        with source.open('wb') as stream:
            bridge.write_pdf_png(BytesIO(b'\xff\0\0\xff'),1,1,stream)
        outside=self.root/'outside'
        outside.mkdir()
        outside.chmod(0o755)
        cache=self.root/'images'
        cache.symlink_to(outside,target_is_directory=True)
        with self.assertRaises(bridge.Failure) as caught:
            bridge.render_image(source,cache)
        self.assertEqual(caught.exception.code,'cache')
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode),0o755)
        self.assertEqual(list(outside.iterdir()),[])
        cache.unlink()
        result=Path(bridge.render_image(source,cache)['image'])
        result.unlink()
        reference=outside/'private.png'
        reference.write_bytes(source.read_bytes())
        reference.chmod(0o644)
        for link in (result.symlink_to,lambda path:os.link(path,result)):
            with self.subTest(link=link):
                link(reference)
                with self.assertRaises(bridge.Failure) as caught:
                    bridge.render_image(source,cache)
                self.assertEqual(caught.exception.code,'cache')
                self.assertEqual(stat.S_IMODE(reference.stat().st_mode),0o644)
                self.assertEqual(reference.read_bytes(),source.read_bytes())
                result.unlink()

    def test_private_sibling_and_loopback_denied_inside_production_profile(self):
        check=subprocess.run(['/usr/bin/sandbox-exec','-p','(version 1)(allow default)','/usr/bin/true'],
                             capture_output=True)
        if check.returncode and b'Operation not permitted' in check.stderr:
            self.skipTest('Host denies nested Seatbelt. Run this profile probe on an ordinary macOS desktop')
        self.assertEqual(check.returncode,0,check.stderr)
        probe=self.root/'probe'
        program=r"""
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
static int denied(int result) { return result == -1 && (errno == EACCES || errno == EPERM); }

static int check_open(const char *label, const char *path, int flags, int should_open) {
    int fd = open(path, flags);
    if (fd >= 0) {
        close(fd);
        if (should_open) return 0;
        fprintf(stderr, "%s: unexpectedly allowed\n", label);
    } else {
        if (!should_open && denied(fd)) return 0;
        perror(label);
    }
    return 1;
}

static int check_loopback(int port) {
    int sock = socket(AF_INET, SOCK_STREAM, 0);
    if (denied(sock)) return 0;
    if (sock < 0) { perror("socket"); return 1; }
    struct sockaddr_in addr = {.sin_family=AF_INET, .sin_port=htons(port),
                               .sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
    int result = connect(sock, (struct sockaddr *)&addr, sizeof(addr));
    int blocked = denied(result);
    if (result == 0) fprintf(stderr, "loopback connect: unexpectedly allowed\n");
    else if (!blocked) perror("loopback connect");
    close(sock);
    return !blocked;
}

int main(int argc, char **argv) {
    if (argc != 4) return 1;
    int failures = check_open("selected PDF read", argv[1], O_RDONLY, 1);
    failures += check_open("selected PDF write", argv[1], O_WRONLY, 0);
    failures += check_open("sibling read", argv[2], O_RDONLY, 0);
    failures += check_open("sibling write", argv[2], O_WRONLY, 0);
    return failures + check_loopback(atoi(argv[3]));
}"""
        subprocess.run(['/usr/bin/xcrun','clang','-x','c','-','-o',str(probe)],
                       input=program,text=True,check=True)
        # Use the same canonical path as the literal SOURCE in the production profile.
        # macOS TMPDIR commonly starts at /var, a symlink to /private/var.
        fixture_dir = self.root.resolve(strict=True)
        source=fixture_dir/'selected.pdf'
        private=fixture_dir/'sibling.txt'
        source.write_bytes(make_pdf(0))
        private.write_bytes(b'local test fixture')
        with socket.socket() as server:
            server.bind(('127.0.0.1',0))
            server.listen()
            command=self.decoder.sandbox_command(probe,source)
            result=subprocess.run([*command,str(source),str(private),str(server.getsockname()[1])],
                                  cwd='/', env={'PATH':'/usr/bin:/bin'}, text=True, capture_output=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_production_sandbox_or_explicit_renderer_failure(self):
        source=self.root/'document.pdf'
        source.write_bytes(make_pdf(0))
        check=subprocess.run(['/usr/bin/sandbox-exec','-p','(version 1)(allow default)','/usr/bin/true'],
                             capture_output=True)
        if check.returncode and b'Operation not permitted' in check.stderr:
            with self.assertRaises(bridge.Failure) as caught:
                bridge.render_pdf(source,0,400,self.root/'cache')
            self.assertEqual(caught.exception.code,'renderer')
            # The OS parsed our real profile and reached sandbox_apply, rather than
            # rejecting its syntax or failing to find the native worker.
            rejected=subprocess.run(self.decoder.sandbox_command(self.worker,source)+['0','pdf'],
                                    capture_output=True)
            self.assertIn(b'sandbox_apply: Operation not permitted',rejected.stderr)
            frame=self.root/('a'*64+'.png')
            from io import BytesIO
            with frame.open('wb') as output:
                bridge.write_pdf_png(BytesIO(bytes([255]*4)),1,1,output)
            with self.assertRaises(bridge.Failure) as image:
                bridge.render_image(frame,self.root/'cache')
            self.assertEqual(image.exception.code,'renderer')
            self.assertFalse(list((self.root/'cache').glob('*.png')))
        else:
            self.assertEqual(check.returncode,0,check.stderr)
            result=bridge.render_pdf(source,0,400,self.root/'cache')
            self.assertTrue(result['chars'])


if __name__=='__main__':
    unittest.main()
