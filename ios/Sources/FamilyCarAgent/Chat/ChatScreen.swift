import SwiftUI
import Network

private struct ChatWaitingDots: View {
    let animated: Bool
    @State private var start = Date()

    var body: some View {
        Text("...").hidden().overlay {
            if animated {
                TimelineView(.animation) { frame in
                    HStack(spacing: 0) {
                        ForEach(0..<3, id: \.self) { index in
                            let time = frame.date.timeIntervalSince(start) - Double(index) * 0.2
                            let pulse = 0.5 - 0.5 * cos(time * 2 * .pi / 1.5)
                            Text(".")
                                .scaleEffect(CGFloat(0.85 + 0.30 * pulse), anchor: UnitPoint(x: 0.5, y: 0.75))
                                .opacity(0.3 + 0.7 * pulse)
                        }
                    }
                }
            } else {
                Text("...")
            }
        }.accessibilityElement(children: .ignore)
        .accessibilityLabel("ממתין לתשובת הסוכן")
    }
}

private struct ChatBottomPreference: PreferenceKey {
    static let defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = nextValue() }
}

struct ChatScreen: View {
    @ObservedObject var model: ChatModel
    @ObservedObject var ads: ChatAdsController
    let userName: String
    let retryHistory: () -> Void
    let openAIConsent: () -> Void
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var visible = false
    @State private var seenReply: UUID?
    private var animateChat: Bool { visible && scenePhase == .active && !reduceMotion }
    @State private var copied = false
    @State private var monitor: NWPathMonitor?
    @State private var olderAnchor: String?
    @State private var scroll = ChatScrollPolicy()
    @State private var bottomY: CGFloat = 0
    @State private var dragging = false
    @FocusState private var composing: Bool
    private var keys: [String] { model.messages.map(\.id) + model.proposals.map { $0.id.uuidString + ":" + $0.state } + (model.sending ? ["waiting"] : []) }
    var body: some View {
        VStack(spacing: 0) {
            GeometryReader { viewport in
                ScrollViewReader { reader in
                    ScrollView {
                        LazyVStack(spacing: 18) {
                            // Keep the first message below the unchanged wordmark at rest,
                            // while the viewport itself extends behind the top safe area.
                            Color.clear.frame(height: 100 + viewport.safeAreaInsets.top)
                            if model.mode == .chat { AIConsentControls(model:model,open:openAIConsent) }
                            if model.historyLoading { ProgressView().accessibilityLabel("טוען שיחה") }
                            if model.historyError != nil {
                                Text("לא ניתן לטעון את השיחה כרגע").font(.footnote)
                                Button("נסה שוב", action: retryHistory)
                            }
                            if model.nextCursor != nil {
                                ProgressView().id(model.nextCursor).onAppear { olderAnchor=model.messages.first?.id;model.loadOlder() }
                            }
                            ForEach(ChatTimeline.rows(model.messages, proposals: model.proposals)) { message in
                                if !message.content.isEmpty {
                                    bubble(message).id(message.id)
                                        .onAppear { if message.role == .assistant { ads.answerDisplayed(message.requestID) } }
                                        .onChange(of: ads.revision) { _, _ in
                                            if message.role == .assistant { ads.answerDisplayed(message.requestID) }
                                        }
                                }
                                if message.role == .assistant {
                                    ForEach(model.proposals.filter { $0.origin_request_id == message.requestID }) { proposal in proposalCard(proposal) }
                                    if let visible = ads.visible, visible.anchor == message.requestID,
                                       let resource = visible.resource as? GoogleChatAdResource {
                                        ChatNativeAdCard(resource: resource)
                                            .frame(maxWidth: 520).frame(maxWidth: .infinity)
                                    }
                                }
                            }
                            if model.sending && model.pending?.record.decision == nil {
                                HStack { Spacer(); ChatWaitingDots(animated: animateChat).padding(.horizontal, 16).padding(.vertical, 10)
                                    .background(ChatStyle.incoming, in: RoundedRectangle(cornerRadius: 18)) }
                                    .accessibilityLabel("ממתין לתשובת הסוכן")
                            }
                            Color.clear.frame(height: 1).id("chat-bottom")
                                .background(GeometryReader { geometry in
                                    Color.clear.preference(key: ChatBottomPreference.self,
                                                           value: geometry.frame(in: .named("chat-scroll")).maxY)
                                })
                        }.padding(.horizontal, 16).padding(.bottom, 8)
                    }
                    .coordinateSpace(name: "chat-scroll")
                    .scrollDismissesKeyboard(.interactively)
                    .simultaneousGesture(DragGesture().onChanged { value in
                        dragging = true
                        if value.translation.height > 0 { scroll.userScrolled(distance: 49) }
                        else { scroll.userScrolled(distance: Double(bottomY - viewport.size.height - viewport.safeAreaInsets.top)) }
                    }.onEnded { _ in
                        dragging = false
                        scroll.userScrolled(distance: Double(bottomY - viewport.size.height - viewport.safeAreaInsets.top))
                    })
                    .onPreferenceChange(ChatBottomPreference.self) { value in
                        bottomY = value
                        if dragging { scroll.userScrolled(distance: Double(value - viewport.size.height - viewport.safeAreaInsets.top)) }
                    }
                    .onChange(of: keys) { _, next in
                        if let anchor=olderAnchor, !model.historyLoading { reader.scrollTo(anchor,anchor:.top);olderAnchor=nil }
                        if scroll.update(next, ready: model.historyLoaded) { reader.scrollTo("chat-bottom", anchor: .bottom) }
                    }
                    .onChange(of: model.historyLoaded) { _, ready in
                        if scroll.update(keys, ready: ready) { reader.scrollTo("chat-bottom", anchor: .bottom) }
                    }
                    .onChange(of: model.scrollRequest) { _, _ in
                        scroll.sent(); reader.scrollTo("chat-bottom", anchor: .bottom)
                    }
                    .onChange(of: viewport.size.height) { _, _ in
                        if scroll.following { reader.scrollTo("chat-bottom", anchor: .bottom) }
                    }
                    .onChange(of: model.contextRevision) { _, _ in scroll = ChatScrollPolicy(); composing = false }
                    // Fade only the scrolling pixels, never paint a tinted header surface.
                    .mask(alignment: .top) {
                        VStack(spacing: 0) {
                            LinearGradient(colors: [.clear, .black], startPoint: .top, endPoint: .bottom)
                                .frame(height: 105 + viewport.safeAreaInsets.top)
                            Color.black
                        }
                    }
                    .padding(.top, -viewport.safeAreaInsets.top)
                }
                .overlay(alignment: .top) {
                        AppAssetImage(path: ChatStyle.wordmark)
                            .frame(maxWidth: 255).frame(height: 85).scaleEffect(0.9).modifier(FCAWordmarkBlend())
                            .frame(maxWidth: .infinity)
                            .allowsHitTesting(false).accessibilityHidden(true)
                }
            }
            if model.showSuggestions {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(ChatModel.suggestions, id: \.self) { text in
                        Button { model.draft = text } label: {
                            HStack(spacing: 5) {
                                Text("›").font(.system(size: 22))
                                Text(text).font(.system(size: 14))
                            }.frame(maxWidth: .infinity, alignment: .leading).frame(minHeight: 43)
                                .padding(.horizontal, 12)
                                .background(FCAColors.color(.surface).opacity(0.7), in: RoundedRectangle(cornerRadius: 16))
                                .overlay(RoundedRectangle(cornerRadius: 16).stroke(ChatStyle.border, lineWidth: 1))
                        }.buttonStyle(.plain)
                    }
                }.padding(.trailing, 80).padding(.leading, 16).padding(.bottom, 24)
            }
            if let error = model.error {
                VStack(spacing: 4) {
                    Text(error.kind == .auth ? "לא ניתן לאמת את ההתחברות כרגע" : "לא ניתן להשלים את הבקשה כרגע")
                        .font(.footnote).multilineTextAlignment(.center)
                    if error.retryable && model.pending != nil {
                        TimelineView(.periodic(from: .now, by: 1)) { context in
                            Button("נסה שוב") { model.retry() }.disabled(!model.canRetry(at: context.date))
                        }
                    }
                }.padding(6)
            }
            if let hint=model.quota?.hint { Text(hint).font(.footnote).foregroundStyle(ChatStyle.secondary).accessibilityAddTraits(.updatesFrequently) }
            HStack(spacing: 10) {
                TextField("", text: $model.draft, prompt: Text("איך אפשר לעזור..").foregroundColor(ChatStyle.secondary))
                    .font(.system(size: 15)).multilineTextAlignment(.trailing)
                    .environment(\.layoutDirection, .leftToRight)
                    .focused($composing).submitLabel(.send).onSubmit { model.send() }
                    .padding(.horizontal, 16).frame(height: 52)
                    .background(FCAColors.color(.input), in: Capsule()).overlay(Capsule().stroke(ChatStyle.border, lineWidth: 1))
                    .accessibilityLabel("הודעה לסוכן")
                Button { model.send() } label: {
                    Image(systemName: "arrow.up.circle").font(.system(size: 28, weight: .semibold))
                        .frame(width: 48, height: 48).background(ChatStyle.selected, in: Circle())
                }.buttonStyle(.plain).disabled(!model.canSend).opacity(model.canSend ? 1 : 0.45).accessibilityLabel("שלח הודעה")
            }.padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 6)
        }
        .onAppear {
            seenReply = model.lastLiveReply
            visible = true
            model.enter()
            let path=NWPathMonitor();monitor=path
            path.pathUpdateHandler={ [weak model] state in
                if state.status == .satisfied { Task { @MainActor [weak model] in model?.connected() } }
            }
            path.start(queue:DispatchQueue(label:"fca.chat.connectivity"))
        }
        .onChange(of: model.lastLiveReply) { _, id in seenReply = id }
        .onDisappear { visible = false; model.background();monitor?.cancel();monitor=nil }
        .onChange(of:scenePhase) { _,phase in if phase == .active { model.enter() } else { model.background() } }
        .overlay(alignment: .top) {
            if copied {
                Text("הועתק").font(.caption).foregroundStyle(ChatStyle.ink).padding(8)
                    .background(FCAColors.color(.surface), in: Capsule())
                    .overlay(Capsule().stroke(ChatStyle.border, lineWidth: 1))
                    .allowsHitTesting(false)
            }
        }
    }
    private func proposalCard(_ proposal: ChatProposal) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(proposal.presentation.title).font(.headline)
            ForEach(Array(proposal.presentation.lines.enumerated()), id: \.offset) { _, line in
                Text(line).font(.body).fixedSize(horizontal: false, vertical: true)
            }
            if model.pending?.record.decision?.proposal_id == proposal.id && model.sending {
                ProgressView("מעבד את הבקשה")
            } else if proposal.canDecide {
                // Vertical actions remain readable at narrow widths and large text sizes.
                Button { model.decide(proposal, approve: true) } label: {
                    Text("אישור").foregroundStyle(FCAColors.color(.onPrimaryAction))
                        .frame(maxWidth: .infinity, minHeight: 44)
                }.buttonStyle(.borderedProminent).tint(FCAColors.color(.primaryAction))
                Button { model.decide(proposal, approve: false) } label: {
                    Text("ביטול").frame(maxWidth: .infinity, minHeight: 44)
                }.buttonStyle(.bordered).tint(FCAColors.color(.secondaryAction))
            } else {
                Text(["completed":proposal.presentation.completion_text ?? "הפעולה הושלמה", "cancelled":"ההצעה בוטלה", "expired":"תוקף ההצעה פג",
                      "superseded":"ההצעה הוחלפה", "failed":"הפעולה לא בוצעה"][proposal.state] ?? "הבקשה בעיבוד")
                    .font(.footnote)
            }
        }
        .disabled(model.pending != nil || !model.agentEnabled)
        .padding(14).foregroundStyle(FCAColors.color(.incomingText))
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(ChatStyle.incoming, in: RoundedRectangle(cornerRadius: 18))
        .frame(maxWidth: 320).frame(maxWidth: .infinity, alignment: .trailing)
        .accessibilityElement(children: .contain)
    }
    private func bubble(_ message: ChatMessage) -> some View {
        let live = message.role == .assistant && message.requestID == model.lastLiveReply
        let entering = animateChat && live && seenReply != message.requestID
        return VStack(alignment: message.role == .user ? .leading : .trailing, spacing: 8) {
            Text(message.role == .user ? AttributedString(message.content) : safeAnswer(message.content)).font(.system(size: 14)).lineSpacing(6)
                .foregroundStyle(message.role == .user ? FCAColors.color(.outgoingText) : FCAColors.color(.incomingText))
                .padding(.horizontal, 14).padding(.vertical, 12)
                .background(message.role == .user ? FCAColors.color(.outgoingBubble) : ChatStyle.incoming,
                            in: RoundedRectangle(cornerRadius: 18))
                .animation(animateChat && live ? .easeInOut(duration: 0.25) : nil) { content in
                    content.opacity(entering ? 0 : 1)
                        .scaleEffect(entering ? 0.96 : 1, anchor: .topTrailing)
                }
            HStack(spacing: 5) {
                if message.role == .user { avatar }
                Text(message.timestamp, format: .dateTime.hour().minute()).font(.system(size: 10)).foregroundStyle(ChatStyle.secondary)
                if message.role == .assistant {
                    AppAssetImage(path: ChatStyle.logo).frame(width: 26, height: 26).background(FCAColors.color(.surface), in: Circle())
                }
            }
            if message.delivery == .failed && message.role == .user {
                Text("ההודעה לא הושלמה").font(.system(size: 10)).foregroundStyle(ChatStyle.secondary)
            }
        }
        .contextMenu {
            if model.offersRetry(for: message) {
                TimelineView(.periodic(from: .now, by: 1)) { context in
                    Button("ניסיון חוזר", systemImage: "arrow.clockwise") { model.retry(message) }
                        .disabled(!model.canRetry(message,at: context.date))
                }
            }
            Button("העתקה",systemImage:"doc.on.doc") {
                UIPasteboard.general.string=message.role == .user ? message.content : String(safeAnswer(message.content).characters)
                copied=true
                UIAccessibility.post(notification:.announcement,argument:"הועתק")
                Task { try? await Task.sleep(for:.seconds(2));copied=false }
            }
        }
        .frame(maxWidth: 280, alignment: message.role == .user ? .leading : .trailing)
        .frame(maxWidth: .infinity, alignment: message.role == .user ? .leading : .trailing)
    }
    private var avatar: some View {
        let words = userName.split(whereSeparator: \.isWhitespace)
        let scalars = words.count > 1 ? words.prefix(2).compactMap { $0.unicodeScalars.first } : Array(userName.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.prefix(2))
        return Text(String(String.UnicodeScalarView(scalars))).font(.system(size: 9, weight: .heavy))
            .frame(width: 26, height: 26).background(ChatStyle.selected, in: Circle())
            .overlay(Circle().stroke(ChatStyle.border, lineWidth: 1)).accessibilityHidden(true)
    }

    private func safeAnswer(_ text: String) -> AttributedString {
        var value = (try? AttributedString(markdown: text, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(text)
        for run in value.runs {
            if let url = run.link,
               !(url.scheme == "https" && url.host == "familycaragent.com" && url.user == nil && url.password == nil && url.port == nil) {
                value[run.range].link = nil
            }
        }
        return value
    }
}

struct AIConsentControls: View {
    @ObservedObject var model: ChatModel
    let open: () -> Void
    var body: some View {
        VStack {
            if model.consentError { Text("לא התקבל אישור מהשרת לשינוי ההסכמה. יש לבדוק שוב את המצב לפני המשך.").font(.footnote) }
            if model.consentError {
                Button("בדיקת מצב ההסכמה") { model.refreshConsent() }
                    .disabled(model.consentBusy).frame(minHeight:44)
            } else if let consent = model.aiConsent, !consent.allowed {
                Button("הפעלת הסוכן החכם", action: open)
                    .disabled(model.consentBusy).frame(minHeight:44)
            }
        }
        .foregroundStyle(ChatStyle.ink)
    }
}

struct AIConsentDialog: View {
    @ObservedObject var model: ChatModel
    let decide: (String) -> Void
    let exit: () -> Void
    @AccessibilityFocusState private var focused: Bool

    var body: some View {
        ZStack {
            Color.black.opacity(0.4).ignoresSafeArea()
            ScrollView {
                VStack(spacing: 16) {
                    HStack {
                        Button(action: leave) {
                            Image(systemName: "chevron.left")
                                .font(.body.weight(.semibold))
                                .frame(width: 44, height: 44)
                                .background(FCAColors.color(.selection), in: Circle())
                        }
                        .buttonStyle(.plain).disabled(model.consentBusy)
                        .accessibilityLabel("חזרה למסך הקודם")
                        Spacer()
                    }.environment(\.layoutDirection, .leftToRight)
                    Text("שימוש בסוכן החכם").font(.title2.weight(.semibold))
                        .accessibilityAddTraits(.isHeader).accessibilityFocused($focused)
                    Text(Self.notice).font(.body).fixedSize(horizontal:false,vertical:true)
                    Link("מדיניות הפרטיות", destination:PublicWebsiteDestination.privacy.url)
                        .font(.body).underline().frame(minHeight:44).publicWebsiteLinks()
                    if model.consentError {
                        Text("השינוי לא אושר בשרת. יש לבדוק שוב את המצב.").font(.footnote)
                        Button("בדיקת מצב ההסכמה") { model.refreshConsent() }
                            .frame(minHeight:44).disabled(model.consentBusy)
                    }
                    Button { decide(model.aiConsent?.allowed == true ? "revoked" : "granted") } label: {
                        HStack(spacing: 8) {
                            if model.consentBusy { ProgressView().tint(FCAColors.color(.onPrimaryAction)) }
                            Text(model.aiConsent?.allowed == true ? "ביטול הסכמה" : "אני מסכים/ה")
                        }
                    }
                    .buttonStyle(ErrorPrimaryButtonStyle())
                    .disabled(model.consentBusy || model.aiConsent == nil)
                    if model.aiConsent?.allowed != true {
                        Button("לא עכשיו") { decide("declined") }
                            .font(.body.weight(.semibold))
                            .frame(maxWidth:.infinity,minHeight:52)
                            .foregroundStyle(FCAColors.color(.secondaryAction))
                            .background(FCAColors.color(.selection), in: Capsule())
                            .buttonStyle(.plain)
                            .disabled(model.consentBusy || model.aiConsent == nil)
                    }
                }
                .multilineTextAlignment(.center).padding(24)
                .frame(maxWidth:420)
                .background(FCAColors.color(.dialog), in: RoundedRectangle(cornerRadius:30))
                .overlay(RoundedRectangle(cornerRadius:30).stroke(FCAColors.color(.border)))
                .padding(24).frame(maxWidth:.infinity)
            }
            .scrollBounceBehavior(.basedOnSize)
            .defaultScrollAnchor(.center)
        }
        .foregroundStyle(ChatStyle.ink)
        .environment(\.layoutDirection,.rightToLeft)
        .accessibilityAddTraits(.isModal)
        .accessibilityAction(.escape, leave)
        .onAppear { focused = true }
    }
    private func leave() { if !model.consentBusy { exit() } }
    static let notice="הסוכן החכם נעזר בשירותי OpenAI כדי להבין את הבקשות שלך ולספק תשובות. לצורך כך מועברים תוכן השיחה ופרטי משפחה ורכבים הרלוונטיים לבקשה.\n\nהשימוש בסוכן הוא לבחירתך, וניתן לבטל את ההסכמה בכל עת בהגדרות. ללא הסכמה, ניתן להמשיך להשתמש בשאר האפליקציה."
}
