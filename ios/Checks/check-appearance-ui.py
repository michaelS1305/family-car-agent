"""Adaptive presentation and Phase C activation wiring (not device rendering)."""
from pathlib import Path
import re

root = Path(__file__).resolve().parents[1] / 'Sources/FamilyCarAgent'
# Reviewed declarations, including multiple components in one file. Review styling
# before updating this inventory, even when the number of files stays the same.
reviewed = {
    'Ads/ChatNativeAdCard.swift': 'ChatNativeAdCard',
    'AppAsset.swift': 'AppAssetImage FCAWordmarkBlend',
    'AuthenticatedAppShell.swift': 'AppModeBar AuthenticatedAppShell ModeBarGlass',
    'Booking/BookingCenterPreview.swift': 'BookingCenterPreview',
    'Booking/BookingForms.swift': 'BookingCapsuleStyle BookingForms',
    'Chat/ChatScreen.swift': 'AIConsentControls AIConsentDialog ChatScreen ChatWaitingDots',
    'ContentView.swift': 'BootstrapLoadingView ContentView',
    'Dashboard/DashboardScreen.swift': 'DashboardDestinationPlaceholder DashboardScreen DashboardWheel',
    'Dashboard/FirstVehicleSetupDialog.swift': 'FirstVehicleSetupDialog',
    'EntryLegalDocument.swift': 'PublicWebsiteLinks',
    'EntryScreens.swift': 'AppleProviderButton EntryBackHeader EntryImage IntroScreen LoginScreen OnboardingPlaceholder',
    'Errors/AppErrorDialog.swift': 'AppErrorDialog ErrorPrimaryButtonStyle',
    'Family/FamilyScreen.swift': 'FamilyScreen FamilyShareSheet',
    'FamilyNameScreen.swift': 'FamilyNameScreen',
    'History/HistoryScreen.swift': 'HistoryCard HistoryScreen',
    'OnboardingScreens.swift': 'OnboardingAction OnboardingField OnboardingStepsScreen OnboardingSuccessScreen',
    'Settings/SettingsScreen.swift': 'SettingsCard SettingsDeletionNotice SettingsRowIcon SettingsScreen',
    'Vehicles/AddVehicleScreen.swift': 'AddVehicleScreen',
    'Vehicles/LicensePlateField.swift': 'LicensePlateField PlateInput PlateSupportLink',
    'Vehicles/VehicleConnectionSetupView.swift': 'VehicleConnectionSetupView',
    'Vehicles/VehicleDetailsScreen.swift': 'MaintenanceActionStyle VehicleDetailsEditor VehicleDetailsScreen',
    'Vehicles/VehiclesScreen.swift': 'VehiclesAppearance VehiclesHeader VehiclesScreen',
    'VerifiedAddressPreview.swift': 'CandidateMap ReadOnlyMap VerifiedAddressPreview',
}
sources = {p: p.read_text(encoding='utf-8') for p in root.rglob('*.swift')}
component = re.compile(
    r'\b(?:struct|class|enum|extension)\s+(\w+)[^:{\n]*\s*:\s*'
    r'(?:(?:[\w.]+)\s*,\s*)*(?:SwiftUI\.)?(?:View|UIViewRepresentable|UIViewControllerRepresentable|ViewModifier|ButtonStyle)\b'
)
views = {}
for path, source in sources.items():
    name = path.relative_to(root).as_posix()
    found = sorted(component.findall(source))
    if re.search(r':\s*(?:View|UIViewRepresentable|ViewModifier|ButtonStyle)\b', source):
        assert found, (name, 'unrecognized view declaration')
    if found:
        assert found == reviewed.get(name, '').split(), (name, 'review appearance', found, reviewed.get(name))
        views[name] = source
assert views.keys() == reviewed.keys(), reviewed.keys() - views.keys()

# System inherits the device preference. Both explicit choices propagate from the root.
appearance = sources[root / 'Appearance/AppAppearance.swift']
for mode, scheme in [('system', 'nil'), ('light', '.light'), ('dark', '.dark')]:
    assert f'case .{mode}: return {scheme}' in appearance, mode

card = views['Ads/ChatNativeAdCard.swift']
assert r'@Environment(\.colorScheme) private var colorScheme' in card
update = card.split('func updateUIView(', 1)[1].split('func sizeThatFits(', 1)[0]
style = 'view.overrideUserInterfaceStyle = colorScheme == .dark ? .dark : .light'
border = 'view.layer.borderColor = UIColor(ChatStyle.border).resolvedColor(with: view.traitCollection).cgColor'
assert style in update and border in update
assert update.index(style) < update.index(border)
assert card.count('overrideUserInterfaceStyle') == 1
for binding in ('view.backgroundColor = UIColor(FCAColors.color(.surface))',
                'view.labels.forEach { $0.textColor = UIColor(ChatStyle.ink) }',
                'view.cta.backgroundColor = UIColor(ChatStyle.selected)',
                'view.cta.setTitleColor(UIColor(ChatStyle.ink), for: .normal)'):
    assert binding in update, binding

plate = views['Vehicles/LicensePlateField.swift']
assert 'UITextField()' in plate and '.stroke(ChatStyle.border)' in plate
assert '.foregroundStyle(FCAColors.color(.error))' in plate
# UIKit text and placeholder inherit the effective traits, including System changes.
assert 'overrideUserInterfaceStyle' not in plate
assert not re.search(r'\.(?:textColor|backgroundColor|attributedPlaceholder|tintColor)\s*=', plate)
assert not re.search(r'\.(?:foregroundColor|foregroundStyle|background|tint)\(\s*(?:Color)?\.(white|black)\b', plate)

# Public URL failures use a native alert, inheriting the root appearance.
assert '.alert("לא ניתן לפתוח את הקישור"' in views['EntryLegalDocument.swift']
assert '.preferredColorScheme' not in views['EntryLegalDocument.swift']
for name, text in views.items():
    assert not re.search(r'Color\(\s*(?:red|white):', text), name
    assert not re.search(r'\.background\(\s*(?:Color\.)?white\b', text), name
    assert '.colorInvert(' not in text and '.renderingMode(.template)' not in text, name

shell = views['AuthenticatedAppShell.swift']
for alias, role in [('background','background'),('ink','text'),('incoming','incomingBubble'),
                    ('selected','selection'),('secondary','secondaryText'),('border','border')]:
    assert f'static let {alias} = FCAColors.color(.{role})' in shell
for text in views.values():
    assert '.background(ChatStyle.ink' not in text, 'Text token used as action surface'

chat = views['Chat/ChatScreen.swift']
for role in ['outgoingText', 'incomingText', 'outgoingBubble', 'input']:
    assert f'FCAColors.color(.{role})' in chat
assert 'LinearGradient(colors: [.clear, .black]' in chat and 'Color.black' in chat, 'Keep alpha mask opaque'
wheel = views['Dashboard/DashboardScreen.swift']
assert r'@Environment(\.colorScheme)' in wheel and 'dark: colorScheme == .dark' in wheel
for role in ['wheelSurface', 'wheelBase', 'wheelHighlight', 'wheelLine']:
    assert f'paint(.{role})' in wheel
booking = views['Booking/BookingCenterPreview.swift']
for role in ['calendarSelection','onCalendarSelection','calendarIndicator','sheet','shadow','scrim']:
    assert f'FCAColors.color(.{role})' in booking
for name in ['Booking/BookingForms.swift', 'Errors/AppErrorDialog.swift', 'Vehicles/AddVehicleScreen.swift']:
    assert 'FCAColors.color(.primaryAction)' in views[name]
    assert 'FCAColors.color(.onPrimaryAction)' in views[name]
assert 'FCAColors.color(.dialog)' in views['Errors/AppErrorDialog.swift']
settings = views['Settings/SettingsScreen.swift']
assert 'FCAColors.appearanceAccent(dark: colorScheme == .dark)' in settings
assert '.background(SettingsPalette.card,' in settings and 'FCAColors.color(.settingsCard)' in settings
app = (root / 'FamilyCarAgentApp.swift').read_text(encoding='utf-8')
for source in [app, settings]:
    assert '@AppStorage(AppAppearance.storageKey) private var appearancePreference = AppAppearance.system.rawValue' in source
    assert 'AppAppearance(storedValue: appearancePreference)' in source
    assert '.id(' not in source, 'Appearance must not reset root or Settings identity'
assert 'ForEach(AppAppearance.allCases, id:' in settings
assert 'Button { appearancePreference = mode.rawValue }' in settings
assert '.accessibilityAddTraits(appearance == mode ? .isSelected : [])' in settings
assert '.accessibilityLabel(mode.title)' in settings and '.frame(minHeight: 44)' in settings
assert '.accessibilityElement(children: .contain)' in settings
assert 'title == "בהיר"' not in settings
assert '.preferredColorScheme(AppAppearance(storedValue: appearancePreference).colorScheme)' in app
assert app.count('ContentView()') == 1 and '@UIApplicationDelegateAdaptor(VehicleSyncAppDelegate.self)' in app
asset = views['AppAsset.swift']
assert 'path == FCABranding.lightWordmark' in asset
assert 'FCABranding.wordmark(dark: colorScheme == .dark) : path' in asset
assert 'content.blendMode(colorScheme == .dark ? .normal : .multiply)' in asset
for name, text in views.items():
    if 'AppAssetImage(path: ChatStyle.wordmark)' in text:
        assert '.modifier(FCAWordmarkBlend())' in text, name
entry = views['EntryScreens.swift']
assert 'style: colorScheme == .dark ? .white : .black' in entry
assert '.id(colorScheme)' in entry and 'button.addTarget(context.coordinator' in entry
assert 'context.environment.colorScheme == .dark ? .dark : .light' in views['VerifiedAddressPreview.swift']

# Only the root sets a presentation preference. Sheets/forms/dialogs inherit it.
assert [p.name for p, text in sources.items() if '.preferredColorScheme(' in text] == ['FamilyCarAgentApp.swift']
assert not any('UIUserInterfaceStyle' in p.read_text(encoding='utf-8') for p in (root.parents[1] / 'Config').glob('*.plist'))
assert '@StateObject private var model = EntryModel()' in views['ContentView.swift']
assert 'NavigationStack(path: $navigation.path)' in shell
assert '.presentationDetents([peek, .large], selection: $detent)' in booking
assert '.presentationDragIndicator(.visible)' in booking

# Explicit monochrome control opt-in, never a global image recolor.
assert 'var monochromeControl = false' in asset
assert '.renderingMode(monochromeControl && colorScheme == .dark ? .template : .original)' in asset
for text in views.values():
    for line in text.splitlines():
        if 'monochromeControl: true' in line:
            assert not any(x in line for x in ['wordmark', 'branding/', 'category.asset', 'VehicleCategory.illustration', 'bluetooth_icon']), line
for file in ['Booking/BookingForms.swift', 'History/HistoryScreen.swift']:
    assert '.scrollContentBackground(colorScheme == .dark ? .hidden : .automatic)' in views[file]
    assert '.listRowBackground(colorScheme == .dark ? FCAColors.color(.surface) : nil)' in views[file]

invitation = views["Dashboard/FirstVehicleSetupDialog.swift"]
for role in ["dialog", "text", "selection", "border"]:
    assert f"FCAColors.color(.{role})" in invitation
assert "ErrorPrimaryButtonStyle()" in invitation
print(f'PASS: {len(views)} reviewed view files, root appearance and adaptive component wiring (static)')
