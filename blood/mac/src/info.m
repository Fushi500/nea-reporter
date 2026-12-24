/* Puts Info.plist inside the program, where macOS looks for the reason to show when it asks for
 * Bluetooth. Blood has no way to write that section. Compiling this file as Objective-C also adds
 * the mark Apple's runtime needs before it accepts Blood's selectors. */
__attribute__((used, section("__TEXT,__info_plist"))) static const unsigned char info[] = {
#embed "../Info.plist"
};
