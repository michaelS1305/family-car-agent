import Foundation
#if canImport(Combine)
import Combine
#endif

@MainActor final class EntryModel: ObservableObject, ChatGateway, FamilyGateway, VehicleDetailsGateway, HistoryGateway {
    struct DeletionReply: Decodable, Sendable {
        let status: String
        let manual_action_required: Bool?
        let support_required: Bool?
    }
    struct DeletionPreview: Decodable, Sendable { let consequence: String }
    @Published private(set) var deletionBlocking = false
    @Published private(set) var deletionBusy = false
    @Published private(set) var deletionRetryAllowed = false
    private var deletionPreviewOwner: UUID?
    private var deletionPreviewGeneration: Int?
    @Published private(set) var deletionPreview: String?
    @Published private(set) var deletionMessage: String?
    var deletionCanLeave: Bool { !deletionBusy && sessions?.session == nil }

    func loadDeletionPreview() async {
        guard !deletionBusy, let owner = sessions?.session?.owner,
              chatIdentity != nil || (deletionBlocking && deletionRetryAllowed) else { return }
        deletionBusy = true; deletionPreview = nil; deletionMessage = nil
        defer { deletionBusy = false }
        do {
            let value = try await request(DeletionPreview.self, "/api/account/deletion/preview")
            switch value.consequence {
            case "personal": deletionPreview = "הנתונים המשויכים לחשבון יימחקו בהתאם לתהליך המחיקה."
            case "family_deleted": deletionPreview = "זהו החשבון האחרון במשפחה. המשפחה והנתונים המשותפים שלה יימחקו."
            case "management_transferred": deletionPreview = "החשבון יימחק וניהול המשפחה יועבר לבן משפחה אחר."
            default: throw AuthFailure.invalidResponse
            }
            deletionPreviewOwner = owner; deletionPreviewGeneration = sessions?.generation
        } catch {
            guard sessions?.session == nil || sessions?.session?.owner == owner else { return }
            deletionMessage = "לא ניתן לטעון את השלכות המחיקה. נסו שוב לפני האישור."
            // A rejected/expired session is never kept usable just to show a preview.
            if case AuthFailure.rejected(401, _) = error { handleDeletionAuthentication(error) }
        }
    }
    #if os(iOS)
    private func durableDeletion(submit: Bool) async {
        guard !deletionBusy else { return }
        deletionBusy=true; defer { deletionBusy=false }
        do {
            let runtime=try VehicleSessionRuntime.shared.get()
            let cleanup=AccountDeletionCleanup(environment:runtime.environment)
            defer {
                // A lost response or failed submitted write must still reflect the
                // durable pending session; evaluate the current owner after awaits.
                if let pending=try? cleanup.pending(owner:runtime.sessions.session?.owner) {
                    deletionBlocking = pending || runtime.sessions.session?.deletionPending == true
                }
                deletionRetryAllowed=(try? cleanup.needsExplicitRetry(owner:runtime.sessions.session?.owner)) ?? false
            }
            if !submit { if try !cleanup.hasPending() { return } }
            deletionBlocking = try cleanup.pending(owner:runtime.sessions.session?.owner) || runtime.sessions.session?.deletionPending == true
            deletionRetryAllowed=try cleanup.needsExplicitRetry(owner:runtime.sessions.session?.owner)
            if submit {
                guard let session=runtime.sessions.session, deletionPreviewOwner == session.owner,
                      deletionPreviewGeneration == runtime.sessions.generation, deletionPreview != nil else { return }
                let owner=session.owner; let generation=runtime.sessions.generation
                try await cleanup.support(api:runtime.api)
                guard runtime.sessions.session?.owner == owner, runtime.sessions.generation == generation else { throw AuthFailure.stale }
                let record=try cleanup.prepare(owner:owner)
                try await NativePushService.shared.prepareLogout()
                guard runtime.sessions.session?.owner == owner, runtime.sessions.generation == generation else { throw AuthFailure.stale }
                try await cleanup.begin(record,sessions:runtime.sessions,api:runtime.api)
                deletionBlocking=true
            }
            let complete=try await cleanup.resume(api:runtime.api,sessions:runtime.sessions)
            deletionMessage=complete ? "מחיקת החשבון והניקוי המקומי הושלמו." : "המחיקה או הניקוי המקומי טרם הושלמו. הנתונים נשמרו."
            if complete, runtime.sessions.session == nil { version += 1; resetPrivate(); screen = .intro }
        } catch {
            deletionMessage="לא ניתן להשלים את אימות המחיקה או הניקוי המקומי כרגע. המידע להתאוששות נשמר; נסו לבדוק שוב."
        }
    }
    #endif
    func submitDeletion() async {
        #if os(iOS)
        await durableDeletion(submit:true)
        return
        #else
        guard !deletionBusy, (!deletionBlocking || deletionRetryAllowed), deletionPreview != nil,
              let sessions, let owner = sessions.session?.owner,
              deletionPreviewOwner == owner, deletionPreviewGeneration == sessions.generation else { return }
        let generation = sessions.generation
        deletionBusy = true
        defer { deletionBusy = false }
        do {
            #if os(iOS)
            try await NativePushService.shared.prepareLogout()
            #endif
            guard sessions.session?.owner == owner, sessions.generation == generation else { throw AuthFailure.stale }
            try sessions.markDeletionPending()
            deletionBlocking = true; deletionPreview = nil; deletionRetryAllowed = false
            deletionMessage = "שולחים בקשת מחיקה…"
            let value = try await request(DeletionReply.self, "/api/account/deletion",
                                          ["confirmation": .text("DELETE_MY_ACCOUNT")])
            try applyDeletion(value)
        } catch {
            guard sessions.session == nil || sessions.session?.owner == owner else { return }
            deletionMessage = deletionBlocking
                ? "לא ניתן לאמת אם הבקשה התקבלה. אין לשלוח שוב לפני בדיקת מצב המחיקה."
                : "לא ניתן לשמור את מצב הבקשה בבטחה. לא נשלחה בקשת מחיקה."
            if case AuthFailure.rejected(let status, _) = error, status != 401 {
                deletionMessage = "השרת דחה את הבקשה. יש לבדוק את מצב המחיקה לפני ניסיון נוסף."
            }
            handleDeletionAuthentication(error)
        }
        #endif
    }
    func checkDeletionStatus() async {
        #if os(iOS)
        await durableDeletion(submit:false)
        return
        #else
        guard deletionBlocking, !deletionBusy, let owner = sessions?.session?.owner else { return }
        deletionBusy = true
        defer { deletionBusy = false }
        do {
            try applyDeletion(try await request(DeletionReply.self, "/api/account/deletion"))
        }
        catch {
            guard sessions?.session == nil || sessions?.session?.owner == owner else { return }
            deletionMessage = "מצב המחיקה אינו ידוע כרגע. אפשר לבדוק שוב מאוחר יותר; אין בכך אישור שהמחיקה הושלמה."
            handleDeletionAuthentication(error)
        }
        #endif
    }
    private func applyDeletion(_ value: DeletionReply) throws {
        switch value.status {
        case "completed":
            finishLogout()
            deletionMessage = "השרת אישר שמחיקת החשבון הושלמה."
        case "not_requested":
            // A delayed POST may still commit after this read. Never reopen normal account access.
            deletionRetryAllowed = true
            deletionMessage = "השרת עדיין לא מציג בקשת מחיקה. ניתן לבדוק שוב או לעיין בהשלכות ולאשר שליחה חוזרת."

        case "draining", "auth_pending":
            deletionRetryAllowed = false; deletionPreview = nil
            deletionMessage = "בקשת מחיקת החשבון התקבלה והיא בטיפול."
            if value.support_required == true {
                deletionMessage = "בקשת המחיקה בטיפול אך נדרש סיוע מהתמיכה. המחיקה טרם אושרה כהושלמה."
            }
            if value.manual_action_required == true {
                deletionMessage = "נדרש לבטל את הגישה של FCA דרך הגדרות חשבון Apple > התחברות באמצעות Apple. אין בכך אישור שהמחיקה הושלמה."
            }
        default: throw AuthFailure.invalidResponse
        }
    }
    private func handleDeletionAuthentication(_ error: Error) {
        if sessions?.session == nil {
            deletionMessage = "לא ניתן עוד לאמת את מצב המחיקה באמצעות ההתחברות הקיימת. אין בכך אישור שהמחיקה הושלמה."
            return
        }
        if let failure = error as? AuthFailure {
            switch failure {
            case .signedOut, .rejected(401, _):
                finishLogout()
                deletionMessage = "תוקף ההתחברות פג. לא ניתן לאמת את השלמת המחיקה."
            default: break
            }
        }
    }
    func leaveDeletionResult() {
        guard deletionCanLeave else { return }
        deletionBlocking = false; deletionMessage = nil; deletionPreview = nil; deletionRetryAllowed = false
    }
    enum Screen { case intro, login, bootstrap, onboarding, success, ready }
    @Published private(set) var screen = Screen.intro
    @Published private(set) var busy = false
    // Presentation only: do not briefly reveal Intro before checking the saved session.
    @Published private(set) var restoring = true
    @Published private(set) var error: String?
    @Published private(set) var me: Me?
    @Published private(set) var step = 1
    var totalSteps: Int { route == .create ? 4 : 5 }
    @Published private var editingJoinName = false
    var displayStep: Int { editingJoinName ? 1 : step }
    var canGoBack: Bool { !busy && !completed && !(route == .join && step == 5) }
    @Published private(set) var addressLocation: VerifiedLocation?
    @Published var route = LoginRoute.existing
    @Published var familyName = ""
    @Published var address = ""
    @Published var userName = ""
    @Published var familyCode = ""
    @Published var consent = false
    @Published private(set) var resolvedAddress = ""
    @Published private(set) var createdCode = ""
    private var resolutionToken: String?
    private var completed = false
    private var version = 0
    private var started = false
    private var api: (any BackendTransport)?
    private var sessions: SessionManager?
    private var providers: (any NativeAuthProvider)?
    private var checkingApple = false
    private var pushLogoutInProgress = false

    var chatIdentity: ChatIdentity? {
        guard !deletionBlocking, screen == .ready, let sessions, let session = sessions.session, session.activated,
              let me, me.user_id > 0, me.family_id > 0 else { return nil }
        return ChatIdentity(owner: session.owner, user: me.user_id, family: me.family_id,
                            generation: sessions.generation, version: version)
    }
    var vehiclesIdentity: ChatIdentity? { chatIdentity }
    func settingsEmail(identity: ChatIdentity) async throws -> String? {
        guard let transport = api as? any SettingsProfileTransport, let sessions else { throw AuthFailure.configuration }
        func check() throws {
            try Task.checkCancellation()
            guard chatIdentity == identity else { throw AuthFailure.stale }
        }
        func attempt(force: Bool) async throws -> String? {
            try check()
            let token = try await sessions.access(owner: identity.owner, force: force)
            try check()
            let profile = try await transport.settingsProfile(token: token)
            try check()
            return try profile.email(for: identity.owner)
        }
        do { return try await attempt(force: false) }
        catch AuthFailure.rejected(401, _) { try check(); return try await attempt(force: true) }
    }
    func reservationData(identity: ChatIdentity, method: String, cancel: Bool, query: [URLQueryItem], body: Data?) async throws -> Data {
        guard let transport = api as? any ReservationTransport, let sessions else { throw AuthFailure.configuration }
        func check() throws {
            try Task.checkCancellation()
            guard chatIdentity == identity else { throw AuthFailure.stale }
        }
        func attempt(force: Bool) async throws -> Data {
            try check()
            let token = try await sessions.access(owner: identity.owner, force: force)
            try check()
            let data = try await transport.reservationData(token: token, method: method, cancel: cancel, query: query, body: body)
            try check(); return data
        }
        do { return try await attempt(force: false) }
        // Only an explicit authentication rejection permits another attempt, never a timeout.
        catch AuthFailure.rejected(401, _) { try check(); return try await attempt(force: true) }
    }
    func historyRequest(identity: ChatIdentity, operation: HistoryOperation) async throws -> HistoryReply {
        guard let transport = api as? any HistoryTransport, let sessions else { throw AuthFailure.configuration }
        func check() throws {
            try Task.checkCancellation()
            guard chatIdentity == identity else { throw AuthFailure.stale }
        }
        func attempt(force: Bool) async throws -> HistoryReply {
            try check()
            let token = try await sessions.access(owner: identity.owner, force: force)
            try check()
            let reply = try await transport.history(token: token, operation: operation)
            try check(); return reply
        }
        do { return try await attempt(force: false) }
        catch AuthFailure.rejected(401, _) { try check(); return try await attempt(force: true) }
    }
    func vehiclesRequest(identity: ChatIdentity, operation: VehiclesOperation) async throws -> VehiclesReply {
        guard let transport = api as? any VehiclesTransport, let sessions else { throw AuthFailure.configuration }
        func check() throws {
            try Task.checkCancellation()
            guard vehiclesIdentity == identity else { throw AuthFailure.stale }
        }
        func attempt(force: Bool) async throws -> VehiclesReply {
            try check()
            let token = try await sessions.access(owner: identity.owner, force: force)
            try check()
            let reply = try await transport.vehicles(token: token, operation: operation)
            try check()
            return reply
        }
        do { return try await attempt(force: false) }
        catch AuthFailure.rejected(401, _) { try check(); return try await attempt(force: true) }
    }
    func vehicleDetailsRequest(identity: ChatIdentity, id: UUID, operation: VehicleDetailsOperation) async throws -> VehicleDetailsReply {
        guard let transport = api as? any VehicleDetailsTransport, let sessions else { throw AuthFailure.configuration }
        func check() throws {
            try Task.checkCancellation()
            guard vehiclesIdentity == identity else { throw AuthFailure.stale }
        }
        func attempt(force: Bool) async throws -> VehicleDetailsReply {
            try check()
            let token = try await sessions.access(owner: identity.owner, force: force)
            try check()
            let reply = try await transport.vehicleDetails(token: token, id: id, operation: operation)
            try check(); return reply
        }
        do { return try await attempt(force: false) }
        // An explicit 401 is a rejected request, not an uncertain transport outcome.
        catch AuthFailure.rejected(401, _) { try check(); return try await attempt(force: true) }
    }
    var familyIdentity: ChatIdentity? { chatIdentity }
    func familyRequest(identity: ChatIdentity, operation: FamilyOperation) async throws -> FamilyReply {
        guard let transport = api as? any FamilyTransport, let sessions else { throw AuthFailure.configuration }
        func check() throws {
            try Task.checkCancellation()
            guard familyIdentity == identity else { throw AuthFailure.stale }
        }
        func attempt(force: Bool) async throws -> FamilyReply {
            try check()
            let token = try await sessions.access(owner: identity.owner, force: force)
            try check()
            let reply = try await transport.family(token: token, operation: operation)
            try check()
            return reply
        }
        do { return try await attempt(force: false) }
        catch AuthFailure.rejected(401, _) {
            try check()
            return try await attempt(force: true)
        }
    }
    private func chatRequest(identity: ChatIdentity, id: UUID?, message: String?) async throws -> Data {
        guard let transport = api as? any ChatTransport, let sessions else { throw AuthFailure.configuration }
        func check() throws { guard chatIdentity == identity else { throw AuthFailure.stale } }
        func attempt(force: Bool) async throws -> Data {
            try check()
            let token = try await sessions.access(owner: identity.owner, force: force)
            try check()
            let data = try await transport.chat(token: token, id: id, message: message)
            try check()
            return data
        }
        do { return try await attempt(force: false) }
        catch let failure as ChatFailure where failure.status == 401 {
            try check()
            return try await attempt(force: true)
        }
    }
    func aiConsent(identity:ChatIdentity,decision:String?,previous:AIConsent?) async throws -> AIConsent {
        var body:Data?
        if let decision,let previous {
            body=try JSONSerialization.data(withJSONObject:["state":decision,"notice_version":previous.notice_version,
                "expected_revision":previous.revision,"operation_id":UUID().uuidString])
        }
        let value=try JSONDecoder().decode(AIConsent.self,from:await agentRequest(identity:identity,path:"api/chat/ai-consent",body:body))
        guard value.notice_version == "openai-1" else { throw ChatFailure.uncertain }
        return value
    }
    func chatQuota(identity: ChatIdentity) async throws -> ChatQuota {
        let result=try JSONDecoder().decode(ChatQuota.self,from:await agentRequest(identity:identity,path:"api/chat/agent/usage"))
        guard result.resetDelay != nil else { throw ChatFailure.uncertain }
        return result
    }
    func chatAdsRequest(identity: ChatIdentity, path: String, body: Data?) async throws -> Data {
        guard let transport = api as? any AgentChatTransport, let sessions,
              chatIdentity == identity else { throw AuthFailure.stale }
        let token = try await sessions.access(owner: identity.owner, force: false)
        guard chatIdentity == identity else { throw AuthFailure.stale }
        // A claim with an uncertain transport result is deliberately never retried.
        let data = try await transport.agentChat(token: token, path: path, body: body)
        guard chatIdentity == identity else { throw AuthFailure.stale }
        return data
    }
    func chatPage(identity:ChatIdentity,before:String?) async throws -> ChatPage {
        let suffix=before.map { "?before="+($0.addingPercentEncoding(withAllowedCharacters:.urlQueryAllowed) ?? "") } ?? ""
        return try ChatCodec.page(await agentRequest(identity:identity,path:"api/chat/agent/history"+suffix))
    }
    func chatResolve(identity:ChatIdentity,pending:ChatPendingRecord) async throws -> ChatMessage {
        let data=try await agentRequest(identity:identity,path:"api/chat/agent/requests/"+pending.id.uuidString+"/status",body:Data("{}".utf8))
        guard let obj=try JSONSerialization.jsonObject(with:data) as? [String:Any],obj["state"] as? String == "settled",let response=obj["response"] else {
            throw ChatFailure(kind:.inProgress,retryAfter:5,retryable:true)
        }
        return try ChatCodec.reply(JSONSerialization.data(withJSONObject:response),expected:pending.id)
    }
    func chatHistory(identity: ChatIdentity) async throws -> [ChatMessage] {
        try ChatCodec.history(await chatRequest(identity: identity, id: nil, message: nil))
    }
    func chatSend(identity: ChatIdentity, id: UUID, message: String) async throws -> ChatMessage {
        try ChatCodec.reply(await chatRequest(identity: identity, id: id, message: message), expected: id)
    }

    private func agentRequest(identity: ChatIdentity, path: String, body: Data? = nil) async throws -> Data {
        guard let transport = api as? any AgentChatTransport, let sessions else { throw AuthFailure.configuration }
        func attempt(force: Bool) async throws -> Data {
            guard chatIdentity == identity else { throw AuthFailure.stale }
            let token = try await sessions.access(owner: identity.owner, force: force)
            guard chatIdentity == identity else { throw AuthFailure.stale }
            let data = try await transport.agentChat(token: token, path: path, body: body)
            guard chatIdentity == identity else { throw AuthFailure.stale }
            return data
        }
        do { return try await attempt(force: false) }
        catch let error as ChatFailure where error.status == 401 { return try await attempt(force: true) }
    }
    func chatAgentEnabled(identity: ChatIdentity) async throws -> Bool {
        struct Capabilities: Decodable { let `protocol`: String; let enabled: Bool }
        do {
            let value = try JSONDecoder().decode(Capabilities.self, from: await agentRequest(identity: identity, path: "api/chat/agent/capabilities"))
            return value.protocol == "agent-proposals-v1" && value.enabled
        } catch let error as ChatFailure where error.status == 404 { return false }
    }
    func chatProposals(identity: ChatIdentity) async throws -> [ChatProposal] {
        try ChatProposal.decode(await agentRequest(identity: identity, path: "api/chat/agent/proposals"))
    }
    func chatSubmit(identity: ChatIdentity, pending: ChatPendingRecord) async throws -> ChatMessage {
        guard pending.matches(identity) else { throw AuthFailure.stale }

        var body: [String: Any] = ["request_id": pending.id.uuidString.lowercased(), "protocol": "agent-proposals-v1"]
        if let started=pending.startedAt {
            body["started_at"]=ISO8601DateFormatter().string(from:started)
            body["recovery_protocol"]="chat-recovery-v2"
        }
        let path: String
        if let decision = pending.decision {
            path = "api/chat/agent/decisions"
            body["proposal_id"] = decision.proposal_id.uuidString.lowercased()
            body["revision"] = decision.revision; body["decision"] = decision.decision
        } else {
            path = "api/chat"; body.removeValue(forKey: "protocol")
            if pending.upgraded { body["agent_protocol"] = "agent-proposals-v1" }; body["message"] = pending.text
            if let attempt=pending.retryFailedAttempt { body["retry_failed_attempt"]=attempt }
        }
        do {
            return try ChatCodec.reply(await agentRequest(identity: identity, path: path,
                body: JSONSerialization.data(withJSONObject: body, options: [.sortedKeys])), expected: pending.id)
        } catch let error as ChatFailure where error.status == 404 || error.status == 422 {
            // A mixed-version node cannot establish whether another node committed it.
            throw ChatFailure.uncertain
        }
    }
    #if os(iOS)
    func chatRestore(identity: ChatIdentity) throws -> ChatPendingRecord? {
        guard chatIdentity == identity, let api = api as? AuthAPI else { throw AuthFailure.stale }
        return try ChatPendingDisk.read(environment: api.environment, identity: identity)
    }
    func chatPersist(identity: ChatIdentity, pending: ChatPendingRecord?) throws {
        guard chatIdentity == identity, let api = api as? AuthAPI, let pending else { throw AuthFailure.stale }
        try ChatPendingDisk.write(environment: api.environment, identity: identity, record: pending)
    }
    func chatComplete(identity: ChatIdentity, pending: ChatPendingRecord) throws {
        guard chatIdentity == identity, let api = api as? AuthAPI else { throw AuthFailure.stale }
        try ChatPendingDisk.complete(environment: api.environment, identity: identity, record: pending)
    }
    #endif

    init(sessions: SessionManager, api: any BackendTransport, providers: any NativeAuthProvider) {
        self.sessions = sessions; self.api = api; self.providers = providers
        observeSessionInvalidation()
    }

    #if canImport(UIKit)
    init() {
        do {
            let runtime = try VehicleSessionRuntime.shared.get()
            api = runtime.api; sessions = runtime.sessions
            providers = NativeProviders(environment: runtime.environment)
            observeSessionInvalidation()
        } catch { self.error = AuthFailure.configuration.message }
    }
    #endif
    private func observeSessionInvalidation() {
        guard let sessions else { return }
        let previous = sessions.onInvalidation
        sessions.onInvalidation = { [weak self] old in
            previous?(old) // Preserve vehicle queue and Native Push cleanup.
            guard let self, self.sessions?.session == nil, self.screen == .ready else { return }
            self.version += 1; self.resetPrivate(); self.screen = .intro; self.busy = false
            self.error = AuthFailure.signedOut.message
        }
    }
    private func resetPrivate() {
        me = nil; familyName = ""; address = ""; userName = ""; familyCode = ""
        consent = false; resolutionToken = nil; resolvedAddress = ""; createdCode = ""; completed = false; step = 1
        addressLocation = nil; editingJoinName = false
    }
    func logout() {
        #if os(iOS)
        guard !pushLogoutInProgress else { return }
        pushLogoutInProgress = true
        let logoutVersion = version
        busy = true
        Task { @MainActor in
            defer { pushLogoutInProgress = false }
            do {
                try await NativePushService.shared.prepareLogout()
                if version == logoutVersion { finishLogout() }
            } catch {
                if version == logoutVersion {
                    busy = false
                    self.error = "לא ניתן להשלים התנתקות בבטחה כרגע. פרטי ההתחברות נשמרו. נסו ללחוץ שוב על התנתקות."
                }
            }
        }
        #else
        finishLogout()
        #endif
    }
    private func finishLogout() {
        version += 1; providers?.cancel(); resetPrivate(); screen = .intro; busy = false; error = nil
        do { try sessions?.clear() } catch { self.error = AuthFailure.storage.message }
    }
    private func perform(_ action: () async throws -> Void) async {
        guard !busy, sessions != nil else { return }
        busy = true; error = nil
        let current = version
        defer { if current == version { busy = false } }
        do { try await action() }
        catch {
            guard current == version else { return }
            let failure = error as? AuthFailure ?? .network
            switch failure {
            case .signedOut, .rejected(401, _), .rejected(403, "ACCOUNT_UNAVAILABLE"), .rejected(403, "MISSING_ACCOUNT"):
                // Revoked credentials cannot be retained to wait for Push cleanup.
                finishLogout(); if self.error == nil { self.error = failure.message }
            default:
                self.error = failure.message
                if failure == .rejected(409, "ADDRESS_RESOLUTION_EXPIRED") { clearAddress(); step = 2 }
                if failure == .rejected(400, "INVALID_FAMILY_NAME") {
                    if route == .create { step = 1 } else { editingJoinName = true }
                }
                if failure == .rejected(400, "INVALID_USER_NAME") { step = route == .create ? 4 : 5 }
            }
        }
    }
    func start() async {
        guard !started else { return }; started = true
        defer { restoring = false }
        await perform {
            try sessions?.restore()
            #if os(iOS)
            await durableDeletion(submit:false)
            #endif
            guard sessions?.session != nil else { return }
            if sessions?.session?.deletionPending == true {
                deletionBlocking = true
                deletionMessage = "קיימת בקשת מחיקה שתוצאתה דורשת בדיקה."
                return
            }
            screen = .bootstrap
            try await bootstrap()
        }
    }
    func resume() async {
        #if os(iOS)
        await durableDeletion(submit:false)
        #endif
        // Ordinary foregrounding must not reset navigation or show global loading.
        guard !deletionBlocking, !busy, !checkingApple else { return }
        guard let user = sessions?.session?.appleUser else { refreshNativeDevice(); return }
        checkingApple = true; let current = version
        defer { checkingApple = false }
        do {
            let valid = try await providers?.credentialValid(user) == true
            if current == version && !valid { finishLogout(); if error == nil { error = AuthFailure.signedOut.message } }
        } catch { /* A system failure is not evidence of revocation. */ }
        refreshNativeDevice()
    }
    func selectRoute(_ selected: LoginRoute) {
        guard !busy, screen == .intro else { return }
        route = selected; error = nil; screen = .login
    }
    func backFromEntry() {
        guard !busy else { return }
        switch screen {
        case .login: error = nil; screen = .intro
        case .onboarding: error = nil; screen = .login
        default: break
        }
    }
    // Preview is retained for isolated checks; the application uses the server-backed flow.
    func login(apple: Bool, previewOnboarding: Bool = false) async {
        await perform {
            #if DEBUG
            var googleFlowCompleted = false
            defer {
                if !apple && !googleFlowCompleted { GoogleAuthDiagnostics.event("auth_flow_failed") }
            }
            #endif
            guard let sessions, let providers else { throw AuthFailure.configuration }
            try sessions.clear(); resetPrivate()
            let current = version; let selected = route
            let result = try await providers.authorize(apple: apple)
            guard current == version else { throw AuthFailure.stale }
            #if DEBUG
            if apple { AppleAuthDiagnostics.event("supabase_operation_reached") }
            #endif
            try await sessions.login(grant: result.grant, fields: result.fields, appleUser: result.appleUser,
                                     appleCredential: result.appleCredential)
            #if DEBUG
            if !apple { GoogleAuthDiagnostics.event("session_persisted") }
            #endif
            guard current == version else { throw AuthFailure.stale }
            switch selected {
            case .existing: screen = .bootstrap; try await finish(existing: true)
            case .create: screen = .onboarding; step = 1
            case .join:
                if previewOnboarding { screen = .onboarding; step = 1 }
                else { try await loadJoin() }
            }
            #if DEBUG
            googleFlowCompleted = true
            if !apple { GoogleAuthDiagnostics.event("route_restored") }
            #endif
        }
    }
    private func request<T: Decodable & Sendable>(_ type: T.Type, _ path: String, _ fields: [String: Field]? = nil) async throws -> T {
        guard let api, let sessions, let owner = sessions.session?.owner else { throw AuthFailure.signedOut }
        let current = version; let generation = sessions.generation
        func check() throws {
            guard current == version, generation == sessions.generation, sessions.session?.owner == owner else { throw AuthFailure.stale }
        }
        func attempt(force: Bool) async throws -> T {
            let token = try await sessions.access(owner: owner, force: force, forDeletion: path == "/api/account/deletion" || path == "/api/account/deletion/preview")
            try check()
            let result = try await api.backend(type, path: path, token: token, fields: fields)
            try check(); return result
        }
        do { return try await attempt(force: false) }
        catch AuthFailure.rejected(401, _) { try check(); return try await attempt(force: true) }
    }
    private func finish(existing: Bool) async throws {
        let profile = try await request(Me.self, "/api/me")
        guard profile.family_id > 0, profile.user_id > 0, let owner = sessions?.session?.owner else { throw AuthFailure.invalidResponse }
        if !existing && route == .create { createdCode = try await request(FamilyCode.self, "/api/family").family_code }
        try sessions?.verifyVehicleScope(user: profile.user_id, family: profile.family_id)
        try sessions?.activate(owner: owner)
        me = profile; resolutionToken = nil; familyCode = ""; addressLocation = nil
        screen = existing ? .ready : .success
        refreshNativeDevice()
    }
    private func refreshNativeDevice() {
        #if canImport(UIKit)
        guard let sessions, let s = sessions.session, s.activated, let me,
              let runtime = try? VehicleSessionRuntime.shared.get(), runtime.sessions === sessions else { return }
        runtime.restoreAuthorized(identity: .init(owner: s.owner, user: me.user_id, family: me.family_id,
                                                  generation: sessions.generation, version: version))
        #endif
    }
    private func bootstrap() async throws {
        let current = version
        if let user = sessions?.session?.appleUser {
            guard try await providers?.credentialValid(user) == true else { throw AuthFailure.signedOut }
        }
        guard current == version else { throw AuthFailure.stale }
        try await finish(existing: true)
    }
    func retry() async { await perform { try await bootstrap() } }
    func enter() { guard screen == .success else { return }; screen = .ready }
    private func clearAddress() { resolutionToken = nil; resolvedAddress = ""; addressLocation = nil }
    func backOnboarding() async {
        guard screen == .onboarding, canGoBack else { return }
        if displayStep == 1 { backFromEntry(); return }
        if route == .create {
            error = nil
            if step == 3 { clearAddress() }
            step -= 1
        } else if step == 2 {
            // Edit presentation only; the authoritative server step stays at address.
            error = nil; editingJoinName = true
        } else {
            await changeAddress() // Server explicitly rolls address confirmation/code back to address.
        }
    }
    func next(from expectedStep: Int) async {
        guard screen == .onboarding, displayStep == expectedStep else { return }
        await next()
    }
    private func apply(_ state: JoinState) throws {
        let steps = ["family_name": 1, "address": 2, "address_confirmed": 3, "family_code": 4, "user_name": 5]
        guard let value = steps[state.step] else { throw AuthFailure.invalidResponse }
        step = value; screen = .onboarding; editingJoinName = false
        addressLocation = value == 3 ? state.location : nil
        familyName = state.family_name ?? ""; resolvedAddress = state.resolved_address ?? ""
        if address.isEmpty { address = state.normalized_address ?? "" }
    }
    private func loadJoin() async throws {
        try apply(await request(JoinState.self, "/api/onboarding/join-family/start", [:]))
    }
    func changeAddress() async {
        guard screen == .onboarding, !completed, !(route == .join && step == 5) else { return }
        await perform {
            if route == .join {
                do {
                    try apply(await request(JoinState.self, "/api/onboarding/join-family/address-confirmation", ["confirmed": .flag(false)]))
                } catch AuthFailure.rejected(409, "INVALID_JOIN_STEP") { try await loadJoin() }
            } else { clearAddress(); step = 2 }
        }
    }
    func next() async {
        await perform {
            if completed { try await finish(existing: false); return }
            guard screen == .onboarding else { return }
            let step = displayStep
            let last = route == .create ? 4 : 5
            if step == 1 && !OnboardingValidation.validName(familyName) { throw AuthFailure.rejected(400, "INVALID_FAMILY_NAME") }
            if step == 2 && (address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || address.unicodeScalars.count > 200) {
                throw AuthFailure.rejected(400, "INVALID_ADDRESS_FORMAT")
            }
            if step == last {
                guard OnboardingValidation.validName(userName) else { throw AuthFailure.rejected(400, "INVALID_USER_NAME") }
                guard consent else { error = OnboardingValidation.legalAcceptanceRequired; return }
            }
            if route == .create {
                switch step {
                case 1: self.step = 2
                case 2:
                    clearAddress()
                    let value = try await request(AddressResult.self, "/api/onboarding/create-family/address", ["home_address": .text(address)])
                    guard !value.resolution_token.isEmpty, !value.display_address.isEmpty else { throw AuthFailure.invalidResponse }
                    resolutionToken = value.resolution_token; resolvedAddress = value.display_address
                    addressLocation = value.location; self.step = 3
                case 3: self.step = 4
                case 4:
                    guard let token = resolutionToken else { throw AuthFailure.rejected(409, "ADDRESS_RESOLUTION_EXPIRED") }
                    let result = try await request(CreatedResult.self, "/api/onboarding/create-family",
                        ["family_name": .text(familyName), "user_name": .text(userName), "address_resolution_token": .text(token),
                         "legal_accepted": .flag(consent), "terms_version": .text("1.2"), "privacy_version": .text("1.2")])
                    guard result.created else { throw AuthFailure.invalidResponse }
                    completed = true; try await finish(existing: false)
                default: throw AuthFailure.invalidResponse
                }
            } else {
                if step == 1 || step == 2 { addressLocation = nil }
                let suffix: String; let fields: [String: Field]
                switch step {
                case 1: suffix = "family-name"; fields = ["family_name": .text(familyName)]
                case 2: suffix = "address"; fields = ["home_address": .text(address)]
                case 3: suffix = "address-confirmation"; fields = ["confirmed": .flag(true)]
                case 4: suffix = "code"; fields = ["family_code": .text(familyCode)]
                default: suffix = "complete"; fields = ["user_name": .text(userName),
                    "legal_accepted": .flag(consent), "terms_version": .text("1.2"), "privacy_version": .text("1.2")]
                }
                do {
                    if step == 5 {
                        let result = try await request(CreatedResult.self, "/api/onboarding/join-family/complete", fields)
                        guard result.created else { throw AuthFailure.invalidResponse }
                        completed = true; try await finish(existing: false)
                    } else { try apply(await request(JoinState.self, "/api/onboarding/join-family/" + suffix, fields)) }
                } catch AuthFailure.rejected(409, "INVALID_JOIN_STEP") {
                    try await loadJoin()
                }
            }
        }
    }
}
