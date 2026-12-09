
"""Critical Chat resources and packaging. No credentials, network or device access."""
import hashlib
import pathlib
import struct
import sys

root = pathlib.Path(__file__).resolve().parents[1]
assets = root / 'Sources/FamilyCarAgent/Resources/AppAssets'
paths = [
    'branding/in-app-brand/Family Car Agent Road Logo(1).png',
    'branding/app-icon/family-car-agent-logo.png',
    'icons/archive/chat_icon.png',
    'icons/archive/dashboard_icon.png',
]
for path in paths:
    data = (assets / path).read_bytes()
    assert data[:8] == b'\x89PNG\r\n\x1a\n', path
    assert all(n > 0 for n in struct.unpack('>II', data[16:24])), path
    if len(sys.argv) > 1:
        matches = list(pathlib.Path(sys.argv[1]).rglob(pathlib.Path(path).name))
        assert len(matches) == 1, (path, 'missing or ambiguous packaged asset')
        assert hashlib.sha256(matches[0].read_bytes()).digest() == hashlib.sha256(data).digest(), path

print('PASS: four critical Chat assets' + (' packaged byte-for-byte' if len(sys.argv) > 1 else ' present and valid PNGs'))

# Structural assertions only; visual appearance and accessibility focus still need a device.
shell = (root / 'Sources/FamilyCarAgent/AuthenticatedAppShell.swift').read_text(encoding='utf-8')
bar = shell.split('struct AppModeBar: View {', 1)[1]

assert 'Text(title)' not in bar and '.accessibilityLabel(title)' in bar
assert '.accessibilityAddTraits(mode == value ? .isSelected : [])' in bar
assert 'if !keyboardVisible' in shell and '.opacity(chat.mode == .chat ? 1 : 0)' in shell
assert 'if #available(iOS 26.0, *)' in bar and '.glassEffect(.regular.interactive(), in: Capsule())' in bar
assert '.ultraThinMaterial' in bar
assert 'icons/archive/' in bar and 'frame(width: 34, height: 34)' in bar
assert '.scaleEffect(scale)' in bar and '.offset(y: offset)' in bar
assert '.clipped()' not in bar and '.clipShape' not in bar

# Approved iOS mode bar icon sizing and vertical positioning.
assert 'scale: 2.00, offset: -1.1' in bar
assert 'scale: 2.01, offset: 1.5' in bar

assert 'if colorScheme == .dark {' in bar
assert 'content.background(FCAColors.color(.surface), in: Capsule())' in bar
assert '.overlay(Capsule().stroke(FCAColors.color(.border)))' in bar
assert 'else if #available(iOS 26.0, *)' in bar
assert '.padding(.bottom, keyboardVisible || !navigation.isRoot ? 0 : 60)' in shell

chat = (root / 'Sources/FamilyCarAgent/Chat/ChatScreen.swift').read_text(encoding='utf-8')
assert '.regularMaterial' not in chat and '.mask(alignment: .top)' in chat
assert 'LinearGradient(colors: [.clear, .black]' in chat
assert '.padding(.horizontal, 14).padding(.vertical, 12)' in chat
assert '.frame(maxWidth: 280' in chat

content = (root / 'Sources/FamilyCarAgent/ContentView.swift').read_text(encoding='utf-8')
assert 'if model.restoring || model.screen == .bootstrap' in content
assert 'Family Car Agent · Dev' not in content
assert '.preferredColorScheme(' not in content
assert shell.index('.background(ChatStyle.background.ignoresSafeArea())') < shell.index('.toolbar(.hidden, for: .navigationBar)')

# Source-level policy: Chat inherits the shared root preference.
# Runtime Material/Glass rendering under device Light/Dark is not exercised by this check.
assert '.preferredColorScheme(' not in shell
app = (root / 'Sources/FamilyCarAgent/FamilyCarAgentApp.swift').read_text(encoding='utf-8')
assert '.preferredColorScheme(AppAppearance(storedValue: appearancePreference).colorScheme)' in app

print('PASS: Chat inherits root appearance; background remains inside NavigationStack (static check)')

loading = content.split('private struct BootstrapLoadingView: View {', 1)[1]
assert 'model.me' not in loading and 'SessionManager' not in loading

print('PASS: Chat assets, approved mode bar icon geometry, accessibility, keyboard visibility and OS fallback (not a UI runtime test)')

# Consent copy is shared verbatim across platforms; privacy uses the canonical link.
import re
android_chat = (root.parent / 'android/app/src/main/java/il/fca/companion/ui/ChatScreen.kt').read_text(encoding='utf-8')
ios_notice = re.search(r'static let notice="(.*)"', chat).group(1)
android_notice = re.search(r'private const val AI_CONSENT_NOTICE = "(.*)"', android_chat).group(1)
assert ios_notice == android_notice
assert 'הסוכן החכם נעזר בשירותי OpenAI' in ios_notice
assert 'Text("שימוש בסוכן החכם")' in chat
assert 'Button("לא עכשיו") { decide("declined") }' in chat
assert 'Link("מדיניות הפרטיות", destination:PublicWebsiteDestination.privacy.url)' in chat
assert '.frame(minHeight:44).publicWebsiteLinks()' in chat
print('PASS: identical consent notice, decline action and canonical privacy link')

# The lazy timeline can discard rows after scrollTo; it must not own the modal.
controls = chat.split('struct AIConsentControls: View {', 1)[1].split('struct AIConsentDialog: View {', 1)[0]
assert '.sheet(' not in controls and '@State' not in controls
assert 'AIConsentDialog(' not in chat.split('struct AIConsentControls: View {', 1)[0]
assert '@State private var aiConsentPresentation = AIConsentPresentation()' in shell
assert 'AIConsentDialog(model: chat, decide: decideAIConsent' in shell
assert 'FCAColors.color(.dialog)' in chat and '.buttonStyle(ErrorPrimaryButtonStyle())' in chat
assert '.accessibilityAddTraits(.isModal)' in chat and '.accessibilityAction(.escape, leave)' in chat
assert 'Task.sleep' not in chat.split('struct AIConsentDialog: View {', 1)[1]
print('PASS: consent presentation owned by stable shell, outside lazy history; FCA dialog styling (structural check)')

assert 'בדיקת הסכמה לשימוש בסוכן' not in chat and 'בדיקת הסכמה לשימוש בסוכן' not in android_chat
assert 'ProgressView()' not in controls
assert 'if model.aiConsent?.allowed != true {' in chat
assert 'if(value?.allowed != true)' in android_chat
assert '"ביטול הסכמה"' in chat and '"ביטול הסכמה"' in android_chat
assert 'checked = value?.allowed == true' in android_chat
assert 'onCheckedChange = { opened = true }' in android_chat
android_settings = (root.parent / 'android/app/src/main/java/il/fca/companion/ui/SettingsScreen.kt').read_text(encoding='utf-8')
positions = [android_settings.index('SettingsSection("' + title + '")') for title in ['חשבון','הסוכן החכם','תצוגה']]
assert positions == sorted(positions)
print('PASS: server-backed consent controls, revoke-only active dialog, no duplicate consent loading UI')
