#include <mutex>
#import <Cocoa/Cocoa.h>
#include <mach-o/dyld.h>
#include <SDL.h>
#include <atomic>
#include <filesystem>
#include <unistd.h>
#include "mac.h"
#include "cpu.h"
#include "host_thread.h"
#include "../setup/setup.h"

namespace fs = std::filesystem;
static NSString* ns(const std::string& s) { return [NSString stringWithUTF8String:s.c_str()]; }

std::string mac_exe_path() {
    char b[4096]; uint32_t n = sizeof b;
    if (_NSGetExecutablePath(b, &n) != 0) return {};
    std::error_code ec; auto p = fs::canonical(b, ec); return ec ? std::string(b) : p.string();
}

static std::string library_dir(NSSearchPathDirectory which) {
    NSArray* a = NSSearchPathForDirectoriesInDomains(which, NSUserDomainMask, YES);
    return a.count ? std::string([a[0] UTF8String]) : std::string();
}

void mac_log_to_file() {
    if (isatty(2) || getenv("OAC_STDERR")) return;
    std::string d = library_dir(NSLibraryDirectory) + "/Logs"; std::error_code ec; fs::create_directories(d, ec);
    freopen((d + "/Order and Chaos.log").c_str(), "w", stderr);
}

static NSInteger ask(const std::string& title, const std::string& text, NSArray<NSString*>* buttons) {
    @autoreleasepool {
        NSAlert* a = [NSAlert new];
        a.messageText = ns(title); a.informativeText = ns(text);
        for (NSString* b in buttons) [a addButtonWithTitle:b];
        [NSApp activateIgnoringOtherApps:YES];
        return [a runModal] - NSAlertFirstButtonReturn;
    }
}

// asks until the file is a good one; empty = the player gave up
static std::string choose(const char* message, std::string (*check)(const std::string&)) {
    for (;;) {
        std::string path;
        @autoreleasepool {
            NSOpenPanel* p = [NSOpenPanel openPanel];
            p.canChooseFiles = YES; p.canChooseDirectories = NO; p.allowsMultipleSelection = NO;
            p.message = ns(message); p.prompt = @"Choose";
            [NSApp activateIgnoringOtherApps:YES];
            if ([p runModal] != NSModalResponseOK) return {};
            path = p.URL.fileSystemRepresentation;
        }
        std::string wrong = check(path);
        if (wrong.empty()) return path;
        if (ask("This file cannot be used", wrong, @[ @"Choose Another", @"Quit" ]) != 0) return {};
    }
}

@interface OacCancel : NSObject { @public std::atomic<bool> pressed; }
- (void)press:(id)sender;
@end
@implementation OacCancel
- (void)press:(id)sender { pressed = true; [(NSButton*)sender setEnabled:NO]; }
@end

static std::string install_with_window(const InstallJob& job) {
    NSWindow* w = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 440, 118) styleMask:NSWindowStyleMaskTitled
                                                backing:NSBackingStoreBuffered defer:NO];
    w.releasedWhenClosed = NO; w.title = ns(kTitle);
    NSTextField* label = [NSTextField labelWithString:@"Preparing the game"];
    label.frame = NSMakeRect(20, 82, 400, 18);
    NSProgressIndicator* bar = [[NSProgressIndicator alloc] initWithFrame:NSMakeRect(20, 54, 400, 20)];
    bar.indeterminate = NO; bar.minValue = 0; bar.maxValue = 1;
    OacCancel* cancel = [OacCancel new];
    NSButton* b = [NSButton buttonWithTitle:@"Cancel" target:cancel action:@selector(press:)];
    b.frame = NSMakeRect(330, 12, 96, 32);
    for (NSView* v in @[ label, bar, b ]) [w.contentView addSubview:v];
    [w center]; [w makeKeyAndOrderFront:nil];

    std::mutex m; std::string what, error; std::atomic<double> done{0}; std::atomic<bool> end{false};
    HostThread t([&] {
        std::string e = install(job, [&](const std::string& s, double d) {
            { std::lock_guard<std::mutex> lk(m); what = s; }
            done = d; return !cancel->pressed.load(); });
        error = e; end = true;
    });
    NSModalSession s = [NSApp beginModalSessionForWindow:w];
    while (!end) {
        @autoreleasepool {
            [NSApp runModalSession:s];
            { std::lock_guard<std::mutex> lk(m); if (!what.empty()) label.stringValue = ns(what); }
            bar.doubleValue = done;
            [NSThread sleepForTimeInterval:0.03];
        }
    }
    [NSApp endModalSession:s];
    t.join(); [w close];
    return error;
}

bool mac_prepare(std::string& root) {
    std::string base = library_dir(NSApplicationSupportDirectory) + "/" + kFolder;
    if (const char* d = getenv("OAC_HOME")) base = d;       // (tests)
    root = base + "/gamedata";
    if (!is_installed(base)) {
        // SDL makes the application object, with its menu: the windows below need it
        if (SDL_Init(SDL_INIT_VIDEO) != 0) logf("SDL_Init: %s", SDL_GetError());
        InstallJob job; job.dir = base;
        for (;;) {
            if (ask(kTitle, "The first time, the game needs your own files of version 4.2.5: the APK and the OBB.\n\nThey are checked and "
                            "copied (2 GB). Afterwards you can delete them.", @[ @"Continue", @"Quit" ]) != 0) return false;
            if ((job.apk = choose("Choose the game's APK (version 4.2.5)", check_apk)).empty()) return false;
            if ((job.obb = choose("Choose the game's OBB (main.42321.com.gameloft.android.ANMP.GloftMMHM.obb)", check_obb)).empty()) return false;
            std::string e = install_with_window(job);
            if (e.empty()) break;
            logf("setup: %s", e.c_str());
            if (ask("The game was not prepared", e, @[ @"Try Again", @"Quit" ]) != 0) return false;
        }
    }
    // the server chosen by who made the package (an update of the application may bring a new one)
    std::error_code ec;
    NSString* s = [[NSBundle mainBundle] pathForResource:@"server" ofType:@"txt"];
    if (s) fs::copy_file(s.fileSystemRepresentation, root + "/server.txt", fs::copy_options::overwrite_existing, ec);
    if (ec) logf("server.txt: %s", ec.message().c_str());
    // the game's icon comes from the player's APK: it is not in the application
    if (SDL_Init(SDL_INIT_VIDEO) == 0)
        if (NSImage* i = [[NSImage alloc] initWithContentsOfFile:ns(base + "/" + kIcon)]) NSApp.applicationIconImage = i;
    return true;
}
