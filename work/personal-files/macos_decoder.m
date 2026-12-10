// This worker receives one inherited, read-only document descriptor. Its stdout wire
// protocol is restricted to fixed-size numbers and bitmap rows checked by the broker.
#import <Foundation/Foundation.h>
#import <CoreGraphics/CoreGraphics.h>
#import <ImageIO/ImageIO.h>
#import <PDFKit/PDFKit.h>
#include <math.h>
#include <stdint.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <unistd.h>

static void require(BOOL ok) {
    if (!ok) _exit(2);
}

static void reply(const void *buffer, size_t bytes) {
    require(fwrite(buffer, 1, bytes, stdout) == bytes);
}

static int32_t requestInt(void) {
    int32_t n;
    require(fread(&n, sizeof(n), 1, stdin) == 1);
    return n;
}

static BOOL requestFlag(void) {
    int value = fgetc(stdin);
    require(value == 0 || value == 1);
    return value == 1;
}

static CGContextRef bitmap(size_t width, size_t height) {
    CGColorSpaceRef color = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef context = CGBitmapContextCreate(NULL, width, height, 8, width * 4, color,
                                                 kCGBitmapByteOrder32Big | kCGImageAlphaPremultipliedLast);
    CGColorSpaceRelease(color);
    require(context != NULL);
    return context;
}

static void imageReply(NSData *data, const char *mode, int argc, char **argv) {
    CGImageSourceRef source = CGImageSourceCreateWithData((__bridge CFDataRef)data, NULL);
    require(source != NULL);
    CFStringRef type = CGImageSourceGetType(source);
    BOOL crop = strcmp(mode, "crop") == 0;
    require(type && (CFEqual(type, CFSTR("public.png")) || (!crop && CFEqual(type, CFSTR("public.jpeg")))));
    NSDictionary *properties = CFBridgingRelease(CGImageSourceCopyPropertiesAtIndex(source, 0, NULL));
    uint64_t width = [properties[(__bridge NSString *)kCGImagePropertyPixelWidth] unsignedLongLongValue];
    uint64_t height = [properties[(__bridge NSString *)kCGImagePropertyPixelHeight] unsignedLongLongValue];
    uint64_t maxPixels = crop ? 12000000 : 100000000;
    require(width && height && width <= maxPixels / height);
    CGImageRef image;
    if (crop) {
        require(argc == 7);
        int x = atoi(argv[3]), y = atoi(argv[4]), w = atoi(argv[5]), h = atoi(argv[6]);
        require(x >= 0 && y >= 0 && w > 0 && h > 0 && (uint64_t)x + w <= width && (uint64_t)y + h <= height);
        CGImageRef full = CGImageSourceCreateImageAtIndex(source, 0, NULL);
        require(full != NULL);
        image = CGImageCreateWithImageInRect(full, CGRectMake(x, y, w, h));
        CGImageRelease(full);
    } else {
        NSDictionary *options = @{(__bridge NSString *)kCGImageSourceCreateThumbnailFromImageAlways: @YES,
                                  (__bridge NSString *)kCGImageSourceCreateThumbnailWithTransform: @YES,
                                  (__bridge NSString *)kCGImageSourceThumbnailMaxPixelSize: @(MIN(MAX(width,height), 2560))};
        image = CGImageSourceCreateThumbnailAtIndex(source, 0, (__bridge CFDictionaryRef)options);
    }
    CFRelease(source);
    require(image != NULL);
    uint32_t size[] = {(uint32_t)CGImageGetWidth(image), (uint32_t)CGImageGetHeight(image)};
    if (!crop) require(size[0] && size[1] && size[0] <= 2560 && size[1] <= 2560);
    CGContextRef context = bitmap(size[0], size[1]);
    CGContextDrawImage(context, CGRectMake(0, 0, size[0], size[1]), image);
    CGImageRelease(image);
    // PNG stores straight alpha. CoreGraphics provides premultiplied RGB bytes.
    uint8_t *pixels = CGBitmapContextGetData(context);
    size_t bytes = (size_t)size[0] * size[1] * 4;
    for (size_t i = 0; i < bytes; i += 4) {
        unsigned alpha = pixels[i+3];
        if (alpha != 0 && alpha != 255) {
            for (size_t c = 0; c < 3; c++)
                pixels[i+c] = MIN(255, (pixels[i+c] * 255 + alpha / 2) / alpha);
        }
    }
    reply(size, sizeof(size));
    reply(pixels, bytes);
    CGContextRelease(context);
}

// PDFKit draws relative to the rotated crop box. Keep its very same transform for
// text selection, including non-zero origins. The web viewer's origin is top left.
static CGRect displayedBox(PDFPage *page) {
    require(page != nil);
    CGRect crop = [page boundsForBox:kPDFDisplayBoxCropBox];
    CGRect box = CGRectApplyAffineTransform(crop, [page transformForBox:kPDFDisplayBoxCropBox]);
    require(isfinite(box.origin.x) && isfinite(box.origin.y) && isfinite(box.size.width)
            && isfinite(box.size.height) && box.size.width > 0 && box.size.height > 0);
    return box;
}

static void pageSize(CGRect box) {
    float size[] = {box.size.width, box.size.height};
    reply(size, sizeof(size));
}

static void pagePixels(PDFPage *page, CGRect box, int width, int height) {
    CGContextRef context = bitmap(width, height);
    CGContextSetRGBFillColor(context, 1, 1, 1, 1);
    CGContextFillRect(context, CGRectMake(0, 0, width, height));
    CGContextScaleCTM(context, width / box.size.width, height / box.size.height);
    CGContextTranslateCTM(context, -box.origin.x, -box.origin.y);
    [page drawWithBox:kPDFDisplayBoxCropBox toContext:context];
    reply(CGBitmapContextGetData(context), (size_t)width * height * 4);
    CGContextRelease(context);
}

static int32_t coordinate(CGFloat value) {
    return (int32_t)llround(fmax(0, fmin(1, value)) * 100000);
}

struct Character {
    uint32_t code;
    int32_t bounds[4];
};

static void pageCharacters(PDFPage *page, CGRect box) {
    NSString *string = page.string;
    NSUInteger limit = MIN(string.length, page.numberOfCharacters);
    NSUInteger capacity = MIN(limit, 50000);
    NSMutableData *buffer = [NSMutableData dataWithLength:capacity * sizeof(struct Character)];
    struct Character *characters = buffer.mutableBytes;
    NSCharacterSet *whitespace = NSCharacterSet.whitespaceAndNewlineCharacterSet;
    CGAffineTransform transform = [page transformForBox:kPDFDisplayBoxCropBox];
    int32_t count = 0;
    for (NSUInteger i = 0; i < limit && count < capacity; i++) {
        NSUInteger first = i;
        unichar high = [string characterAtIndex:i];
        uint32_t code = high;
        if (CFStringIsSurrogateHighCharacter(high) && i + 1 < limit) {
            unichar low = [string characterAtIndex:i+1];
            if (CFStringIsSurrogateLowCharacter(low)) {
                code = CFStringGetLongCharacterForSurrogatePair(high, low);
                i++;
            }
        }
        struct Character c = {code, {-1,-1,-1,-1}};
        if (![whitespace longCharacterIsMember:code]) {
            CGRect r = CGRectApplyAffineTransform([page characterBoundsAtIndex:first], transform);
            if (!CGRectIsEmpty(r) && !CGRectIsInfinite(r)) {
                c.bounds[0] = coordinate((CGRectGetMinX(r) - CGRectGetMinX(box)) / box.size.width);
                c.bounds[1] = coordinate((CGRectGetMaxY(box) - CGRectGetMaxY(r)) / box.size.height);
                c.bounds[2] = coordinate((CGRectGetMaxX(r) - CGRectGetMinX(box)) / box.size.width);
                c.bounds[3] = coordinate((CGRectGetMaxY(box) - CGRectGetMinY(r)) / box.size.height);
            }
        }
        characters[count++] = c;
    }
    reply(&count, sizeof(count));
    reply(characters, count * sizeof(*characters));
}

static void pdfReply(NSData *data) {
    PDFDocument *doc = [[PDFDocument alloc] initWithData:data];
    require(doc && !doc.isLocked && doc.pageCount > 0 && doc.pageCount <= 250000);
    int32_t count = (int32_t)doc.pageCount;
    reply(&count, sizeof(count));
    fflush(stdout);
    if (requestFlag()) {
        for (int i = 0; i < count; i++) @autoreleasepool {
            pageSize(displayedBox([doc pageAtIndex:i]));
        }
        fflush(stdout);
    }
    for (;;) @autoreleasepool {
        int index = requestInt();
        if (index == -1) return;
        require(index >= 0 && index < count);
        PDFPage *page = [doc pageAtIndex:index];
        CGRect box = displayedBox(page);
        pageSize(box);
        fflush(stdout);
        int w = requestInt(), h = requestInt();
        require(w > 0 && w <= 4096 && h > 0 && h <= 4096);
        BOOL pixels = requestFlag(), chars = requestFlag();
        if (pixels) pagePixels(page, box, w, h);
        if (chars) pageCharacters(page, box);
        fflush(stdout);
    }
}

int main(int argc, char **argv) {
    @autoreleasepool {
        require(argc >= 3);
        struct rlimit cpu = {80, 80}, core = {0, 0};
        require(!setrlimit(RLIMIT_CPU, &cpu) && !setrlimit(RLIMIT_CORE, &core));
        alarm(90);  // Also bound a stalled worker after an unexpected broker exit.
        reply("HDR1", 4);
        fflush(stdout);
        int fd = atoi(argv[1]);
        struct stat info;
        require(!fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size > 0);
        BOOL pdf = !strcmp(argv[2], "pdf");
        require(pdf || !strcmp(argv[2], "image") || !strcmp(argv[2], "crop"));
        require(info.st_size <= (pdf ? 512LL : 128LL) * 1024 * 1024);
        void *bytes = mmap(NULL, (size_t)info.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
        require(bytes != MAP_FAILED);
        close(fd);
        NSData *data = [NSData dataWithBytesNoCopy:bytes length:(NSUInteger)info.st_size freeWhenDone:NO];
        if (pdf) pdfReply(data);
        else imageReply(data, argv[2], argc, argv);
        fflush(stdout);
        // Retire this one-document process and its mapping together.
    }
    return 0;
}
