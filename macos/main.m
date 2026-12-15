/* hgnull native macOS Cocoa / WKWebView application shell.
 * Zero Electron, zero unsolicited egress (strict loopback-only WKContentRuleList +
 * navigation policy), pure monochrome window chrome, and managed local
 * `hgnull dashboard` lifecycle. */

#import <Cocoa/Cocoa.h>
#import <CommonCrypto/CommonDigest.h>
#import <Security/Security.h>
#import <WebKit/WebKit.h>
#import <arpa/inet.h>
#import <errno.h>
#import <fcntl.h>
#import <netinet/in.h>
#import <libproc.h>
#import <signal.h>
#import <sys/socket.h>
#import <sys/stat.h>
#import <unistd.h>

static NSString *const kHgnullContentRuleId = @"hgnull-loopback-only-wall-v4";

static BOOL hgnullIsLoopbackHost(NSString *host) {
  if (!host || host.length == 0) return NO;
  NSString *lower = host.lowercaseString;
  return [lower isEqualToString:@"127.0.0.1"] ||
         [lower isEqualToString:@"localhost"] ||
         [lower isEqualToString:@"::1"] ||
         [lower isEqualToString:@"[::1]"];
}

static BOOL hgnullIsLoopbackURL(NSURL *url) {
  return [url.scheme.lowercaseString isEqualToString:@"http"] &&
         !url.user && !url.password && hgnullIsLoopbackHost(url.host);
}

static BOOL hgnullIsDashboardURL(NSURL *url, uint16_t port) {
  return port && hgnullIsLoopbackURL(url) && [url.host isEqualToString:@"127.0.0.1"] &&
         url.port.integerValue == port;
}

static BOOL hgnullIsSafeExternalURL(NSURL *url) {
  if (!url) return NO;
  NSString *scheme = url.scheme.lowercaseString;
  if (![scheme isEqualToString:@"http"] && ![scheme isEqualToString:@"https"]) {
    return NO;
  }
  return url.host.length > 0 && !url.user && !url.password && !hgnullIsLoopbackHost(url.host);
}

static NSString *hgnullLoopbackRuleListJsonForPort(uint16_t port) {
  // Match exact loopback port for the owned dashboard server only so subresources
  // and WebSockets cannot target unrelated services on other localhost ports.
  return [NSString stringWithFormat:
          @"["
           "{\"trigger\":{\"url-filter\":\".*\"},\"action\":{\"type\":\"block\"}},"
           "{\"trigger\":{\"url-filter\":\"^http://127[.]0[.]0[.]1:%u/\"},"
           "\"action\":{\"type\":\"ignore-previous-rules\"}},"
           "{\"trigger\":{\"url-filter\":\"^ws://127[.]0[.]0[.]1:%u/\"},"
           "\"action\":{\"type\":\"ignore-previous-rules\"}},"
           "{\"trigger\":{\"url-filter\":\"^blob:http://127[.]0[.]0[.]1:%u/\"},"
           "\"action\":{\"type\":\"ignore-previous-rules\"}},"
           "{\"trigger\":{\"url-filter\":\"^data:\",\"resource-type\":[\"image\",\"font\",\"media\"]},"
           "\"action\":{\"type\":\"ignore-previous-rules\"}}"
           "]",
          (unsigned)port, (unsigned)port, (unsigned)port];
}

static BOOL hgnullIsDarkAppearance(NSAppearance *appearance) {
  NSAppearance *effective = appearance ?: NSApp.effectiveAppearance;
  NSAppearanceName match = [effective bestMatchFromAppearancesWithNames:@[
    NSAppearanceNameDarkAqua,
    NSAppearanceNameAqua,
  ]];
  return [match isEqualToString:NSAppearanceNameDarkAqua];
}

static NSColor *hgnullGroundColor(NSAppearance *appearance) {
  return hgnullIsDarkAppearance(appearance)
             ? [NSColor colorWithSRGBRed:0.0 green:0.0 blue:0.0 alpha:1.0]
             : [NSColor colorWithSRGBRed:1.0 green:1.0 blue:1.0 alpha:1.0];
}

static NSString *hgnullHome(NSDictionary<NSString *, NSString *> *env) {
  NSString *path = [env[@"HGNULL_HOME"] stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
  if (!path.length) path = [NSHomeDirectory() stringByAppendingPathComponent:@".hgnull"];
  return path.stringByExpandingTildeInPath.stringByStandardizingPath;
}

static BOOL hgnullNamedProfile(NSString *home) {
  return [home.stringByDeletingLastPathComponent.lastPathComponent isEqualToString:@"profiles"];
}

static NSString *hgnullResolveLockDir(NSString *home) {
  NSString *root = hgnullNamedProfile(home) ? home.stringByDeletingLastPathComponent.stringByDeletingLastPathComponent : home;
  return [root stringByAppendingPathComponent:@"run"];
}

static BOOL hgnullValidSecret(NSString *value) {
  // 64 bytes encoded as unpadded base64url.
  if (![value isKindOfClass:NSString.class] || value.length != 86) return NO;
  NSCharacterSet *valid = [NSCharacterSet characterSetWithCharactersInString:
                           @"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"];
  return [value rangeOfCharacterFromSet:valid.invertedSet].location == NSNotFound;
}

static NSURL *hgnullLaunchURL(NSString *ticket, uint16_t port, NSDictionary<NSString *, NSString *> *env) {
  if (!port || !hgnullValidSecret(ticket)) return nil;
  NSMutableString *url = [NSMutableString stringWithFormat:@"http://127.0.0.1:%u/webapp/launch#ticket=%@", port, ticket];
  if ([env[@"HGNULL_DESKTOP_PAGE"] isEqualToString:@"models"]) [url appendString:@"&page=models"];
  NSString *home = hgnullHome(env);
  if (hgnullNamedProfile(home)) {
    NSCharacterSet *safe = NSCharacterSet.alphanumericCharacterSet;
    NSString *profile = [home.lastPathComponent stringByAddingPercentEncodingWithAllowedCharacters:safe];
    [url appendFormat:@"&query=%%3Fprofile%%3D%@", [profile stringByAddingPercentEncodingWithAllowedCharacters:safe]];
  }
  return [NSURL URLWithString:url];
}

static NSURL *hgnullReadinessURL(NSData *data, NSDictionary<NSString *, NSString *> *env) {
  if (!data.length || data.length > 4096) return nil;
  id payload = [NSJSONSerialization JSONObjectWithData:data options:0 error:NULL];
  if (![payload isKindOfClass:NSDictionary.class] || ![payload[@"url"] isKindOfClass:NSString.class] ||
      ![payload[@"port"] isKindOfClass:NSNumber.class]) return nil;
  NSInteger port = [payload[@"port"] integerValue];
  NSURL *url = [NSURL URLWithString:payload[@"url"]];
  if (port < 1 || port > UINT16_MAX || !hgnullIsDashboardURL(url, (uint16_t)port) || url.query) return nil;
  // A listener configured for sign-in never mints a private launch ticket.
  if ([url.path isEqualToString:@"/login"] && !url.fragment) return url;
  if (![url.path isEqualToString:@"/webapp/launch"] || ![url.fragment hasPrefix:@"ticket="]) return nil;
  return hgnullLaunchURL([url.fragment substringFromIndex:@"ticket=".length], (uint16_t)port, env);
}

static NSData *hgnullPrivateFile(int directory, NSString *name) {
  int fd = openat(directory, name.fileSystemRepresentation, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
  if (fd < 0) return nil;
  struct stat st;
  NSData *data = nil;
  if (!fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_uid == geteuid() &&
      (st.st_mode & 0777) == 0600 && st.st_size > 0 && st.st_size <= 65536) {
    NSMutableData *buffer = [NSMutableData dataWithLength:(NSUInteger)st.st_size];
    if (read(fd, buffer.mutableBytes, buffer.length) == st.st_size) data = buffer;
  }
  close(fd);
  return data;
}

static BOOL hgnullMatchesOwner(NSDictionary *record, NSString *role, NSData *tokenData) {
  if (![record[@"role"] isEqual:role] || ![record[@"pid"] isKindOfClass:NSNumber.class] ||
      ![record[@"port"] isKindOfClass:NSNumber.class]) return NO;
  NSInteger port = [record[@"port"] integerValue];
  pid_t pid = [record[@"pid"] intValue];
  if (pid <= 0 || port <= 0 || port > UINT16_MAX) return NO;
  struct proc_bsdinfo info;
  if (proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, sizeof(info)) != sizeof(info) ||
      info.pbi_uid != geteuid()) return NO;
  NSNumber *created = record[@"createTime"];
  double started = info.pbi_start_tvsec + info.pbi_start_tvusec / 1000000.0;
  if ([created isKindOfClass:NSNumber.class] && fabs(created.doubleValue - started) > 0.1) return NO;
  unsigned char digest[CC_SHA256_DIGEST_LENGTH];
  CC_SHA256(tokenData.bytes, (CC_LONG)tokenData.length, digest);
  NSMutableString *fingerprint = [NSMutableString string];
  for (int i = 0; i < 8; ++i) [fingerprint appendFormat:@"%02x", digest[i]];
  return [record[@"tokenFingerprint"] isEqual:fingerprint];
}

// Use one direct loopback connection for the probe and ticket request. Nothing
// here follows redirects, consults a proxy, or uses shared credential storage.
static NSString *hgnullRequestTicket(int fd, uint16_t port, NSString *token) {
  int on = 1;
  struct timeval timeout = { .tv_sec = 2 };
  if (setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &on, sizeof(on)) ||
      setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) ||
      setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout))) return nil;
  struct sockaddr_in address = { .sin_len = sizeof(address), .sin_family = AF_INET,
                                 .sin_port = htons(port), .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
  if (connect(fd, (struct sockaddr *)&address, sizeof(address))) return nil;
  NSString *request = [NSString stringWithFormat:
    @"POST /api/webapp/window-ticket HTTP/1.1\r\nHost: 127.0.0.1:%u\r\n"
     "X-Hgnull-Session-Token: %@\r\nContent-Length: 0\r\nConnection: close\r\n\r\n", port, token];
  NSData *bytes = [request dataUsingEncoding:NSASCIIStringEncoding];
  if (send(fd, bytes.bytes, bytes.length, 0) != (ssize_t)bytes.length) return nil;
  NSMutableData *response = [NSMutableData data];
  char buffer[2048];
  while (response.length < 16384) {
    ssize_t count = recv(fd, buffer, sizeof(buffer), 0);
    if (count < 0) return nil;
    if (count == 0) break;
    [response appendBytes:buffer length:(NSUInteger)count];
  }
  if (response.length < 13 || response.length >= 16384 || memcmp(response.bytes, "HTTP/1.1 200 ", 13)) return nil;
  NSRange separator = [response rangeOfData:[@"\r\n\r\n" dataUsingEncoding:NSASCIIStringEncoding]
                                    options:0 range:NSMakeRange(0, response.length)];
  if (separator.location == NSNotFound) return nil;
  NSUInteger offset = NSMaxRange(separator);
  NSData *body = [response subdataWithRange:NSMakeRange(offset, response.length - offset)];
  id payload = [NSJSONSerialization JSONObjectWithData:body options:0 error:NULL];
  return [payload isKindOfClass:NSDictionary.class] ? payload[@"ticket"] : nil;
}

static NSURL *hgnullProbeRole(int directory, NSString *role, NSDictionary<NSString *, NSString *> *env) {
  NSString *name = [@"host-" stringByAppendingString:role];
  NSData *recordData = hgnullPrivateFile(directory, [name stringByAppendingString:@".json"]);
  if (!recordData) return nil;
  id record = [NSJSONSerialization JSONObjectWithData:recordData options:0 error:NULL];
  if (![record isKindOfClass:NSDictionary.class]) return nil;
  NSData *data = hgnullPrivateFile(directory, [name stringByAppendingString:@".token"]);
  if (!data) return nil;
  NSString *raw = [[NSString alloc] initWithData:data encoding:NSASCIIStringEncoding];
  NSString *token = [raw stringByTrimmingCharactersInSet:NSCharacterSet.newlineCharacterSet];
  if (!hgnullValidSecret(token) || !hgnullMatchesOwner(record, role, [token dataUsingEncoding:NSASCIIStringEncoding])) return nil;
  uint16_t port = [record[@"port"] unsignedShortValue];
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  if (fd < 0) return nil;
  NSString *ticket = hgnullRequestTicket(fd, port, token);
  close(fd);
  return hgnullLaunchURL(ticket, port, env);
}

static NSURL *hgnullProbeDashboard(NSDictionary<NSString *, NSString *> *env) {
  NSString *path = hgnullResolveLockDir(hgnullHome(env));
  int directory = open(path.fileSystemRepresentation, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
  if (directory < 0) return nil;
  struct stat st;
  NSURL *url = nil;
  if (!fstat(directory, &st) && st.st_uid == geteuid() && (st.st_mode & 0777) == 0700) {
    url = hgnullProbeRole(directory, @"serve", env) ?: hgnullProbeRole(directory, @"desktop-serve", env);
  }
  close(directory);
  return url;
}

static BOOL hgnullRunSelfTest(void) {
  if (!hgnullIsLoopbackURL([NSURL URLWithString:@"http://127.0.0.1:9119/"])) return NO;
  if (!hgnullIsLoopbackURL([NSURL URLWithString:@"http://localhost:9119/models"])) return NO;
  if (!hgnullIsLoopbackURL([NSURL URLWithString:@"http://[::1]:9119/"])) return NO;
  if (hgnullIsLoopbackURL([NSURL URLWithString:@"https://example.invalid/update"])) return NO;
  if (hgnullIsLoopbackURL([NSURL URLWithString:@"https://127.evil.com/exfil"])) return NO;
  if (hgnullIsLoopbackURL([NSURL URLWithString:@"http://169.254.169.254/latest/meta-data/"])) return NO;
  if (!hgnullIsSafeExternalURL([NSURL URLWithString:@"https://example.invalid/"])) return NO;
  if (hgnullIsSafeExternalURL([NSURL URLWithString:@"file:///etc/passwd"])) return NO;
  if (hgnullIsSafeExternalURL([NSURL URLWithString:@"javascript:alert(1)"])) return NO;
  NSString *ruleJson = hgnullLoopbackRuleListJsonForPort(9119);
  if ([ruleJson containsString:@"[0-9]+"]) return NO;
  if (![ruleJson containsString:@"127[.]0[.]0[.]1:9119/"]) return NO;
  NSData *jsonData = [ruleJson dataUsingEncoding:NSUTF8StringEncoding];
  NSError *err = nil;
  id parsed = [NSJSONSerialization JSONObjectWithData:jsonData options:0 error:&err];
  if (err != nil || ![parsed isKindOfClass:[NSArray class]]) return NO;
  if (hgnullIsLoopbackURL([NSURL URLWithString:@"data:text/plain,document"])) return NO;
  if (hgnullIsDashboardURL([NSURL URLWithString:@"http://127.0.0.1:9119/"], 8123)) return NO;
  if (hgnullIsDashboardURL([NSURL URLWithString:@"http://localhost:9119/"], 9119)) return NO;
  NSString *fixture = [@"_" stringByPaddingToLength:86 withString:@"a" startingAtIndex:0];
  NSDictionary *env = @{@"HGNULL_HOME": @"/app/profiles/first", @"HGNULL_DESKTOP_PAGE": @"models"};
  if (![hgnullResolveLockDir(hgnullHome(env)) isEqualToString:@"/app/run"]) return NO;
  NSURL *launch = hgnullLaunchURL(fixture, 9119, @{@"HGNULL_HOME": @"/app"});
  NSData *ready = [NSJSONSerialization dataWithJSONObject:@{@"port": @9119, @"url": launch.absoluteString}
                                                options:0 error:NULL];
  NSURL *destination = hgnullReadinessURL(ready, env);
  if (![destination.fragment hasSuffix:@"&page=models&query=%3Fprofile%3Dfirst"]) return NO;
  NSData *login = [NSJSONSerialization dataWithJSONObject:@{@"port": @9119, @"url": @"http://127.0.0.1:9119/login"}
                                                options:0 error:NULL];
  if (![hgnullReadinessURL(login, env).path isEqualToString:@"/login"]) return NO;
  if (hgnullReadinessURL([NSData data], env) || hgnullLaunchURL(@"short", 9119, env)) return NO;
  uint8_t rnd[64];
  if (SecRandomCopyBytes(kSecRandomDefault, sizeof(rnd), rnd) != errSecSuccess) return NO;
  return YES;
}

@interface HgnullAppDelegate : NSObject <NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, WKDownloadDelegate>
@property (nonatomic, strong) NSWindow *window;
@property (nonatomic, strong) NSTextField *errorLabel;
@property (nonatomic, strong) WKWebView *webView;
@property (nonatomic, strong) NSTask *serverTask;
@property (nonatomic, strong) NSURL *initialURL;
@property (nonatomic, assign) uint16_t serverPort;
@property (nonatomic, assign) BOOL ruleListReady;
@property (nonatomic, assign) BOOL shuttingDown;
@property (nonatomic, assign) BOOL dashboardClosed;
@property (nonatomic, strong) dispatch_source_t sigtermSource;
@property (nonatomic, strong) dispatch_source_t sigintSource;
@end

@implementation HgnullAppDelegate

- (void)setupMenus {
  NSMenu *mainMenu = [[NSMenu alloc] init];

  // App menu
  NSMenuItem *appItem = [[NSMenuItem alloc] init];
  NSMenu *appMenu = [[NSMenu alloc] initWithTitle:@"hgnull"];
  [appMenu addItemWithTitle:@"About hgnull" action:@selector(orderFrontStandardAboutPanel:) keyEquivalent:@""];
  [appMenu addItem:[NSMenuItem separatorItem]];
  [appMenu addItemWithTitle:@"Hide hgnull" action:@selector(hide:) keyEquivalent:@"h"];
  NSMenuItem *hideOthers = [appMenu addItemWithTitle:@"Hide Others"
                                              action:@selector(hideOtherApplications:)
                                       keyEquivalent:@"h"];
  hideOthers.keyEquivalentModifierMask = NSEventModifierFlagOption | NSEventModifierFlagCommand;
  [appMenu addItemWithTitle:@"Show All" action:@selector(unhideAllApplications:) keyEquivalent:@""];
  [appMenu addItem:[NSMenuItem separatorItem]];
  [appMenu addItemWithTitle:@"Quit hgnull" action:@selector(terminate:) keyEquivalent:@"q"];
  appItem.submenu = appMenu;
  [mainMenu addItem:appItem];

  // Edit menu
  NSMenuItem *editItem = [[NSMenuItem alloc] init];
  NSMenu *editMenu = [[NSMenu alloc] initWithTitle:@"Edit"];
  [editMenu addItemWithTitle:@"Undo" action:@selector(undo:) keyEquivalent:@"z"];
  NSMenuItem *redo = [editMenu addItemWithTitle:@"Redo" action:@selector(redo:) keyEquivalent:@"z"];
  redo.keyEquivalentModifierMask = NSEventModifierFlagShift | NSEventModifierFlagCommand;
  [editMenu addItem:[NSMenuItem separatorItem]];
  [editMenu addItemWithTitle:@"Cut" action:@selector(cut:) keyEquivalent:@"x"];
  [editMenu addItemWithTitle:@"Copy" action:@selector(copy:) keyEquivalent:@"c"];
  [editMenu addItemWithTitle:@"Paste" action:@selector(paste:) keyEquivalent:@"v"];
  [editMenu addItemWithTitle:@"Select All" action:@selector(selectAll:) keyEquivalent:@"a"];
  editItem.submenu = editMenu;
  [mainMenu addItem:editItem];

  // View menu
  NSMenuItem *viewItem = [[NSMenuItem alloc] init];
  NSMenu *viewMenu = [[NSMenu alloc] initWithTitle:@"View"];
  NSMenuItem *reload = [[NSMenuItem alloc] initWithTitle:@"Reload" action:@selector(reloadWebView:) keyEquivalent:@"r"];
  reload.target = self;
  [viewMenu addItem:reload];
  [viewMenu addItem:[NSMenuItem separatorItem]];
  NSMenuItem *zoomReset = [[NSMenuItem alloc] initWithTitle:@"Actual Size" action:@selector(resetZoom:) keyEquivalent:@"0"];
  zoomReset.target = self;
  [viewMenu addItem:zoomReset];
  NSMenuItem *zoomPlus = [[NSMenuItem alloc] initWithTitle:@"Zoom In" action:@selector(zoomIn:) keyEquivalent:@"+"];
  zoomPlus.target = self;
  [viewMenu addItem:zoomPlus];
  NSMenuItem *zoomMinus = [[NSMenuItem alloc] initWithTitle:@"Zoom Out" action:@selector(zoomOut:) keyEquivalent:@"-"];
  zoomMinus.target = self;
  [viewMenu addItem:zoomMinus];
  [viewMenu addItem:[NSMenuItem separatorItem]];
  [viewMenu addItemWithTitle:@"Enter Full Screen" action:@selector(toggleFullScreen:) keyEquivalent:@"f"];
  viewItem.submenu = viewMenu;
  [mainMenu addItem:viewItem];

  // Window menu
  NSMenuItem *windowItem = [[NSMenuItem alloc] init];
  NSMenu *windowMenu = [[NSMenu alloc] initWithTitle:@"Window"];
  [windowMenu addItemWithTitle:@"Minimize" action:@selector(performMiniaturize:) keyEquivalent:@"m"];
  [windowMenu addItemWithTitle:@"Zoom" action:@selector(performZoom:) keyEquivalent:@""];
  [windowMenu addItem:[NSMenuItem separatorItem]];
  NSMenuItem *close = [windowMenu addItemWithTitle:@"Close Window" action:@selector(closeWindow:) keyEquivalent:@"w"];
  close.target = self;
  windowItem.submenu = windowMenu;
  [mainMenu addItem:windowItem];
  NSApp.windowsMenu = windowMenu;

  NSApp.mainMenu = mainMenu;
}

- (void)reloadWebView:(id)sender {
  (void)sender;
  if (!self.ruleListReady) return;
  if (self.serverPort > 0) {
    NSURL *current = self.webView.URL;
    if (hgnullIsDashboardURL(current, self.serverPort)) {
      [self.webView reload];
    } else {
      NSURL *url = [NSURL URLWithString:[NSString stringWithFormat:@"http://127.0.0.1:%u/", self.serverPort]];
      [self.webView loadRequest:[NSURLRequest requestWithURL:url]];
    }
  }
}

- (void)zoomIn:(id)sender {
  (void)sender;
  self.webView.pageZoom = MIN(2.0, self.webView.pageZoom + 0.1);
}

- (void)zoomOut:(id)sender {
  (void)sender;
  self.webView.pageZoom = MAX(0.6, self.webView.pageZoom - 0.1);
}

- (void)resetZoom:(id)sender {
  (void)sender;
  self.webView.pageZoom = 1.0;
}

- (void)applyWindowAppearance {
  if (!self.window) return;
  NSColor *ground = hgnullGroundColor(self.window.effectiveAppearance);
  self.window.backgroundColor = ground;
  self.errorLabel.textColor = hgnullIsDarkAppearance(self.window.effectiveAppearance) ? NSColor.whiteColor : NSColor.blackColor;
  self.window.hasShadow = NO;
  self.window.contentView.wantsLayer = YES;
  self.window.contentView.layer.backgroundColor = ground.CGColor;
  if (@available(macOS 14.0, *)) {
    if (self.webView) {
      self.webView.underPageBackgroundColor = ground;
    }
  }
}

- (void)observeValueForKeyPath:(NSString *)keyPath
                      ofObject:(id)object
                        change:(NSDictionary<NSKeyValueChangeKey, id> *)change
                       context:(void *)context {
  (void)object;
  (void)change;
  (void)context;
  if ([keyPath isEqualToString:@"effectiveAppearance"]) {
    dispatch_async(dispatch_get_main_queue(), ^{
      [self applyWindowAppearance];
    });
  }
}

- (void)installContentRuleList:(WKContentRuleList *)ruleList forURL:(NSURL *)url port:(uint16_t)port {
  [self.webView.configuration.userContentController removeAllContentRuleLists];
  [self.webView.configuration.userContentController addContentRuleList:ruleList];
  self.serverPort = port;
  self.ruleListReady = YES;
  [self.webView loadRequest:[NSURLRequest requestWithURL:url]];
}

- (NSString *)windowFramePath {
  return [hgnullHome(NSProcessInfo.processInfo.environment) stringByAppendingPathComponent:@"desktop-window"];
}

- (void)setupWindow {
  NSRect frame = NSMakeRect(0, 0, 1340, 880);
  NSWindowStyleMask style = NSWindowStyleMaskTitled |
                            NSWindowStyleMaskClosable |
                            NSWindowStyleMaskMiniaturizable |
                            NSWindowStyleMaskResizable |
                            NSWindowStyleMaskFullSizeContentView;
  self.window = [[NSWindow alloc] initWithContentRect:frame
                                            styleMask:style
                                              backing:NSBackingStoreBuffered
                                                defer:NO];
  self.window.title = @"hgnull";
  self.window.titleVisibility = NSWindowTitleHidden;
  self.window.titlebarAppearsTransparent = YES;
  self.window.hasShadow = NO;
  self.window.releasedWhenClosed = NO;
  self.window.minSize = NSMakeSize(720, 520);
  self.window.collectionBehavior = NSWindowCollectionBehaviorFullScreenPrimary;
  self.window.delegate = self;
  self.window.restorable = NO;
  NSString *frameString = [NSString stringWithContentsOfFile:self.windowFramePath encoding:NSUTF8StringEncoding error:NULL];
  if (frameString.length) [self.window setFrameFromString:frameString];
  else [self.window center];
  [self applyWindowAppearance];
  [self.window addObserver:self forKeyPath:@"effectiveAppearance" options:NSKeyValueObservingOptionNew context:NULL];
  [self.window makeKeyAndOrderFront:nil];
  [NSApp activate];
  [self.window displayIfNeeded];
}

- (void)setupWebView {
  WKWebViewConfiguration *config = [[WKWebViewConfiguration alloc] init];
  config.websiteDataStore = [WKWebsiteDataStore nonPersistentDataStore];
  config.preferences.elementFullscreenEnabled = YES;

  WKUserContentController *ucc = config.userContentController;
  [ucc addScriptMessageHandler:self name:@"hgnullWindowDrag"];

  NSString *chromeScriptSrc =
      @"(function(){"
       "document.documentElement.dataset.hgnullMacosApp='1';"
       "var s=document.createElement('style');"
       "s.textContent="
       "'html[data-hgnull-macos-app=\"1\"] body{padding-top:28px !important;box-sizing:border-box !important;}'"
       "+'html[data-hgnull-macos-app=\"1\"] #root{height:calc(100dvh - 28px) !important;max-height:calc(100dvh - 28px) !important;}'"
       "+'html[data-hgnull-macos-app=\"1\"] #root > div[data-layout-variant]{height:calc(100dvh - 28px) !important;max-height:calc(100dvh - 28px) !important;}'"
       "+'html[data-hgnull-macos-app=\"1\"] #app-sidebar{top:28px !important;height:calc(100dvh - 28px) !important;max-height:calc(100dvh - 28px) !important;}'"
       "+'html,body{overscroll-behavior:none;}';"
       "(document.head||document.documentElement).appendChild(s);"
       "document.addEventListener('mousedown',function(e){"
       "  if(e.button!==0)return;"
       "  var el=e.target;"
       "  if(!el||!(el instanceof Element))return;"
       "  if(el.closest('button,a,input,textarea,select,[role=\"button\"],[role=\"radio\"],[contenteditable=\"true\"],[data-no-drag]'))return;"
       "  if(e.clientY<=36||el.closest('[data-slot=\"sidebar-header\"],[data-slot=\"page-header\"]')){"
       "    try{window.webkit.messageHandlers.hgnullWindowDrag.postMessage('start');}catch(_){}"
       "  }"
       "},{passive:true});"
       "})();";
  WKUserScript *chromeScript = [[WKUserScript alloc] initWithSource:chromeScriptSrc
                                                      injectionTime:WKUserScriptInjectionTimeAtDocumentStart
                                                   forMainFrameOnly:YES];
  [ucc addUserScript:chromeScript];

  self.webView = [[WKWebView alloc] initWithFrame:self.window.contentView.bounds configuration:config];
  self.webView.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
  self.webView.navigationDelegate = self;
  self.webView.UIDelegate = self;
  [self.webView setValue:@NO forKey:@"drawsBackground"];
  if (@available(macOS 14.0, *)) {
    self.webView.underPageBackgroundColor = hgnullGroundColor(self.window.effectiveAppearance);
  }
  [self.window.contentView addSubview:self.webView];
}

- (void)maybeLoadServerURL {
  if (self.shuttingDown || !self.initialURL) return;
  NSURL *url = self.initialURL;
  self.initialURL = nil;
  uint16_t port = url.port.unsignedShortValue;
  if (port == 0 || !hgnullIsDashboardURL(url, port)) {
    self.ruleListReady = NO;
    [self renderErrorPage:@"Invalid dashboard address"
                   detail:@"The local server returned a non-loopback or portless address."];
    return;
  }

  // Cache-first fail-closed content rule list pinned to this exact server port.
  NSString *ruleId = [NSString stringWithFormat:@"%@-p%u", kHgnullContentRuleId, (unsigned)port];
  NSString *ruleJson = hgnullLoopbackRuleListJsonForPort(port);
  __weak typeof(self) weakSelf = self;
  WKContentRuleListStore *ruleStore = [WKContentRuleListStore defaultStore];
  [ruleStore lookUpContentRuleListForIdentifier:ruleId
                              completionHandler:^(WKContentRuleList *cachedList, NSError *lookupErr) {
                                (void)lookupErr;
                                if (cachedList) {
                                  dispatch_async(dispatch_get_main_queue(), ^{
                                    typeof(self) strongSelf = weakSelf;
                                    if (!strongSelf || strongSelf.shuttingDown) return;
                                    [strongSelf installContentRuleList:cachedList forURL:url port:port];
                                  });
                                  return;
                                }
                                [ruleStore compileContentRuleListForIdentifier:ruleId
                                                        encodedContentRuleList:ruleJson
                                                             completionHandler:^(WKContentRuleList *compiledList, NSError *compileErr) {
                                                               dispatch_async(dispatch_get_main_queue(), ^{
                                                                 typeof(self) strongSelf = weakSelf;
                                                                 if (!strongSelf || strongSelf.shuttingDown) return;
                                                                 if (compiledList && !compileErr) {
                                                                   [strongSelf installContentRuleList:compiledList forURL:url port:port];
                                                                 } else {
                                                                   strongSelf.ruleListReady = NO;
                                                                   [strongSelf renderErrorPage:@"Loopback security rule list failed"
                                                                                        detail:@"Unable to apply the local content policy. Reopen the app to try again."];
                                                                 }
                                                               });
                                                             }];
                              }];
}

- (void)renderErrorPage:(NSString *)title detail:(NSString *)detail {
  // This path must also work if WebKit refused to install the content rules.
  [self.webView stopLoading];
  self.webView.hidden = YES;
  if (!self.errorLabel) {
    self.errorLabel = [NSTextField wrappingLabelWithString:@""];
    self.errorLabel.font = [NSFont systemFontOfSize:15 weight:NSFontWeightMedium];
    self.errorLabel.alignment = NSTextAlignmentCenter;
    self.errorLabel.translatesAutoresizingMaskIntoConstraints = NO;
    NSView *view = self.window.contentView;
    [view addSubview:self.errorLabel];
    [NSLayoutConstraint activateConstraints:@[
      [self.errorLabel.centerXAnchor constraintEqualToAnchor:view.centerXAnchor],
      [self.errorLabel.centerYAnchor constraintEqualToAnchor:view.centerYAnchor],
      [self.errorLabel.widthAnchor constraintEqualToConstant:480],
    ]];
  }
  self.errorLabel.stringValue = [NSString stringWithFormat:@"%@\n\n%@", title, detail];
  [self applyWindowAppearance];
}

- (void)launchDashboard:(NSDictionary<NSString *, NSString *> *)env {
  // Launch and claim ownership on the main queue so Quit cannot race them.
  NSTask *task = [[NSTask alloc] init];
  task.executableURL = [NSBundle.mainBundle.bundleURL URLByAppendingPathComponent:@"Contents/Helpers/hgnull"];
  task.arguments = @[@"dashboard", @"--no-open", @"--isolated", @"--port", @"0", @"--skip-build"];
  NSString *cwd = env[@"HGNULL_DESKTOP_CWD"];
  task.currentDirectoryURL = [NSURL fileURLWithPath:cwd.length ? cwd : NSHomeDirectory() isDirectory:YES];
  task.environment = env;
  NSPipe *ready = [NSPipe pipe];
  task.standardOutput = ready;
  task.standardError = NSFileHandle.fileHandleWithNullDevice;
  task.standardInput = NSFileHandle.fileHandleWithNullDevice;

  __weak typeof(self) weakSelf = self;
  task.terminationHandler = ^(NSTask *ended) {
    dispatch_async(dispatch_get_main_queue(), ^{
      typeof(self) owner = weakSelf;
      if (owner.serverTask != ended) return;
      owner.serverTask = nil;
      if (owner.shuttingDown) {
        [NSApp replyToApplicationShouldTerminate:YES];
        return;
      }
      owner.initialURL = nil;
      owner.serverPort = 0;
      [owner renderErrorPage:@"Dashboard stopped" detail:@"Reopen the app to start a new session."];
    });
  };
  if (![task launchAndReturnError:NULL]) {
    [self renderErrorPage:@"Cannot start the dashboard"
                   detail:@"Check the working directory and run just install in the source checkout."];
    return;
  }
  self.serverTask = task;

  dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
    NSFileHandle *reader = ready.fileHandleForReading;
    NSMutableData *data = [NSMutableData data];
    char chunk[1024];
    while (data.length < 4096) {
      ssize_t n = read(reader.fileDescriptor, chunk, sizeof(chunk));
      if (n < 0 && errno == EINTR) continue;
      if (n <= 0) break;
      char *newline = memchr(chunk, '\n', (size_t)n);
      [data appendBytes:chunk length:newline ? (NSUInteger)(newline - chunk) : (NSUInteger)n];
      if (newline) break;
    }
    [reader closeFile];
    NSURL *url = hgnullReadinessURL(data, env);
    dispatch_async(dispatch_get_main_queue(), ^{
      typeof(self) owner = weakSelf;
      if (!owner || owner.shuttingDown || owner.serverTask != task) return;
      if (url) {
        owner.initialURL = url;
        [owner maybeLoadServerURL];
      } else {
        [owner renderErrorPage:@"Cannot open the dashboard" detail:@"The local server did not return a launch link."];
      }
    });
  });
}

- (void)startLocalServer {
  NSMutableDictionary<NSString *, NSString *> *env = [NSProcessInfo.processInfo.environment mutableCopy];
  env[@"HGNULL_HOME"] = hgnullHome(env);
  env[@"HGNULL_DESKTOP_APP"] = @"1";
  env[@"HGNULL_PARENT_PID"] = [NSString stringWithFormat:@"%d", getpid()];
  [env removeObjectsForKeys:@[@"HGNULL_READY_FD", @"HGNULL_DESKTOP_READY_FILE", @"HGNULL_LAUNCH_URL_FILE",
                              @"HGNULL_PARENT_NONCE", @"HGNULL_PARENT_START_MARKER", @"HGNULL_DASHBOARD_SESSION_TOKEN",
                              @"HGNULL_SERVE_HEADLESS", @"BASH_ENV", @"ENV", @"PYTHONHOME", @"PYTHONPATH"]];
  for (NSString *name in env.allKeys) {
    if ([name hasPrefix:@"HERMES_"]) [env removeObjectForKey:name];
  }

  dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
    NSURL *existing = hgnullProbeDashboard(env);
    dispatch_async(dispatch_get_main_queue(), ^{
      if (self.shuttingDown) return;
      if (existing) {
        self.initialURL = existing;
        [self maybeLoadServerURL];
      } else {
        [self launchDashboard:env];
      }
    });
  });
}

- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
  (void)sender;
  if (self.shuttingDown) return self.serverTask ? NSTerminateLater : NSTerminateNow;
  self.shuttingDown = YES;
  [self.webView stopLoading];
  NSTask *task = self.serverTask;
  if (!task.isRunning) return NSTerminateNow;
  [task terminate];
  // Allow the server to flush and unlink its runtime files. Keep the main
  // queue responsive until the task's termination handler replies to AppKit.
  dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 6 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
    if (self.serverTask == task && task.isRunning) kill(task.processIdentifier, SIGKILL);
  });
  return NSTerminateLater;
}

#pragma mark - WKScriptMessageHandler

- (void)userContentController:(WKUserContentController *)userContentController
      didReceiveScriptMessage:(WKScriptMessage *)message {
  (void)userContentController;
  if (self.ruleListReady && message.frameInfo.isMainFrame && hgnullIsDashboardURL(message.frameInfo.request.URL, self.serverPort) && [message.name isEqualToString:@"hgnullWindowDrag"]) {
    NSEvent *event = NSApp.currentEvent;
    if (event.type == NSEventTypeLeftMouseDown && self.window) {
      [self.window performWindowDragWithEvent:event];
    }
  }
}

#pragma mark - WKNavigationDelegate

- (void)webView:(WKWebView *)webView
    decidePolicyForNavigationAction:(WKNavigationAction *)navigationAction
                    decisionHandler:(void (^)(WKNavigationActionPolicy))decisionHandler {
  (void)webView;
  NSURL *url = navigationAction.request.URL;
  NSString *scheme = url.scheme.lowercaseString;
  if (!self.ruleListReady) {
    decisionHandler(WKNavigationActionPolicyCancel);
    return;
  }
  if ([scheme isEqualToString:@"blob"] && navigationAction.shouldPerformDownload &&
      hgnullIsDashboardURL([NSURL URLWithString:[url.absoluteString substringFromIndex:5]], self.serverPort)) {
    decisionHandler(WKNavigationActionPolicyDownload);
    return;
  }
  if (hgnullIsDashboardURL(url, self.serverPort)) {
    if (navigationAction.shouldPerformDownload) {
      decisionHandler(WKNavigationActionPolicyDownload);
      return;
    }
    decisionHandler(WKNavigationActionPolicyAllow);
    return;
  }
  if (navigationAction.navigationType == WKNavigationTypeLinkActivated && hgnullIsSafeExternalURL(url)) {
    [[NSWorkspace sharedWorkspace] openURL:url];
  }
  decisionHandler(WKNavigationActionPolicyCancel);
}

- (void)webView:(WKWebView *)webView
    decidePolicyForNavigationResponse:(WKNavigationResponse *)navigationResponse
                      decisionHandler:(void (^)(WKNavigationResponsePolicy))decisionHandler {
  (void)webView;
  if (!self.ruleListReady || !hgnullIsDashboardURL(navigationResponse.response.URL, self.serverPort)) {
    decisionHandler(WKNavigationResponsePolicyCancel);
    return;
  }
  if (!navigationResponse.canShowMIMEType) {
    decisionHandler(WKNavigationResponsePolicyDownload);
    return;
  }
  decisionHandler(WKNavigationResponsePolicyAllow);
}

- (void)webView:(WKWebView *)webView navigationAction:(WKNavigationAction *)navigationAction didBecomeDownload:(WKDownload *)download {
  (void)webView;
  (void)navigationAction;
  download.delegate = self;
}

- (void)webView:(WKWebView *)webView navigationResponse:(WKNavigationResponse *)navigationResponse didBecomeDownload:(WKDownload *)download {
  (void)webView;
  (void)navigationResponse;
  download.delegate = self;
}

#pragma mark - WKDownloadDelegate

- (void)download:(WKDownload *)download
    willPerformHTTPRedirection:(NSHTTPURLResponse *)response
                    newRequest:(NSURLRequest *)request
               decisionHandler:(void (^)(WKDownloadRedirectPolicy))decisionHandler {
  (void)download;
  (void)response;
  if (self.ruleListReady && hgnullIsDashboardURL(request.URL, self.serverPort)) {
    decisionHandler(WKDownloadRedirectPolicyAllow);
  } else {
    decisionHandler(WKDownloadRedirectPolicyCancel);
  }
}

- (void)download:(WKDownload *)download
    decideDestinationUsingResponse:(NSURLResponse *)response
                 suggestedFilename:(NSString *)suggestedFilename
                 completionHandler:(void (^)(NSURL *_Nullable destination))completionHandler {
  (void)download;
  (void)response;
  NSSavePanel *panel = [NSSavePanel savePanel];
  panel.nameFieldStringValue = suggestedFilename.length > 0 ? suggestedFilename : @"download";
  [panel beginSheetModalForWindow:self.window
                completionHandler:^(NSModalResponse result) {
                  completionHandler(result == NSModalResponseOK ? panel.URL : nil);
                }];
}

#pragma mark - WKUIDelegate

- (WKWebView *)webView:(WKWebView *)webView
    createWebViewWithConfiguration:(WKWebViewConfiguration *)configuration
               forNavigationAction:(WKNavigationAction *)navigationAction
                    windowFeatures:(WKWindowFeatures *)windowFeatures {
  (void)configuration;
  (void)windowFeatures;
  NSURL *url = navigationAction.request.URL;
  if (self.ruleListReady && hgnullIsDashboardURL(url, self.serverPort)) {
    [webView loadRequest:navigationAction.request];
  } else if (self.ruleListReady && navigationAction.navigationType == WKNavigationTypeLinkActivated && hgnullIsSafeExternalURL(url)) {
    [[NSWorkspace sharedWorkspace] openURL:url];
  }
  return nil;
}

- (void)webView:(WKWebView *)webView
    runOpenPanelWithParameters:(WKOpenPanelParameters *)parameters
              initiatedByFrame:(WKFrameInfo *)frame
             completionHandler:(void (^)(NSArray<NSURL *> *_Nullable URLs))completionHandler {
  (void)webView;
  (void)frame;
  NSOpenPanel *panel = [NSOpenPanel openPanel];
  panel.allowsMultipleSelection = parameters.allowsMultipleSelection;
  panel.canChooseDirectories = parameters.allowsDirectories;
  panel.canChooseFiles = YES;
  [panel beginSheetModalForWindow:self.window
                completionHandler:^(NSModalResponse response) {
                  completionHandler(response == NSModalResponseOK ? panel.URLs : nil);
                }];
}

- (void)webView:(WKWebView *)webView
    runJavaScriptAlertPanelWithMessage:(NSString *)message
                      initiatedByFrame:(WKFrameInfo *)frame
                     completionHandler:(void (^)(void))completionHandler {
  (void)webView;
  (void)frame;
  NSAlert *alert = [[NSAlert alloc] init];
  alert.messageText = @"Message";
  alert.informativeText = message ?: @"";
  [alert addButtonWithTitle:@"OK"];
  [alert beginSheetModalForWindow:self.window completionHandler:^(__unused NSModalResponse r) {
    completionHandler();
  }];
}

- (void)webView:(WKWebView *)webView
    runJavaScriptConfirmPanelWithMessage:(NSString *)message
                        initiatedByFrame:(WKFrameInfo *)frame
                       completionHandler:(void (^)(BOOL result))completionHandler {
  (void)webView;
  (void)frame;
  NSAlert *alert = [[NSAlert alloc] init];
  alert.messageText = @"Confirm";
  alert.informativeText = message ?: @"";
  [alert addButtonWithTitle:@"OK"];
  [alert addButtonWithTitle:@"Cancel"];
  [alert beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse r) {
    completionHandler(r == NSAlertFirstButtonReturn);
  }];
}

#pragma mark - NSApplicationDelegate

- (void)installSignalTerminationHandlers {
  __weak typeof(self) weakSelf = self;
  signal(SIGTERM, SIG_IGN);
  signal(SIGINT, SIG_IGN);

  dispatch_source_t termSrc = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, dispatch_get_main_queue());
  if (termSrc) {
    dispatch_source_set_event_handler(termSrc, ^{
      (void)weakSelf;
      [NSApp terminate:nil];
    });
    dispatch_resume(termSrc);
    self.sigtermSource = termSrc;
  }

  dispatch_source_t intSrc = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGINT, 0, dispatch_get_main_queue());
  if (intSrc) {
    dispatch_source_set_event_handler(intSrc, ^{
      (void)weakSelf;
      [NSApp terminate:nil];
    });
    dispatch_resume(intSrc);
    self.sigintSource = intSrc;
  }
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
  (void)notification;
  [self installSignalTerminationHandlers];
  [self setupWindow];
  [self startLocalServer];
  [self setupMenus];
  // Let AppKit present the window and start the dashboard before WebKit's
  // synchronous initialization. Navigation still waits for the content rules.
  dispatch_async(dispatch_get_main_queue(), ^{
    if (!self.shuttingDown && !self.errorLabel) [self setupWebView];
  });
}

- (void)closeWindow:(id)sender {
  // The key window can be nil during launch or while the app is inactive.
  // Give an active auxiliary window (e.g. About) its normal close behavior.
  NSWindow *target = NSApp.keyWindow ?: self.window;
  [target performClose:sender];
}

- (BOOL)windowShouldClose:(NSWindow *)window {
  if (window != self.window || self.shuttingDown) return YES;
  // Keep the live page, its permissions and the same server for a warm reopen.
  self.dashboardClosed = YES;
  [window orderOut:nil];
  [NSApp hide:nil];
  return NO;
}

- (void)showDashboard {
  if (self.shuttingDown || !self.window) return;
  self.dashboardClosed = NO;
  if (self.window.miniaturized) [self.window deminiaturize:nil];
  [self.window makeKeyAndOrderFront:nil];
}

- (void)applicationDidBecomeActive:(NSNotification *)notification {
  (void)notification;
  // Activation by another app doesn't necessarily send a reopen Apple event.
  if (self.dashboardClosed) [self showDashboard];
}

- (BOOL)applicationShouldHandleReopen:(NSApplication *)sender hasVisibleWindows:(BOOL)flag {
  (void)sender;
  if (!flag || self.dashboardClosed || !self.window.visible || self.window.miniaturized) [self showDashboard];
  return YES;
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)sender {
  (void)sender;
  return NO;
}

- (void)applicationWillTerminate:(NSNotification *)notification {
  (void)notification;
  if (self.window) {
    @try {
      [self.window removeObserver:self forKeyPath:@"effectiveAppearance"];
    } @catch (__unused NSException *e) {}
  }
  [self.window.stringWithSavedFrame writeToFile:self.windowFramePath atomically:YES encoding:NSUTF8StringEncoding error:NULL];
}

@end

int main(int argc, const char *argv[]) {
  @autoreleasepool {
    for (int i = 1; i < argc; i++) {
      if (strcmp(argv[i], "--self-test") == 0) {
        BOOL ok = hgnullRunSelfTest();
        printf("hgnull-app self-test: %s\n", ok ? "PASS" : "FAIL");
        return ok ? 0 : 1;
      }
    }
    NSApplication *app = [NSApplication sharedApplication];
    [app setActivationPolicy:NSApplicationActivationPolicyRegular];
    HgnullAppDelegate *delegate = [[HgnullAppDelegate alloc] init];
    app.delegate = delegate;
    [app run];
  }
  return 0;
}
