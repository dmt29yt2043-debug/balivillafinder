#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>

// Only a verified chat-list row can receive AXPress. No composer or keyboard commands.
static id value(id e, NSString *key) {
    CFTypeRef v = NULL;
    if (AXUIElementCopyAttributeValue((__bridge AXUIElementRef)e, (__bridge CFStringRef)key, &v) != kAXErrorSuccess) return nil;
    return CFBridgingRelease(v);
}
static NSString *str(id e, NSString *key) {
    id v = value(e,key);
    return [v isKindOfClass:NSString.class] ? v : @"";
}
static NSString *label(id e) {
    NSMutableOrderedSet *s = [NSMutableOrderedSet orderedSet];
    for (NSString *k in @[@"AXTitle",@"AXDescription",@"AXValue"]) {
        NSString *v=str(e,k); if(v.length) [s addObject:v];
    }
    return [s.array componentsJoinedByString:@" "];
}
static NSArray *walk(id root) {
    NSMutableArray *result=[NSMutableArray array], *stack=[NSMutableArray arrayWithObject:root];
    while(stack.count && result.count<3500) {
        id e=stack.lastObject; [stack removeLastObject]; [result addObject:e];
        id children=value(e,@"AXChildren");
        if([children isKindOfClass:NSArray.class]) [stack addObjectsFromArray:[children reverseObjectEnumerator].allObjects];
    }
    return result;
}
static NSString *phone(NSString *s, NSArray *allowed) {
    NSRegularExpression *re=[NSRegularExpression regularExpressionWithPattern:@"\\+62[ 0-9()-]{6,22}[0-9]" options:0 error:nil];
    for(NSTextCheckingResult *m in [re matchesInString:s options:0 range:NSMakeRange(0,s.length)]) {
        NSString *n=[[[s substringWithRange:m.range] componentsSeparatedByCharactersInSet:NSCharacterSet.decimalDigitCharacterSet.invertedSet] componentsJoinedByString:@""];
        if([allowed containsObject:n])return n;
    }
    return nil;
}
static NSString *header(NSArray *elements,NSArray *phones) {
    for(id e in elements) {
        NSString *identifier=str(e,@"AXIdentifier").lowercaseString;
        if([identifier containsString:@"list"])continue;
        if([identifier containsString:@"header"] || [identifier containsString:@"chattitle"] || [str(e,@"AXRole") isEqual:@"AXWindow"]) {
            NSString *n=phone(label(e),phones); if(n)return n;
        }
    }
    return nil;
}
static NSDictionary *readChat(NSDictionary *cfg) {
    NSArray *phones=cfg[@"phones"];
    if(![phones isKindOfClass:NSArray.class])return @{@"error":@"Нужны рабочие номера"};
    if(!AXIsProcessTrusted())return @{@"error":@"Нужен доступ Accessibility для чтения WhatsApp"};
    NSRunningApplication *wa=[NSRunningApplication runningApplicationsWithBundleIdentifier:@"net.whatsapp.WhatsApp"].firstObject;
    if(!wa)return @{@"error":@"WhatsApp закрыт"};
    id app=CFBridgingRelease(AXUIElementCreateApplication(wa.processIdentifier));
    AXUIElementSetMessagingTimeout((__bridge AXUIElementRef)app,1.5);
    NSArray *elements=walk(app); NSString *target=cfg[@"rotate"];
    if(target && [phones containsObject:target] && ![target isEqual:header(elements,phones)]) {
        for(id e in elements) {
            NSString *identifier=str(e,@"AXIdentifier").lowercaseString;
            if([identifier containsString:@"chatlist"] && ([identifier containsString:@"cell"] || [identifier containsString:@"conversation"] || [identifier containsString:@"result"]) && [target isEqual:phone(label(e),phones)]) {
                AXUIElementPerformAction((__bridge AXUIElementRef)e,kAXPressAction);
                [NSThread sleepForTimeInterval:0.35];elements=walk(app);break;
            }
        }
    }
    NSString *number=header(elements,phones);
    if(!number)return @{@"status":@"Откройте рабочий чат с номером в заголовке",@"rows":@[]};
    NSMutableArray *rows=[NSMutableArray array];
    for(id e in elements) {
        NSString *identifier=str(e,@"AXIdentifier").lowercaseString;
        if([identifier containsString:@"list"] || [identifier containsString:@"composer"] || [str(e,@"AXRole") isEqual:@"AXTextArea"])continue;
        NSString *text=label(e), *low=text.lowercaseString;
        if(!([identifier containsString:@"messagecell"] || [identifier containsString:@"messagerow"] || [identifier containsString:@"messagebubble"] || [low hasPrefix:@"your message"] || [low hasPrefix:@"message from"] || [low hasPrefix:@"ваше сообщение"]))continue;
        if(text.length && text.length<9000)[rows addObject:@{@"label":text,@"id":identifier}];
    }
    return @{@"phone":number,@"rows":rows,@"status":[NSString stringWithFormat:@"Доступных реплик: %lu",(unsigned long)rows.count]};
}
int main(void) {
    @autoreleasepool {
        NSData *data=[[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
        NSDictionary *cfg=[NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        NSDictionary *out=readChat(cfg);
        [[NSFileHandle fileHandleWithStandardOutput] writeData:[NSJSONSerialization dataWithJSONObject:out options:0 error:nil]];
    }
    return 0;
}

