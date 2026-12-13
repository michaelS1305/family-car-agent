import Foundation
#if !canImport(Combine)
protocol ObservableObject: AnyObject {}
@propertyWrapper struct Published<Value> { var wrappedValue: Value; init(wrappedValue: Value) { self.wrappedValue = wrappedValue } }
#endif

@MainActor final class MockChat: ChatGateway {
    var consent=AIConsent(state:"granted",notice_version:"openai-1",revision:1,allowed:true)
    var consentFailure=false
    func aiConsent(identity:ChatIdentity,decision:String?,previous:AIConsent?) async throws -> AIConsent {
        if consentFailure { throw ChatFailure.uncertain }
        if let decision { consent=AIConsent(state:decision,notice_version:"openai-1",revision:consent.revision+1,allowed:decision == "granted") }
        return consent
    }
    var chatIdentity: ChatIdentity? = ChatIdentity(owner: UUID(), user: 1, family: 2, generation: 0, version: 0)
    var history: [ChatMessage] = []
    var calls: [(UUID, String)] = []
    var quotaValue:ChatQuota?
    var quotaReads=0
    func chatQuota(identity:ChatIdentity) async throws -> ChatQuota { quotaReads += 1;guard let quotaValue else {throw ChatFailure.uncertain};return quotaValue }
    var historyCalls = 0
    var failure: ChatFailure?
    var pause = false
    var continuation: CheckedContinuation<Void, Never>?
    var wrongReply = false
    var enabled = false
    var recovery = false
    var resolutions = 0
    var cards: [ChatProposal] = []
    var replyCards: [ChatProposal] = []
    var proposalReads = 0
    var durable: [UUID: ChatPendingRecord] = [:]
    var storageFails = false
    var submitted: [ChatPendingRecord] = []
    var serverReplies: [UUID: ChatMessage] = [:]
    func chatPage(identity:ChatIdentity,before:String?) async throws -> ChatPage {
        ChatPage(messages:try await chatHistory(identity:identity),proposals:try await chatProposals(identity:identity),cursor:nil,serverTime:recovery ? Date() : nil)
    }
    func chatResolve(identity:ChatIdentity,pending:ChatPendingRecord) async throws -> ChatMessage {
        resolutions += 1
        return ChatMessage(requestID:pending.id,role:.assistant,content:"",timestamp:Date(),delivery:.completed)
    }
    func chatAgentEnabled(identity: ChatIdentity) async throws -> Bool { enabled }
    func chatProposals(identity: ChatIdentity) async throws -> [ChatProposal] { proposalReads += 1; return cards }
    func chatRestore(identity: ChatIdentity) throws -> ChatPendingRecord? {
        if storageFails { throw ChatFailure.uncertain }
        return durable[identity.owner].flatMap { $0.matches(identity) ? $0 : nil }
    }
    func chatPersist(identity: ChatIdentity, pending: ChatPendingRecord?) throws {
        if storageFails { throw ChatFailure.uncertain }
        durable[identity.owner] = pending
    }
    func chatSubmit(identity: ChatIdentity, pending: ChatPendingRecord) async throws -> ChatMessage {
        submitted.append(pending)
        return try await chatSend(identity: identity, id: pending.id, message: pending.text)
    }
    func chatHistory(identity: ChatIdentity) async throws -> [ChatMessage] {
        historyCalls += 1
        if let failure { throw failure }
        return history
    }
    func chatSend(identity: ChatIdentity, id: UUID, message: String) async throws -> ChatMessage {
        calls.append((id, message))
        if pause { await withCheckedContinuation { continuation = $0 } }
        if let failure { throw failure }
        if let completed=serverReplies[id] { return completed }
        return ChatMessage(requestID: wrongReply ? UUID() : id, role: .assistant, content: "תשובה", timestamp: Date(), delivery: .completed, proposals: replyCards)
    }
    func release() { pause = false; continuation?.resume(); continuation = nil }
}

@MainActor final class ControlledQuotaSleep {
    var delays: [TimeInterval] = []
    var cancellations = 0
    private var sleeper: CheckedContinuation<Void, Never>?
    private var registration: CheckedContinuation<Void, Never>?
    func sleep(_ delay: TimeInterval) async throws {
        delays.append(delay)
        await withCheckedContinuation { continuation in
            precondition(sleeper == nil, "only one pending reset")
            sleeper = continuation
            registration?.resume(); registration = nil
        }
        if Task.isCancelled { cancellations += 1 }
        try Task.checkCancellation()
    }
    func registered() async {
        if sleeper != nil { return }
        await withCheckedContinuation { registration = $0 }
    }
    func fire() {
        precondition(sleeper != nil, "reset registered before firing")
        let pending = sleeper; sleeper = nil; pending?.resume()
    }
}

@main struct ChatChecks {
    @MainActor static var count = 0
    @MainActor static func check(_ condition: Bool, _ label: String) { precondition(condition, label); count += 1 }
    @MainActor static func rejects(_ label: String, _ action: () throws -> Void) {
        do { try action(); preconditionFailure(label) } catch { check(error is ChatFailure, label) }
    }
    @MainActor static func main() async throws {
        // The modal owner survives lazy-row disposal, history reloads and scrolling.
        let undecided = AIConsent(state:"undecided",notice_version:"openai-1",revision:0,allowed:false)
        let granted = AIConsent(state:"granted",notice_version:"openai-1",revision:1,allowed:true)
        let declined = AIConsent(state:"declined",notice_version:"openai-1",revision:1,allowed:false)
        var notice = AIConsentPresentation()
        notice.update(undecided,busy:false,failed:false,offerAutomatically:false)
        check(!notice.isPresented,"dashboard never automatically opens consent")
        notice.update(undecided,busy:false,failed:false,offerAutomatically:true)
        check(notice.isPresented,"first chat entry opens consent")
        for value in [undecided,granted,declined] {
            notice.update(value,busy:false,failed:false,offerAutomatically:true)
            check(notice.isPresented,"remote consent refresh cannot dismiss an open notice")
        }
        notice.update(nil,busy:true,failed:false,offerAutomatically:true)
        check(notice.isPresented,"refresh loading preserves modal")
        notice.update(nil,busy:false,failed:true,offerAutomatically:true)
        check(notice.isPresented,"refresh failure preserves modal")
        notice.leave()
        notice.update(undecided,busy:false,failed:false,offerAutomatically:true)
        check(!notice.isPresented,"explicit exit is not a decision and does not force reopening")
        for decision in ["granted","declined","revoked"] {
            notice.open();notice.submit(decision,revision:1)
            notice.update(granted,busy:true,failed:false,offerAutomatically:true)
            check(notice.isPresented,"decision waits for acknowledgement")
            notice.update(AIConsent(state:decision,notice_version:"openai-1",revision:2,allowed:decision == "granted"),busy:false,failed:false,offerAutomatically:true)
            check(!notice.isPresented,"acknowledged local decision dismisses notice")
        }
        notice.open();notice.submit("granted",revision:1)
        notice.update(granted,busy:false,failed:false,offerAutomatically:true)
        check(notice.isPresented,"same revision is not a decision acknowledgement")
        notice.submit("granted",revision:1)
        notice.update(nil,busy:false,failed:true,offerAutomatically:true)
        check(notice.isPresented,"lost decision reply keeps modal and recovery visible")
        notice.update(AIConsent(state:"granted",notice_version:"openai-1",revision:2,allowed:true),busy:false,failed:false,offerAutomatically:true)
        check(notice.isPresented,"later read after failed mutation is not implicit dismissal")
        notice = AIConsentPresentation()
        notice.update(declined,busy:false,failed:false,offerAutomatically:true)
        check(!notice.isPresented,"persisted decline does not force a dialog")
        notice.open()
        check(notice.isPresented,"declined user can explicitly manage consent")
        notice = AIConsentPresentation()
        check(!notice.isPresented,"account change removes previous account presentation")
        let consentGateway=MockChat()
        consentGateway.consent=AIConsent(state:"undecided",notice_version:"openai-1",revision:0,allowed:false)
        let consentModel=ChatModel(gateway:consentGateway)
        consentModel.enter();await consentModel.waitForOperation();consentModel.draft="בדיקה"
        check(!consentModel.canSend && !consentModel.send(),"absence blocks new AI")
        check(consentGateway.calls.isEmpty && consentModel.pending == nil && consentModel.draft=="בדיקה","no consent preserves draft, no request")
        check(consentModel.historyLoaded,"history readable without consent")
        var historyNotice = AIConsentPresentation()
        historyNotice.update(consentModel.aiConsent,busy:consentModel.consentBusy,failed:consentModel.consentError,offerAutomatically:true)
        consentGateway.history = (0..<40).map { index in
            ChatMessage(requestID:UUID(),role:.assistant,content:"היסטוריה סינתטית \(index)",timestamp:Date(),delivery:.completed)
        }
        for _ in 0..<3 {
            consentModel.loadHistory();consentModel.refreshConsent()
            historyNotice.update(consentModel.aiConsent,busy:consentModel.consentBusy,failed:consentModel.consentError,offerAutomatically:true)
            check(historyNotice.isPresented,"history loading leaves consent visible")
            await consentModel.waitForOperation()
            historyNotice.update(consentModel.aiConsent,busy:consentModel.consentBusy,failed:consentModel.consentError,offerAutomatically:true)
            check(historyNotice.isPresented && consentModel.historyLoaded,"loaded history and refreshed consent leave modal visible")
        }
        check(consentModel.messages.count == 40,"long history loaded while consent remains visible")
        check(consentModel.lastLiveReply == nil, "history does not animate")
        check(consentGateway.consent.state == "undecided" && consentGateway.calls.isEmpty,"presentation refresh never submits consent or AI")

        consentModel.refreshConsent(decision:"declined");await consentModel.waitForConsent()
        check(consentModel.aiConsent?.state=="declined" && !consentModel.canSend,"decline remembered")
        let otherDevice=ChatModel(gateway:consentGateway);otherDevice.enter();await otherDevice.waitForOperation()
        check(otherDevice.aiConsent?.state=="declined","decline restored from account")
        consentModel.refreshConsent(decision:"granted");await consentModel.waitForConsent()
        check(consentModel.canSend,"grant acknowledged")
        consentGateway.consentFailure=true;consentModel.refreshConsent(decision:"revoked");await consentModel.waitForConsent()
        check(consentModel.consentError && consentModel.aiConsent == nil && !consentModel.canSend,"lost write reply never shows successful revoke")
        consentGateway.consentFailure=false;consentModel.refreshConsent();await consentModel.waitForConsent()
        consentModel.refreshConsent(decision:"revoked");await consentModel.waitForConsent()
        otherDevice.refreshConsent();await otherDevice.waitForConsent()
        check(consentModel.aiConsent?.state=="revoked" && otherDevice.aiConsent?.state=="revoked","account revocation synchronized")
        let blocked=ChatFailure.parse(status:409,data:Data("{\"detail\":{\"code\":\"AI_CONSENT_REQUIRED\"}}".utf8),retryHeader:nil)
        check(blocked.retryable && blocked.consentRequired,"consent pause preserves recovery")
        consentModel.background();otherDevice.background()

        func quota(_ day:Bool=false,_ month:Bool=false)->ChatQuota {
            ChatQuota(daily:.init(remaining_percentage:day ? 0 : 75,exhausted:day,reset_at:"2027-01-02T00:00:00Z"),monthly:.init(remaining_percentage:month ? 0 : 92,exhausted:month,reset_at:"2027-02-01T00:00:00Z"),server_time:"2027-01-01T12:00:00Z")
        }
        let quotaGateway=MockChat();let quotaModel=ChatModel(gateway:quotaGateway)
        quotaModel.synchronize();quotaModel.refreshConsent();await quotaModel.waitForConsent();quotaModel.loadHistory()
        for _ in 0..<20 { await Task.yield() }
        for day in [false,true] { for month in [false,true] {
            quotaGateway.quotaValue=quota(day,month);quotaModel.refreshQuota()
            for _ in 0..<20 { await Task.yield() }
            quotaModel.draft="שלום"
            check(quotaModel.canSend == (!day && !month),"quota gates new send")
            check(quotaModel.quota?.hint == (month ? "המכסה החודשית מוצתה" : day ? "המכסה היומית מוצתה" : nil),"monthly hint priority")
            if day || month { check(!quotaModel.send() && quotaModel.draft=="שלום","disabled keyboard preserves draft") }
        } }
        quotaGateway.quotaValue=nil;quotaModel.refreshQuota()
        for _ in 0..<20 { await Task.yield() }
        check(quotaModel.quotaStale && quotaModel.quota != nil,"same owner stale data")
        quotaGateway.chatIdentity=nil;quotaModel.synchronize();check(quotaModel.quota==nil,"quota identity fence")
        check(quota().resetDelay==43200,"reset based on server clock")
        // Also executed with Apple Foundation by the existing macOS CI checks.
        let resetValue=ChatQuota(daily:.init(remaining_percentage:0,exhausted:true,reset_at:"2027-01-01T12:00:00.050Z"),monthly:quota().monthly,server_time:quota().server_time)
        check(abs((resetValue.resetDelay ?? -1)-0.05)<0.000001,"fractional ISO reset delay is 50ms")
        for _ in 0..<25 {
            let timer=ControlledQuotaSleep();let resetGateway=MockChat()
            let resetModel=ChatModel(gateway:resetGateway,quotaResetSleep:timer.sleep)
            resetGateway.quotaValue=resetValue;resetModel.enter()
            await resetModel.waitForQuotaRefresh();await timer.registered()
            check(resetGateway.quotaReads==1,"exactly one initial quota read")
            check(resetModel.quota?.blocked==true,"quota before reset")
            check(timer.delays.count==1 && abs(timer.delays[0]-0.05)<0.000001,"scheduled reset delay is 50ms")
            resetGateway.quotaValue=quota();timer.fire()
            await resetModel.waitForQuotaReset()
            check(resetGateway.quotaReads==2,"one shot reset performs exactly two quota reads")
            check(resetModel.quota?.blocked==false,"one shot refresh confirms reset")
            check(!resetModel.quotaLoading && !resetModel.quotaStale,"quota refresh completed")
            await timer.registered()
            resetModel.background();timer.fire()
            await resetModel.waitForQuotaReset()
            check(timer.cancellations==1,"background cancels scheduled reset")
            check(resetGateway.quotaReads==2,"background reset performs no additional read")
        }
        let identityTimer=ControlledQuotaSleep();let identityGateway=MockChat()
        let identityModel=ChatModel(gateway:identityGateway,quotaResetSleep:identityTimer.sleep)
        identityGateway.quotaValue=resetValue;identityModel.enter()
        await identityModel.waitForQuotaRefresh();await identityTimer.registered()
        identityGateway.chatIdentity=ChatIdentity(owner:UUID(),user:3,family:4,generation:0,version:0)
        identityModel.synchronize();identityTimer.fire()
        await identityModel.waitForQuotaReset()
        check(identityTimer.cancellations==1,"identity change cancels old reset")
        check(identityGateway.quotaReads==1,"old timer cannot refresh new identity")
        check(identityModel.quota==nil,"old identity quota cleared")
        identityModel.background()

        let id = UUID()
        func row(_ role: String, _ content: String = "טקסט") -> String {
            "{\"request_id\":\"\(id)\",\"role\":\"\(role)\",\"content\":\"\(content)\",\"created_at\":\"2026-10-30T10:00:00Z\",\"request_status\":\"completed\"}"
        }
        let ordered = try ChatCodec.history(Data("{\"messages\":[\(row("user")),\(row("assistant"))]}".utf8))
        check(ordered.map(\.role) == [.user, .assistant], "server tie order")
        check(try ChatCodec.history(Data("{\"messages\":[]}".utf8)).isEmpty, "empty history")
        rejects("duplicate stable keys") { _ = try ChatCodec.history(Data("{\"messages\":[\(row("user")),\(row("user"))]}".utf8)) }
        for invalid in ["{}", "{\"messages\":[{}]}", "{\"messages\":[\(row("system"))]}", "{\"messages\":[\(row("user").replacingOccurrences(of: "2026-10-30T10:00:00Z", with: "bad"))]}"] {
            rejects("malformed history") { _ = try ChatCodec.history(Data(invalid.utf8)) }
        }
        let reply = "{\"request_id\":\"\(id)\",\"status\":\"completed\",\"assistant_message\":\(row("assistant"))}"
        check(try ChatCodec.reply(Data(reply.utf8), expected: id).role == .assistant, "reply")
        rejects("wrong request") { _ = try ChatCodec.reply(Data(reply.utf8), expected: UUID()) }
        for invalid in [reply.replacingOccurrences(of: "completed", with: "processing"), reply.replacingOccurrences(of: "assistant\"", with: "user\""), "{}"] {
            rejects("malformed reply") { _ = try ChatCodec.reply(Data(invalid.utf8), expected: id) }
        }
        check(!ChatCodec.validInput(""), "empty")
        check(ChatCodec.validInput(String(repeating: "😀", count: 4000)), "scalar emoji boundary")
        check(!ChatCodec.validInput(String(repeating: "😀", count: 4001)), "scalar limit")
        check(!ChatCodec.validInput(String(repeating: "e\u{301}", count: 2001)), "combining scalars")
        let now = Date(timeIntervalSince1970: 1_000)
        let limited = ChatFailure.parse(status: 429, data: Data("{\"detail\":{\"retry_after_seconds\":2.2}}".utf8), retryHeader: "8", now: now)
        check(limited.retryAfter == 8 && limited.retryable, "maximum retry delay")
        let dateDelay = ChatFailure.parse(status: 429, data: Data(), retryHeader: "Thu, 01 Jan 1970 00:16:50 GMT", now: now)
        check(dateDelay.retryAfter == 10, "http date retry")
        for (status, code, kind, retryable) in [
            (401,"",ChatFailure.Kind.auth,false), (403,"",.auth,false), (422,"",.validation,false),
            (409,"IDEMPOTENCY_KEY_REUSED",.conflict,false), (409,"REQUEST_CONTEXT_CHANGED",.conflict,false),
            (503,"AI_UNAVAILABLE",.terminal,false), (503,"CHAT_ATTEMPTS_EXHAUSTED",.terminal,false),
            (409,"CHAT_IN_PROGRESS",.inProgress,true), (409,"CHAT_CONCURRENCY_LIMITED",.inProgress,true),
            (409,"CHAT_LEASE_LOST",.inProgress,true), (503,"CHAT_RECOVERY_REQUIRED",.uncertain,true),
            (503,"GEMINI_CAPACITY_UNAVAILABLE",.uncertain,true), (503,"AI_CAPACITY_UNAVAILABLE",.uncertain,true), (500,"",.unknown,true), (404,"",.unknown,false)] {
            let failure = ChatFailure.parse(status: status, data: Data("{\"detail\":{\"code\":\"\(code)\"}}".utf8), retryHeader: nil)
            check(failure.kind == kind && failure.retryable == retryable, "error classification")
        }
        check(ChatFailure.parse(status: 429, data: Data(), retryHeader: "secret").retryAfter == 0, "invalid header")
        var policy = ChatScrollPolicy()
        check(!policy.update([], ready: false), "not ready")
        check(policy.update(["1"], ready: true), "initial scroll")
        policy.userScrolled(distance: 100)
        check(!policy.update(["1","2"], ready: true), "reading older")
        check(!policy.following, "keyboard must preserve reading")
        policy.sent(); check(policy.following, "send follows")
        check(!policy.update(["0","1","2"], ready: true), "prepend")
        policy.userScrolled(distance: 48); check(policy.following, "threshold")

        let safeGateway=MockChat()
        let safeID=UUID()
        let safeOffer=SafeChatRetry(attempt:1,started_at:ISO8601DateFormatter().string(from:now),expires_at:ISO8601DateFormatter().string(from:now.addingTimeInterval(3600)))
        let failedRow=ChatMessage(requestID:safeID,role:.user,content:"4",timestamp:now,delivery:.failed,safeRetry:safeOffer)
        safeGateway.history=[failedRow]
        let safeModel=ChatModel(gateway:safeGateway,now:{now})
        safeModel.enter();await safeModel.waitForOperation()
        check(safeModel.offersRetry(for:failedRow),"server offer restored from history")
        safeGateway.pause=true
        check(safeModel.retry(failedRow),"explicit terminal retry accepted")
        check(!safeModel.retry(failedRow),"double terminal retry excluded")
        while safeGateway.continuation == nil { await Task.yield() }
        safeGateway.failure = .uncertain;safeGateway.release();await safeModel.waitForOperation()
        check(safeGateway.submitted.last?.retryFailedAttempt==1,"retry command carries failed attempt")
        let safeRestart=ChatModel(gateway:safeGateway,now:{now})
        safeRestart.synchronize()
        check(safeRestart.pending?.record.retryFailedAttempt==1,"lost response command restored durably")
        safeGateway.failure=nil;safeGateway.history=[]
        check(safeRestart.retry(),"uncertain explicit retry recovers original command")
        await safeRestart.waitForOperation()
        check(safeGateway.submitted.allSatisfy {$0.id==safeID && $0.retryFailedAttempt==1},"same id and retry generation across restart")
        check(safeRestart.messages.filter {$0.role == .user}.count==1,"safe retry does not duplicate bubble")
        check(!safeRestart.offersRetry(for:safeRestart.messages.first!),"successful retry removes menu eligibility")
        let expiredModel=ChatModel(gateway:safeGateway,now:{now})
        safeGateway.history=[failedRow];expiredModel.enter();await expiredModel.waitForOperation()
        check(!expiredModel.canRetry(failedRow,at:now.addingTimeInterval(3601)),"expired server offer disabled")
        let gateway = MockChat(); let model = ChatModel(gateway: gateway, now: { now })
        var adStarts: [UUID] = []; var adAnswers: [UUID] = []
        model.adRequestStarted = { adStarts.append($0) }; model.adAnswerReady = { adAnswers.append($0) }
        model.draft = "cannot send yet"; check(!model.send(), "initial blocked")
        model.enter(); model.enter(); await model.waitForOperation()
        check(gateway.historyCalls == 1 && model.showSuggestions, "single history / suggestions")
        check(adStarts.isEmpty && adAnswers.isEmpty, "history never emits ad events")
        check(ChatModel.suggestions.count == 3, "suggestions")
        model.draft = ChatModel.suggestions[0]
        check(gateway.calls.isEmpty, "suggestion never sends")
        model.mode = .dashboard; model.mode = .chat
        check(model.draft == ChatModel.suggestions[0] && model.historyLoaded, "mode preserves state")
        gateway.pause = true
        check(model.send(), "send accepted")
        check(model.sending && model.messages.count == 1 && model.messages[0].delivery == .pending && model.draft.isEmpty, "optimistic waiting")
        model.draft = "second"; check(!model.send(), "duplicate blocked")
        model.loadHistory(); await Task.yield(); check(gateway.historyCalls == 2, "pending history remains readable")
        while gateway.continuation == nil { await Task.yield() }
        gateway.failure = ChatFailure.parse(status: 502, data: Data(), retryHeader: nil); gateway.release(); await model.waitForOperation()
        let original = gateway.calls[0]
        check(model.offersRetry(for: model.messages[0]), "retryable 502 offers message retry")
        check(!model.offersRetry(for: ChatMessage(requestID: UUID(),role:.user,content:"other",timestamp:now,delivery:.failed)), "only original pending message offers retry")

        check(model.pending != nil && model.messages[0].delivery == .failed && !model.sending, "uncertain retained")
        check(adStarts.count == 1 && adAnswers.isEmpty, "uncertain response never signals display")
        check(model.lastLiveReply == nil, "uncertain reply has no entrance")
        model.loadHistory(); await model.waitForOperation(); check(gateway.historyCalls == 3, "uncertain history remains readable")
        gateway.failure = nil; model.loadHistory(); await model.waitForOperation(); check(model.retry(), "retry accepted"); await model.waitForOperation()
        check(gateway.calls.count == 2 && gateway.calls[1].0 == original.0 && gateway.calls[1].1 == original.1, "same id and payload")
        check(adStarts == [original.0] && adAnswers == [original.0], "recovery emits answer for original live start only")
        check(model.lastLiveReply == original.0, "recovery reveals the original answer")
        check(!model.offersRetry(for: model.messages[0]), "completed message copy only")
        check(model.messages.count == 2 && model.pending == nil && model.messages.allSatisfy { $0.delivery == .completed }, "no duplicate user")
        gateway.failure = limited; model.draft = "rate limited"; check(model.send(), "second request"); await model.waitForOperation()
        check(!model.retry() && !model.canRetry(at: now.addingTimeInterval(7)) && model.canRetry(at: now.addingTimeInterval(8)), "retry deadline")
        gateway.chatIdentity = ChatIdentity(owner: UUID(), user: 3, family: 4, generation: 1, version: 1)
        model.enter(); gateway.failure = nil; await model.waitForOperation()
        check(model.draft.isEmpty && model.messages.isEmpty && model.pending == nil, "new identity clears")
        check(model.lastLiveReply == nil, "new identity clears reply presentation")
        gateway.pause = true; model.draft = "old account"; check(model.send(), "old send")
        while gateway.continuation == nil { await Task.yield() }
        let previous = gateway.chatIdentity!
        gateway.chatIdentity = ChatIdentity(owner: previous.owner, user: previous.user, family: 99, generation: previous.generation, version: previous.version)
        model.synchronize(); gateway.release(); for _ in 0..<20 { await Task.yield() }
        check(model.messages.isEmpty && !model.sending && model.draft.isEmpty, "late family response fenced")
        model.enter(); await model.waitForOperation()
        gateway.wrongReply = true; model.draft = "invalid reply"; check(model.send(), "invalid response request"); await model.waitForOperation()
        check(model.error?.kind == .uncertain && model.pending != nil && model.messages.count == 1, "mismatched reply not accepted")
        gateway.chatIdentity = nil; model.synchronize()
        check(model.messages.isEmpty && model.pending == nil && !model.canSend, "logout")
        let upgraded = MockChat(); upgraded.enabled = true
        let card = ChatProposal(proposal_id: UUID(), revision: 3, state: "pending",
            presentation: .init(title: "הזמנה", lines: ["רכב בדיקה", "2031-01-06 17:00–19:00"]), expires_at: "2031-01-01T10:10:00Z")
        upgraded.cards = [ChatProposal(proposal_id:card.id,revision:card.revision,state:card.state,presentation:card.presentation,expires_at:card.expires_at,origin_request_id:id)]
        upgraded.history=[ChatMessage(requestID:id,role:.assistant,content:"בדקו את הכרטיס",timestamp:Date(),delivery:.completed)]
        let first = ChatModel(gateway: upgraded); first.enter(); await first.waitForOperation()
        var decisionAdEvents = 0
        first.adRequestStarted = { _ in decisionAdEvents += 1 }; first.adAnswerReady = { _ in decisionAdEvents += 1 }
        check(first.agentEnabled && first.proposals == upgraded.cards, "capability and structured card")
        upgraded.failure = .uncertain
        upgraded.quotaValue=quota(true,true);first.refreshQuota()
        for _ in 0..<20 { await Task.yield() }
        check(first.quota?.blocked==true,"exhausted before decision")
        check(first.decide(upgraded.cards[0], approve: true), "structured approval despite exhausted quota")
        await first.waitForOperation()
        let durable = first.pending!.record
        check(decisionAdEvents == 0, "approval excluded from ad events")
        check(upgraded.durable[durable.owner] == durable && durable.decision?.revision == 3, "persist before uncertain decision")
        check(!first.decide(upgraded.cards[0], approve: true), "no concurrent decision")
        let restarted = ChatModel(gateway: upgraded); restarted.enter()
        check(restarted.pending?.record == durable, "restart restores exact decision")
        upgraded.failure = nil
        check(restarted.retry(), "retry restored decision"); await restarted.waitForOperation()
        check(upgraded.submitted.suffix(2).allSatisfy { $0.id==durable.id && $0.startedAt==durable.startedAt && $0.decision==durable.decision }, "lost response identical payload")
        check(upgraded.durable[durable.owner] == nil && restarted.pending == nil, "acknowledgment clears exact request")
        var cancellationAdEvents = 0
        restarted.adRequestStarted = { _ in cancellationAdEvents += 1 }
        restarted.adAnswerReady = { _ in cancellationAdEvents += 1 }
        check(restarted.decide(upgraded.cards[0], approve: false), "synthetic cancellation accepted")
        await restarted.waitForOperation()
        check(upgraded.submitted.last?.decision?.decision == "cancel" && cancellationAdEvents == 0,
              "successful cancellation never emits ad events")
        upgraded.storageFails = true; restarted.draft = "בדיקה"
        let before = upgraded.submitted.count
        check(!restarted.send() && upgraded.submitted.count == before, "storage failure prevents network")
        upgraded.storageFails = false
        let other = ChatIdentity(owner: UUID(), user: 4, family: 8, generation: 1, version: 1)
        upgraded.durable[durable.owner] = durable; upgraded.chatIdentity = other
        restarted.enter(); await restarted.waitForOperation()
        check(restarted.pending == nil && upgraded.durable[durable.owner] == durable, "account switch preserves isolated pending")
        let inline = MockChat(); inline.enabled = true
        let origin = UUID()
        let proposalID = UUID()
        let presentation = ChatProposal.Presentation(title: "ביטול הזמנה", lines: ["יום שלישי, 01/12/2026", "17:00–19:00"], completion_text: "ההזמנה בוטלה בהצלחה")
        let anchored = ChatProposal(proposal_id: proposalID, revision: 1, state: "pending", presentation: presentation,
            expires_at: "2031-01-01T10:10:00Z", origin_request_id: origin, created_at: "2031-01-01T10:00:00Z")
        inline.cards = [anchored]
        let date = ISO8601DateFormatter().date(from: "2031-01-01T10:00:00Z")!
        inline.history = [ChatMessage(requestID: origin, role: .assistant, content: "בדקו את הכרטיס", timestamp: date, delivery: .completed),
            ChatMessage(requestID: UUID(), role: .user, content: "שאלה חדשה", timestamp: date.addingTimeInterval(60), delivery: .completed)]
        let inlineModel = ChatModel(gateway: inline); inlineModel.enter(); await inlineModel.waitForOperation()
        let beforeMessages = inlineModel.messages
        let reads = inline.proposalReads
        inline.replyCards = [ChatProposal(proposal_id: proposalID, revision: 1, state: "completed", presentation: presentation,
            expires_at: anchored.expires_at, origin_request_id: origin, created_at: anchored.created_at)]
        check(inlineModel.decide(anchored, approve: true), "inline approval")
        check(inlineModel.messages == beforeMessages, "no synthetic approval message")
        await inlineModel.waitForOperation()
        check(inlineModel.messages == beforeMessages, "no redundant assistant success")
        check(inlineModel.proposals[0].state == "completed", "authoritative inline result")
        check(inline.proposalReads == reads+1, "history refreshed after decision")
        let timeline = ChatTimeline.rows(inlineModel.messages, proposals: inlineModel.proposals)
        check(timeline.map(\.id) == beforeMessages.map(\.id), "card never changes chronological position")
        let truncated = ChatTimeline.rows(Array(beforeMessages.suffix(1)), proposals: inlineModel.proposals)
        check(truncated.count == 1 && truncated[0].requestID != origin, "missing source never manufactures anchor")
        check(ChatTimeline.rows(truncated, proposals: inlineModel.proposals).count == 1, "anchor recovery is idempotent")
        let automatic=MockChat();automatic.recovery=true
        let automaticModel=ChatModel(gateway:automatic)
        automaticModel.enter();await automaticModel.waitForOperation()
        automatic.failure = .uncertain;automaticModel.draft="בדיקה"
        check(automaticModel.send(),"automatic request accepted");await automaticModel.waitForOperation()
        try await Task.sleep(for:.seconds(6.8))
        check(automatic.submitted.count==4,"initial plus exactly three automatic retries")
        check(automatic.submitted.map { $0.automaticAttempts ?? 0 } == [0,1,2,3],"durable retry count")
        check(Set(automatic.submitted.map(\.startedAt)).count==1,"original start never changes")
        automaticModel.background()
        let finalPending=automaticModel.pending!.record
        let autoRestart=ChatModel(gateway:automatic);autoRestart.enter();await autoRestart.waitForOperation()
        try await Task.sleep(for:.seconds(2.1))
        check(automatic.submitted.count==4 && autoRestart.pending?.record==finalPending,"restart never resets retry budget")
        check(automatic.resolutions==0,"exhaustion and restart never close absent request")
        automatic.failure=nil
        autoRestart.connected()
        try await Task.sleep(for:.seconds(2.1))
        check(automatic.resolutions==0 && automatic.submitted.count==4,"reconnection stops exhausted automation")
        check(autoRestart.pending?.record==finalPending,"pending survives reconnection")
        // Simulate a server completion whose response was lost on the device.
        automatic.serverReplies[finalPending.id]=ChatMessage(requestID:finalPending.id,role:.assistant,
            content:"תשובה שנשמרה",timestamp:Date(),delivery:.completed)
        check(autoRestart.retry(),"manual retry remains available after exhaustion")
        check(!autoRestart.retry(),"parallel retry rejected")
        await autoRestart.waitForOperation()
        check(automatic.submitted.last==finalPending,"manual retry preserves ID text start and automatic count")
        check(autoRestart.pending==nil,"manual retry completes original pending")
        check(automatic.serverReplies.count==1 && autoRestart.messages.last?.content=="תשובה שנשמרה",
              "completed server response replayed without new logical result")
        check(autoRestart.messages.filter {$0.role == .user}.count==1,"one original user bubble")
        check(autoRestart.messages.filter {$0.role == .assistant}.count==1,"one recovered answer")
        check(!autoRestart.retry(),"completed request cannot be retried")
        autoRestart.background()
        let legacy=MockChat();legacy.recovery=true
        let legacyIdentity=legacy.chatIdentity!
        legacy.durable[legacyIdentity.owner]=ChatPendingRecord(owner:legacyIdentity.owner,user:legacyIdentity.user,family:legacyIdentity.family,id:UUID(),text:"synthetic",upgraded:true,decision:nil)
        let legacyModel=ChatModel(gateway:legacy);legacyModel.enter();await legacyModel.waitForOperation()
        check(legacyModel.historyLoaded,"history loads while old request uncertain")
        check(legacyModel.retry(),"old pending can query");await legacyModel.waitForOperation()
        check(legacy.resolutions==1 && legacy.submitted.isEmpty && legacyModel.pending==nil,"old pending only queried and safely unblocks")
        check(legacyModel.messages.allSatisfy { $0.role != .assistant },"receipt never manufactures assistant source")
        legacyModel.background()
        for started in [Date().addingTimeInterval(-3601), Date().addingTimeInterval(3601)] {
            let expired=MockChat();let identity=expired.chatIdentity!
            expired.durable[identity.owner]=ChatPendingRecord(owner:identity.owner,user:identity.user,family:identity.family,
                id:UUID(),text:"synthetic",upgraded:true,decision:nil,startedAt:started,automaticAttempts:3)
            let expiredPending=ChatModel(gateway:expired)
            expiredPending.synchronize()
            check(expiredPending.retry(),"expired or future pending can resolve even after exhaustion")
            await expiredPending.waitForOperation()
            check(expired.resolutions==1 && expired.submitted.isEmpty,"expiry remains lookup only")
            check(expiredPending.pending==nil,"closure receipt safely clears expired pending")
            expiredPending.background()
        }
        print("Chat checks passed: \(count). Synthetic only; no network or device requests.")
    }
}
