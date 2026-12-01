// Windows LPAC PDFium worker. Only fixed-size little-endian numbers and RGBA pixels cross into
// the broker. The worker receives a read-only file handle, never a document or cache pathname.
using System;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

internal static class Worker {
    const string Dll = "pdfium.dll";
    [DllImport(Dll)] static extern void FPDF_InitLibrary();
    [DllImport(Dll)] static extern void FPDF_DestroyLibrary();
    [DllImport(Dll)] static extern IntPtr FPDF_LoadMemDocument64(IntPtr data, UIntPtr size, IntPtr password);
    [DllImport(Dll)] static extern void FPDF_CloseDocument(IntPtr doc);
    [DllImport(Dll)] static extern int FPDF_GetPageCount(IntPtr doc);
    [StructLayout(LayoutKind.Sequential)] struct PageSize { public float Width, Height; }
    [DllImport(Dll)] static extern int FPDF_GetPageSizeByIndexF(IntPtr doc, int index, out PageSize size);
    [DllImport(Dll)] static extern IntPtr FPDF_LoadPage(IntPtr doc, int index);
    [DllImport(Dll)] static extern void FPDF_ClosePage(IntPtr page);
    [DllImport(Dll)] static extern float FPDF_GetPageWidthF(IntPtr page);
    [DllImport(Dll)] static extern float FPDF_GetPageHeightF(IntPtr page);
    [DllImport(Dll)] static extern IntPtr FPDFBitmap_CreateEx(int width, int height, int format, IntPtr buffer, int stride);
    [DllImport(Dll)] static extern void FPDFBitmap_Destroy(IntPtr bmp);
    [DllImport(Dll)] static extern int FPDFBitmap_FillRect(IntPtr bmp, int x, int y, int w, int h, uint color);
    [DllImport(Dll)] static extern void FPDF_RenderPageBitmap(IntPtr bmp, IntPtr page, int x, int y, int w, int h, int rotation, int flags);
    [DllImport(Dll)] static extern IntPtr FPDFBitmap_GetBuffer(IntPtr bmp);
    [DllImport(Dll)] static extern int FPDF_PageToDevice(IntPtr page, int x, int y, int w, int h, int rotation,
                                                         double px, double py, out int dx, out int dy);
    [DllImport(Dll)] static extern IntPtr FPDFText_LoadPage(IntPtr page);
    [DllImport(Dll)] static extern void FPDFText_ClosePage(IntPtr text);
    [DllImport(Dll)] static extern int FPDFText_CountChars(IntPtr text);
    [DllImport(Dll)] static extern uint FPDFText_GetUnicode(IntPtr text, int index);
    [DllImport(Dll)] static extern int FPDFText_GetCharBox(IntPtr text, int index, out double l, out double r,
                                                           out double b, out double t);

    static void Bitmap(IntPtr page, int width, int height, BinaryWriter output) {
        var bmp = FPDFBitmap_CreateEx(width, height, 4, IntPtr.Zero, width*4); // BGRA
        if (bmp == IntPtr.Zero) throw new InvalidDataException();
        try {
            if (FPDFBitmap_FillRect(bmp, 0, 0, width, height, 0xffffffff) == 0) throw new InvalidDataException();
            FPDF_RenderPageBitmap(bmp, page, 0, 0, width, height, 0, 0x11); // annotations, reverse byte order
            var buffer = FPDFBitmap_GetBuffer(bmp);
            var block = new byte[65536];
            int length = width * height * 4;
            for (int pos=0; pos<length; pos+=block.Length) {
                int size = Math.Min(block.Length, length-pos);
                Marshal.Copy(IntPtr.Add(buffer, pos), block, 0, size);
                output.Write(block, 0, size);
            }
        } finally { FPDFBitmap_Destroy(bmp); }
    }

    // Same normalized affine transform as the viewer uses for rotated / cropped text.
    static int Coord(double normalized) {
        return (int)Math.Round(Math.Max(0, Math.Min(1, normalized)) * 100000);
    }

    static void Characters(IntPtr page, BinaryWriter output) {
        var text = FPDFText_LoadPage(page);
        if (text == IntPtr.Zero) { output.Write(0); return; }
        try {
            int ox, oy, xx, xy, yx, yy;
            bool mapped = FPDF_PageToDevice(page,0,0,100000,100000,0,0,0,out ox,out oy) != 0;
            mapped &= FPDF_PageToDevice(page,0,0,100000,100000,0,1000,0,out xx,out xy) != 0;
            mapped &= FPDF_PageToDevice(page,0,0,100000,100000,0,0,1000,out yx,out yy) != 0;
            double ax=(xx-ox)/1e8, ay=(xy-oy)/1e8, bx=(yx-ox)/1e8, by=(yy-oy)/1e8;
            int count = Math.Min(50000, Math.Max(0, FPDFText_CountChars(text)));
            output.Write(count);
            for (int i=0; i<count; i++) {
                uint c=FPDFText_GetUnicode(text,i);
                output.Write(c);
                double l,r,b,t;
                int x0=-1, y0=-1, x1=-1, y1=-1;
                if (mapped && c>0 && c<=0x10ffff && (c<0xd800 || c>0xdfff) &&
                    (c>65535 || !Char.IsWhiteSpace((char)c)) && FPDFText_GetCharBox(text,i,out l,out r,out b,out t)!=0) {
                    double lx=ax*l+bx*b+ox/1e5, rx=ax*r+bx*t+ox/1e5;
                    double ly=ay*l+by*b+oy/1e5, ry=ay*r+by*t+oy/1e5;
                    x0=Coord(Math.Min(lx,rx)); x1=Coord(Math.Max(lx,rx));
                    y0=Coord(Math.Min(ly,ry)); y1=Coord(Math.Max(ly,ry));
                }
                output.Write(x0); output.Write(y0); output.Write(x1); output.Write(y1);
            }
        } finally { FPDFText_ClosePage(text); }
    }

    static void Serve(IntPtr doc, BinaryReader input, BinaryWriter output) {
        int count=FPDF_GetPageCount(doc);
        if (count<=0 || count>250000) throw new InvalidDataException();
        output.Write(count); output.Flush();
        if (input.ReadBoolean()) {
            for (int i=0; i<count; i++) {
                PageSize size;
                if (FPDF_GetPageSizeByIndexF(doc,i,out size)==0) throw new InvalidDataException();
                output.Write(size.Width); output.Write(size.Height);
            }
            output.Flush();
        }
        for (;;) {
            int index = input.ReadInt32();
            if (index == -1) break;
            var page = FPDF_LoadPage(doc,index);
            if (page == IntPtr.Zero) throw new InvalidDataException();
            try {
                output.Write(FPDF_GetPageWidthF(page)); output.Write(FPDF_GetPageHeightF(page)); output.Flush();
                int width=input.ReadInt32(), height=input.ReadInt32();
                if (width<1 || height<1 || width>4096 || height>4096) throw new InvalidDataException();
                bool pixels=input.ReadBoolean(), chars=input.ReadBoolean();
                if (pixels) Bitmap(page,width,height,output);
                if (chars) Characters(page,output);
                output.Flush();
            } finally { FPDF_ClosePage(page); }
        }
    }

    static int Main(string[] args) {
        try {
            using (var source = new FileStream(new SafeFileHandle(new IntPtr(Int64.Parse(args[0])),true),FileAccess.Read))
            using (var map=MemoryMappedFile.CreateFromFile(source,null,0,MemoryMappedFileAccess.Read,
                                                           HandleInheritability.None,true))
            using (var view=map.CreateViewAccessor(0,0,MemoryMappedFileAccess.Read)) {
                FPDF_InitLibrary();
                try {
                    var doc=FPDF_LoadMemDocument64(view.SafeMemoryMappedViewHandle.DangerousGetHandle(),
                                                   (UIntPtr)(ulong)source.Length,IntPtr.Zero);
                    if (doc==IntPtr.Zero) return 2;
                    try {
                        using (var input=new BinaryReader(Console.OpenStandardInput()))
                        using (var output=new BinaryWriter(new BufferedStream(Console.OpenStandardOutput(),65536)))
                            Serve(doc,input,output);
                    } finally { FPDF_CloseDocument(doc); }
                } finally { FPDF_DestroyLibrary(); }
            }
            return 0;
        } catch { return 1; }
    }
}
