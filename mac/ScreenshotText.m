#import <Foundation/Foundation.h>
#import <Vision/Vision.h>
#import <ImageIO/ImageIO.h>

// Read a single image from stdin. Coordinates use a top-left origin.
int main(void) {
    @autoreleasepool {
        NSData *data = [[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
        CGImageSourceRef src = CGImageSourceCreateWithData((__bridge CFDataRef)data, NULL);
        if (!src) return 2;
        NSDictionary *info = CFBridgingRelease(CGImageSourceCopyPropertiesAtIndex(src, 0, NULL));
        double width = [info[(__bridge NSString *)kCGImagePropertyPixelWidth] doubleValue];
        double height = [info[(__bridge NSString *)kCGImagePropertyPixelHeight] doubleValue];
        if (width * height > 40000000 || width < 20 || height < 20) { CFRelease(src); return 2; }
        NSDictionary *options = @{(__bridge NSString *)kCGImageSourceCreateThumbnailFromImageAlways:@YES,
            (__bridge NSString *)kCGImageSourceCreateThumbnailWithTransform:@YES,
            (__bridge NSString *)kCGImageSourceThumbnailMaxPixelSize:@3600};
        CGImageRef img = CGImageSourceCreateThumbnailAtIndex(src, 0, (__bridge CFDictionaryRef)options);
        CFRelease(src);
        if (!img) return 2;
        VNRecognizeTextRequest *task = [[VNRecognizeTextRequest alloc] init];
        task.recognitionLevel = VNRequestTextRecognitionLevelAccurate;
        task.recognitionLanguages = @[@"en-US", @"ru-RU"];
        task.usesLanguageCorrection = NO;
        VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:img options:@{}];
        NSError *error = nil;
        if (![handler performRequests:@[task] error:&error]) {
            fprintf(stderr, "%s\n", error.localizedDescription.UTF8String); CGImageRelease(img); return 3;
        }
        NSMutableArray *lines = [NSMutableArray array];
        for (VNRecognizedTextObservation *obs in task.results) {
            VNRecognizedText *candidate = [obs topCandidates:1].firstObject;
            if (!candidate.string.length) continue;
            CGRect b = obs.boundingBox;
            [lines addObject:@{@"text":candidate.string,@"x":@(CGRectGetMinX(b)),@"y":@(1-CGRectGetMaxY(b)),
                              @"w":@(b.size.width),@"h":@(b.size.height)}];
        }
        CGImageRelease(img);
        NSData *result = [NSJSONSerialization dataWithJSONObject:lines options:0 error:&error];
        if (!result) return 3;
        [[NSFileHandle fileHandleWithStandardOutput] writeData:result];
    }
    return 0;
}
