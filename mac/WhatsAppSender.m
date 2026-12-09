#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>

// One explicitly requested reply. Only a verified phone-number header permits a press.
static id attr(id element, NSString *key) {
    if(!element)return nil;
    CFTypeRef result=NULL;
    AXError err=AXUIElementCopyAttributeValue((__bridge AXUIElementRef)element,(__bridge CFStringRef)key,&result);
    return err==kAXErrorSuccess?CFBridgingRelease(result):nil;
}
static NSString *digits(NSString *s) {
    return [[s componentsSeparatedByCharactersInSet:NSCharacterSet.decimalDigitCharacterSet.invertedSet] componentsJoinedByString:@""];
}
static NSString *composerText(id field) {
    id value=attr(field,@"AXValue");
    if([value isKindOfClass:NSAttributedString.class])value=[value string];
    if(![value isKindOfClass:NSString.class])return nil;
    NSString *placeholder=attr(field,@"AXPlaceholderValue");
    if([value isEqual:placeholder])return @"";
    return [value stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
}
static id textField(id root) {
    if(!root)return nil;
    NSMutableArray *elements=[NSMutableArray arrayWithObject:root];
    for(NSUInteger i=0;i<elements.count && i<40;i++){
        id e=elements[i];NSString *role=attr(e,@"AXRole");
        if(( [role isEqual:@"AXTextArea"] || [role isEqual:@"AXTextField"] ) && composerText(e)!=nil)return e;
        NSArray *children=attr(e,@"AXChildren");
        if([children isKindOfClass:NSArray.class])[elements addObjectsFromArray:children];
    }
    return root;
}
static NSDictionary *controls(id app) {
    NSMutableDictionary *found=[NSMutableDictionary dictionary];
    NSMutableArray *queue=[NSMutableArray arrayWithObject:app];
    for(NSUInteger i=0;i<queue.count && i<1600;i++) {
        id e=queue[i]; NSString *identifier=attr(e,@"AXIdentifier");
        if([@[@"NavigationBar_HeaderViewButton",@"ChatBar_ComposerTextView",@"ChatBar_SendButton"] containsObject:identifier?:@""]) found[identifier]=e;
        if([identifier isEqual:@"ChatMessagesTableView"]||[identifier containsString:@"ChatListTable"])continue;
        NSArray *children=attr(e,@"AXChildren"); if([children isKindOfClass:NSArray.class])[queue addObjectsFromArray:children];
    }
    return found;
}
static BOOL matches(NSDictionary *ui,NSString *number,NSString *name) {
    id head=ui[@"NavigationBar_HeaderViewButton"]; if(!head)return NO;
    for(NSString *field in @[@"AXDescription",@"AXTitle"]) {
        NSString *raw=attr(head,field);if(![raw isKindOfClass:NSString.class])continue;
        NSString *text=[[raw componentsSeparatedByCharactersInSet:[NSCharacterSet characterSetWithCharactersInString:@"\u200e\u200f\u202a\u202b\u202c\u2066\u2067\u2069"]] componentsJoinedByString:@""];
        if(([text hasPrefix:@"+"] && [digits(text) isEqual:number]) || (name.length && [text isEqual:name]))return YES;
    }
    return NO;
}
static NSDictionary *sendReply(NSDictionary *d) {
    NSString *phone=d[@"phone"],*body=d[@"body"];
    if(![phone isKindOfClass:NSString.class]||phone.length<7||phone.length>15||![digits(phone) isEqual:phone]||![body isKindOfClass:NSString.class]||body.length==0||body.length>4000)return @{@"error":@"Некорректный номер или текст"};
    if(!AXIsProcessTrusted())return @{@"error":@"macOS ожидает разрешения на управление приложением WhatsApp."};
    NSURL *url=[NSURL URLWithString:[@"whatsapp://send?phone=" stringByAppendingString:phone]];
    if(![[NSWorkspace sharedWorkspace] openURL:url])return @{@"error":@"Не удалось открыть WhatsApp"};
    NSDictionary *ui=nil; id app=nil;
    for(int i=0;i<20;i++){
        [NSThread sleepForTimeInterval:.25];
        NSRunningApplication *wa=[NSRunningApplication runningApplicationsWithBundleIdentifier:@"net.whatsapp.WhatsApp"].firstObject;
        if(!wa)continue;
        if(!app){app=CFBridgingRelease(AXUIElementCreateApplication(wa.processIdentifier));AXUIElementSetMessagingTimeout((__bridge AXUIElementRef)app,1);}
        ui=controls(app);if(matches(ui,phone,d[@"name"])&&composerText(textField(ui[@"ChatBar_ComposerTextView"]))!=nil)break;
    }
    if(!matches(ui,phone,d[@"name"])||!ui[@"ChatBar_ComposerTextView"])return @{@"error":@"Не удалось подтвердить получателя в WhatsApp"};
    id field=textField(ui[@"ChatBar_ComposerTextView"]);NSString *old=composerText(field);
    if(!old){
        NSMutableArray *summary=[NSMutableArray array];
        NSMutableArray *scan=[NSMutableArray arrayWithObject:field];
        for(NSUInteger i=0;i<scan.count && i<30;i++){
            id e=scan[i];id value=attr(e,@"AXValue");id children=attr(e,@"AXChildren");
            [summary addObject:[NSString stringWithFormat:@"%@:%@:%@",attr(e,@"AXRole"),value?NSStringFromClass([value class]):@"nil",attr(e,@"AXNumberOfCharacters")?:@"-"]];
            if([children isKindOfClass:NSArray.class])[scan addObjectsFromArray:children];
        }
        return @{@"error":[@"WhatsApp не показывает текст в поле ввода · " stringByAppendingString:[summary componentsJoinedByString:@", "]]};
    }
    if(old.length&&![old isEqual:body])return @{@"error":@"В этом чате уже есть другой черновик"};
    if(![old isEqual:body] && AXUIElementSetAttributeValue((__bridge AXUIElementRef)field,kAXValueAttribute,(__bridge CFStringRef)body)!=kAXErrorSuccess) {
        NSURLComponents *draft=[NSURLComponents componentsWithString:@"whatsapp://send"];
        draft.queryItems=@[[NSURLQueryItem queryItemWithName:@"phone" value:phone],[NSURLQueryItem queryItemWithName:@"text" value:body]];
        if(![[NSWorkspace sharedWorkspace] openURL:draft.URL])return @{@"error":@"WhatsApp не открыл черновик"};
        for(int i=0;i<10;i++){
            [NSThread sleepForTimeInterval:.2];ui=controls(app);
            if(matches(ui,phone,d[@"name"]) && ui[@"ChatBar_SendButton"])break;
        }
    }
    [NSThread sleepForTimeInterval:.3];ui=controls(app);
    if(!matches(ui,phone,d[@"name"])||!ui[@"ChatBar_ComposerTextView"]||![composerText(textField(ui[@"ChatBar_ComposerTextView"])) isEqual:body]||!ui[@"ChatBar_SendButton"])return @{@"error":@"Текст остался черновиком. Проверьте WhatsApp"};
    AXUIElementPerformAction((__bridge AXUIElementRef)ui[@"ChatBar_SendButton"],kAXPressAction);
    return @{@"attempted":@YES};
}
int main(int argc, const char *argv[]){@autoreleasepool{
    if(argc==2 && (!strcmp(argv[1],"--request-access") || !strcmp(argv[1],"--check-access"))){
        BOOL prompt=!strcmp(argv[1],"--request-access");
        BOOL trusted=AXIsProcessTrustedWithOptions((__bridge CFDictionaryRef)@{
            (__bridge NSString *)kAXTrustedCheckOptionPrompt:@(prompt)
        });
        puts(trusted?"authorized":"permission_required");
        return 0;
    }
    NSData *input=[[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
    NSDictionary *request=[NSJSONSerialization JSONObjectWithData:input options:0 error:NULL];
    NSDictionary *result=sendReply(request);
    [[NSFileHandle fileHandleWithStandardOutput] writeData:[NSJSONSerialization dataWithJSONObject:result options:0 error:NULL]];
}return 0;}
