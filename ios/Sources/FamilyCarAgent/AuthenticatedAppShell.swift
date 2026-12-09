import SwiftUI

enum ChatStyle {
    static let background = FCAColors.color(.background)
    static let ink = FCAColors.color(.text)
    static let incoming = FCAColors.color(.incomingBubble)
    static let selected = FCAColors.color(.selection)
    static let secondary = FCAColors.color(.secondaryText)
    static let border = FCAColors.color(.border)
    static let wordmark = "branding/in-app-brand/Family Car Agent Road Logo(1).png"
    static let logo = "branding/app-icon/family-car-agent-logo.png"
}

struct AuthenticatedAppShell: View {
    @ObservedObject var entry: EntryModel
    @StateObject private var chat: ChatModel
    @StateObject private var ads: ChatAdsController
    @ObservedObject private var adConsent = AdConsent.shared
    @Environment(\.scenePhase) private var adScenePhase
    @StateObject private var vehicles: VehiclesModel
    @StateObject private var bookings: BookingModel
    @StateObject private var errors = AppErrorPresentation()
    @State private var keyboardVisible = false
    @State private var navigation = DashboardNavigation()
    @State private var firstVehicleSetup = FirstVehicleSetupState()
    @State private var aiConsentPresentation = AIConsentPresentation()
    init(entry: EntryModel) {
        self.entry = entry
        _chat = StateObject(wrappedValue: ChatModel(gateway: entry))
        _ads = StateObject(wrappedValue: ChatAdsController(
            identity: { [weak entry] in entry?.chatIdentity },
            request: { [weak entry] identity, path, body in
                guard let entry else { throw AuthFailure.stale }
                return try await entry.chatAdsRequest(identity: identity, path: path, body: body)
            }, source: GoogleChatAdSource.shared, consent: { AdConsent.shared.canRequestAds },
            production: (try? AppEnvironment.current()) == .production))
        _vehicles = StateObject(wrappedValue: VehiclesModel(gateway: entry))
        _bookings = StateObject(wrappedValue: BookingModel(gateway: entry))
    }
    var body: some View {
        NavigationStack(path: $navigation.path) {
        ZStack(alignment: .bottom) {
            ZStack {
                ChatScreen(model: chat, ads: ads, userName: entry.me?.name ?? "", retryHistory: retryHistory,
                           openAIConsent: { aiConsentPresentation.open() })
                    .opacity(chat.mode == .chat ? 1 : 0)
                    .allowsHitTesting(chat.mode == .chat)
                    .accessibilityHidden(chat.mode != .chat)
                if chat.mode == .dashboard {
                    DashboardScreen(name: entry.me?.name ?? "", busy: entry.busy, quota:chat.quota, quotaStale:chat.quotaStale, quotaLoading:chat.quotaLoading,
                                    open: { navigation.open($0) }, logout: entry.logout)
                }
            }
            .padding(.bottom, keyboardVisible || !navigation.isRoot ? 0 : 60)
            // Floating control layer; reserve its full height so the composer stays unobscured.
            if !keyboardVisible && navigation.isRoot { AppModeBar(mode: $chat.mode).padding(.horizontal, 44).padding(.bottom, 2) }
        }
        // Paint inside NavigationStack: its system surface can obscure an outer background.
        .background(ChatStyle.background.ignoresSafeArea())
        .toolbar(.hidden, for: .navigationBar)
        .navigationDestination(for: DashboardDestination.self) { destination in
            if destination == .family {
                FamilyScreen(entry: entry, back: { navigation.back() })
            } else if destination == .vehicles {
                VehiclesScreen(model: vehicles, back: { navigation.back() })
                    .alert("זיהוי וחיבור אוטומטי", isPresented: $navigation.vehicleHelpPresented) {
                        Button("הבנתי", role: .cancel) { navigation.vehicleHelpPresented = false }
                    } message: {
                        Text("כדי להגדיר זיהוי וחיבור אוטומטי, בחר רכב מרשימת הרכבים. ניתן להגדיר את האפשרות עבור כל רכב בנפרד.")
                    }
            } else if destination == .history {
                HistoryScreen(entry: entry, back: { navigation.back() })
            } else if destination == .bookingCenter {
                BookingCenterPreview(model: bookings, back: { navigation.back() })
            } else if destination == .settings {
                SettingsScreen(chat:chat, openAIConsent: { aiConsentPresentation.open() }, entry: entry, back: { navigation.back() },
                               openFamily: { navigation.openFromSettings(.family) },
                               openVehicles: { navigation.openFromSettings(.vehicles) }, logout: entry.logout)
            } else {
                DashboardDestinationPlaceholder(destination: destination, back: { navigation.back() })
                    .toolbar(.visible, for: .navigationBar)
            }
        }
        }
        .background(ChatStyle.background.ignoresSafeArea())
        .foregroundStyle(ChatStyle.ink)
        .allowsHitTesting(!errors.isPresented && !invitationVisible && !aiConsentPresentation.isPresented)
        .accessibilityHidden(errors.isPresented || invitationVisible || aiConsentPresentation.isPresented)
        .overlay {
            if invitationVisible {
                FirstVehicleSetupDialog(dismiss: dismissInvitation, configure: configureFirstVehicle)
            }
        }
        .overlay { if errors.isPresented { AppErrorDialog(presentation: errors) } }
        // Stable owner outside the lazy history and all automatic scroll updates.
        .overlay {
            if aiConsentPresentation.isPresented {
                AIConsentDialog(model: chat, decide: decideAIConsent, exit: {
                    aiConsentPresentation.leave()
                    if navigation.isRoot { chat.mode = .dashboard }
                })
            }
        }
        .onChange(of: chat.aiConsent) { _, _ in updateAIConsentPresentation() }
        .onChange(of: chat.consentBusy) { _, _ in updateAIConsentPresentation() }
        .onChange(of: chat.consentError) { _, _ in updateAIConsentPresentation() }
        .onChange(of: chat.historyError) { _, _ in presentHistoryError() }
        .onChange(of: adsActive) { _, _ in synchronizeAds() }
        .onChange(of: adConsent.revision) { _, _ in ads.consentChanged(); synchronizeAds() }
        .onChange(of: chat.mode) { _, _ in
            aiConsentPresentation.leave()
            errors.reset();chat.refreshQuota();if chat.mode == .chat { chat.refreshConsent() }
            updateAIConsentPresentation()
        }
        .task {
            chat.adRequestStarted = { [weak ads] id in ads?.requestStarted(id) }
            chat.adAnswerReady = { [weak ads] id in ads?.answerReady(id) }
            synchronizeAds()
            navigation.synchronize(entry.chatIdentity); chat.enter()
            updateAIConsentPresentation()
            firstVehicleSetup.activate(entry.chatIdentity)
            if firstVehicleSetup.needsCheck(entry.chatIdentity) { vehicles.start() }
        }
        .onChange(of: invitationSnapshot) { _, value in firstVehicleSetup.observe(value) }
        .onChange(of: entry.chatIdentity) { _, identity in
            aiConsentPresentation = AIConsentPresentation()
            ads.leave()
            errors.reset()
            vehicles.stop(); navigation.synchronize(identity); chat.enter()
            bookings.synchronize()
            firstVehicleSetup.activate(identity)
            if firstVehicleSetup.needsCheck(identity) { vehicles.start() }
            synchronizeAds()
        }
        .onChange(of: navigation.path) { previous, path in
            aiConsentPresentation.leave()
            errors.reset()
            if previous.contains(.vehicles) && !path.contains(.vehicles) { vehicles.stop() }
            if !path.contains(.vehicles) { navigation.vehicleHelpPresented = false }
            if navigation.isRoot { chat.refreshQuota() }
            if navigation.isRoot && firstVehicleSetup.needsCheck(entry.chatIdentity) { vehicles.start() }
        }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillChangeFrameNotification)) { notification in
            guard let frame = notification.userInfo?[UIResponder.keyboardFrameEndUserInfoKey] as? CGRect else { return }
            keyboardVisible = frame.minY < UIScreen.main.bounds.height
        }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in keyboardVisible = false }
        .onDisappear { ads.leave(); errors.reset(); vehicles.stop(); chat.synchronize() }
    }

    private func updateAIConsentPresentation() {
        aiConsentPresentation.update(chat.aiConsent, busy: chat.consentBusy, failed: chat.consentError,
                                     offerAutomatically: navigation.isRoot && chat.mode == .chat)
    }

    private func decideAIConsent(_ decision: String) {
        guard !chat.consentBusy, let consent = chat.aiConsent else { return }
        aiConsentPresentation.submit(decision, revision: consent.revision)
        chat.refreshConsent(decision: decision)
    }

    private var adsActive: Bool { chat.mode == .chat && navigation.isRoot && adScenePhase == .active }
    private func synchronizeAds() { if adsActive { ads.enter() } else { ads.leave() } }

    private var invitationSnapshot: FirstVehicleSetupSnapshot {
        FirstVehicleSetupSnapshot(identity: entry.chatIdentity, current: vehicles.current,
            loaded: vehicles.loaded, loading: vehicles.loading, loadError: vehicles.loadError,
            canCreate: vehicles.canCreate, vehicleCount: vehicles.rows.count,
            atRoot: navigation.isRoot, hasVehicleDestination: vehicles.destination != nil,
            blocked: entry.busy || entry.deletionBlocking || entry.deletionBusy ||
                errors.isPresented || keyboardVisible || chat.sending || chat.historyError != nil)
    }
    private var invitationVisible: Bool { firstVehicleSetup.visible(invitationSnapshot) }
    private func dismissInvitation() { firstVehicleSetup.handle(entry.chatIdentity) }
    private func configureFirstVehicle() {
        guard invitationVisible else { return }
        firstVehicleSetup.handle(entry.chatIdentity)
        chat.mode = .dashboard
        navigation.open(.vehicles)
    }

    // Only a read-only history load is integrated. Writes and contextual failures
    // retain their existing retry/uncertainty handling.
    private var historyDialogKind: AppErrorKind? {
        guard let failure = chat.historyError, failure.retryAfter == 0,
              failure.kind == .uncertain || (failure.kind == .unknown && (failure.status ?? 0) >= 500)
        else { return nil }
        // Chat currently erases transport details: never infer offline from uncertainty.
        return AppErrorKind.classify(status: failure.status)
    }
    private func retryHistory() {
        if historyDialogKind != nil { presentHistoryError() }
        else { chat.loadHistory() }
    }
    private func presentHistoryError() {
        guard navigation.isRoot, chat.mode == .chat, let identity = entry.chatIdentity,
              let kind = historyDialogKind else { return }
        errors.present(kind) {
            guard entry.chatIdentity == identity else { return false }
            chat.loadHistory()
            await chat.waitForOperation()
            return entry.chatIdentity == identity && chat.historyLoaded && chat.historyError == nil
        }
    }
}

struct AppModeBar: View {
    @Binding var mode: ChatModel.Mode
    var body: some View {
        HStack(spacing: 0) {
            tab(.chat, title: "צ׳אט", asset: "chat_icon.png", scale: 2.00, offset: -1.1)
            tab(.dashboard, title: "דשבורד", asset: "dashboard_icon.png", scale: 2.01, offset: 1.5)
        }
        .padding(3)
        .modifier(ModeBarGlass())
        .frame(height: 58)
    }
    private func tab(_ value: ChatModel.Mode, title: String, asset: String, scale: CGFloat, offset: CGFloat) -> some View {
        Button { mode = value } label: {
            // Display the entire original PNG, including lettering. Match the previous
            // cropped artwork's pixel scale and center without changing the control layout.
            AppAssetImage(path: "icons/archive/" + asset, monochromeControl: true).frame(width: 34, height: 34)
            .scaleEffect(scale)
            .offset(y: offset)
            .frame(maxWidth: .infinity).frame(height: 50)
            .background(mode == value ? ChatStyle.selected.opacity(0.35) : .clear, in: Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(title)
        .accessibilityAddTraits(mode == value ? .isSelected : [])
    }
}

private struct ModeBarGlass: ViewModifier {
    @Environment(\.colorScheme) private var colorScheme
    @ViewBuilder func body(content: Content) -> some View {
        if colorScheme == .dark {
            content.background(FCAColors.color(.surface), in: Capsule())
                .overlay(Capsule().stroke(FCAColors.color(.border)))
        } else if #available(iOS 26.0, *) {
            content.glassEffect(.regular.interactive(), in: Capsule())
        } else {
            content.background(.ultraThinMaterial, in: Capsule())
        }
    }
}
