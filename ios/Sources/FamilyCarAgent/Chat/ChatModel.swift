import Foundation
#if canImport(Combine)
import Combine
#endif

@MainActor final class ChatModel: ObservableObject {
    // Ephemeral presentation events only; history and decisions never emit starts.
    var adRequestStarted: ((UUID) -> Void)?
    var adAnswerReady: ((UUID) -> Void)?
    @Published private(set) var aiConsent:AIConsent?
    @Published private(set) var consentBusy=false
    @Published private(set) var consentError=false
    private var consentTask:Task<Void,Never>?
    func waitForConsent() async { await consentTask?.value }
    func refreshConsent(decision:String?=nil) {
        synchronize()
        guard let identity,!consentBusy,decision == nil || aiConsent != nil else { return }
        let previous=aiConsent,revision=contextRevision
        consentBusy=true;consentError=false
        consentTask=Task {
            do {
                let value=try await gateway.aiConsent(identity:identity,decision:decision,previous:previous)
                guard valid(identity,revision) else { return }
                aiConsent=value;consentBusy=false;consentError=false
            } catch {
                guard valid(identity,revision) else { return }
                aiConsent=nil;consentBusy=false;consentError=true
            }
        }
    }
    @Published private(set) var quota: ChatQuota?
    @Published private(set) var quotaLoading=false
    @Published private(set) var quotaStale=false
    private var quotaTask: Task<Void,Never>?
    private var quotaReset: Task<Void,Never>?
    private var quotaDirty=false
    enum Mode { case chat, dashboard }
    struct Pending {
        let identity: ChatIdentity; let record: ChatPendingRecord
        var id: UUID { record.id }; var text: String { record.text }
    }
    static let suggestions = ["מי משתמש ברכב כרגע?", "אילו רכבים פנויים עכשיו?", "אני צריך להזמין את הרכב"]
    @Published private(set) var nextCursor: String?
    private var serverOffset: TimeInterval = 0
    private var recoveryEnabled = false
    private var foreground = false
    private var responseRevision = 0
    private(set) var lastLiveReply: UUID?
    private var autoTask: Task<Void,Never>?
    private var expiryTask: Task<Void,Never>?
    private var historyTask: Task<Void,Never>?
    @Published var mode = Mode.chat
    @Published var draft = ""
    @Published private(set) var proposals: [ChatProposal] = []
    @Published private(set) var agentEnabled = false
    @Published private(set) var messages: [ChatMessage] = []
    @Published private(set) var historyLoaded = false
    @Published private(set) var historyLoading = false
    @Published private(set) var historyError: ChatFailure?
    @Published private(set) var sending = false
    @Published private(set) var error: ChatFailure?
    @Published private(set) var pending: Pending?
    @Published private(set) var retryNotBefore: Date?
    @Published private(set) var scrollRequest = 0
    @Published private(set) var contextRevision = 0
    private var identity: ChatIdentity?
    private let gateway: any ChatGateway
    private let now: () -> Date
    private var operation: Task<Void, Never>?
    private let quotaResetSleep: @MainActor (TimeInterval) async throws -> Void
    init(gateway: any ChatGateway, now: @escaping () -> Date = Date.init,
         quotaResetSleep: @escaping @MainActor (TimeInterval) async throws -> Void = {
             try await Task.sleep(for: .seconds($0))
         }) {
        self.gateway = gateway; self.now = now; self.quotaResetSleep = quotaResetSleep
    }
    // Completion barriers for standalone checks; neither method starts work.
    func waitForQuotaRefresh() async { await quotaTask?.value }
    func waitForQuotaReset() async { await quotaReset?.value; await quotaTask?.value }
    var canSend: Bool {
        aiConsent?.allowed == true && !consentBusy && quota?.blocked != true && identity != nil && identity == gateway.chatIdentity && historyLoaded && !historyLoading && historyError == nil && !sending && pending == nil &&
        ChatCodec.validInput(draft.trimmingCharacters(in: .whitespacesAndNewlines))
    }
    var showSuggestions: Bool { historyLoaded && !historyLoading && messages.isEmpty }
    func canRetry(at date: Date) -> Bool {
        identity != nil && identity == gateway.chatIdentity && !sending && pending != nil && error?.retryable == true &&
        date >= (retryNotBefore ?? .distantPast)
    }
    func offersRetry(for message: ChatMessage) -> Bool {
        message.role == .user && message.delivery == .failed &&
        ((pending?.id == message.requestID && pending?.record.decision == nil && error?.retryable == true) ||
           (pending == nil && message.safeRetry != nil))
    }
    func synchronize() {
        guard identity != gateway.chatIdentity else { return }
        consentTask?.cancel();aiConsent=nil;consentBusy=false;consentError=false
        autoTask?.cancel();expiryTask?.cancel();historyTask?.cancel();nextCursor=nil;recoveryEnabled=false;serverOffset=0;responseRevision=0
        quotaTask?.cancel();quotaReset?.cancel();quota=nil;quotaLoading=false;quotaStale=false;quotaDirty=false
        operation?.cancel(); operation = nil; identity = gateway.chatIdentity; contextRevision += 1
        lastLiveReply = nil
        messages = []; draft = ""; pending = nil; sending = false; historyLoaded = false; historyLoading = false
        historyError = nil; error = nil; retryNotBefore = nil; mode = .chat; scrollRequest = 0
        proposals = []; agentEnabled = false
        if let identity {
            do {
                if let record = try gateway.chatRestore(identity: identity) {
                    guard record.matches(identity) else { throw ChatFailure.uncertain }
                    pending = Pending(identity: identity, record: record)
                    messages = record.decision == nil && !record.text.isEmpty ? [ChatMessage(requestID: record.id, role: .user, content: record.text, timestamp: record.startedAt ?? now(), delivery: .failed)] : []
                    error = .uncertain; historyLoaded = true
                }
            } catch { self.error = .uncertain; historyError = .uncertain }
        }
    }
    func enter() { foreground=true;synchronize();refreshQuota();refreshConsent();expireVisible();loadHistory() }
    func background() { quotaReset?.cancel();foreground=false;autoTask?.cancel();autoTask=nil;expiryTask?.cancel() }
    func connected(allowLookup:Bool=true) {
        guard foreground,recoveryEnabled,let request=pending, !sending,autoTask==nil else { return }
        let query=lookupRequired(request.record)
        // Exhausted transport retries do not authorize closing an absent server request.
        guard query || ((request.record.automaticAttempts ?? 0)<3 && error?.consentRequired != true) else { return }
        guard !query || allowLookup else { return }
        autoTask=Task {
            let wait=max(2,(request.record.retryAt ?? now()).timeIntervalSince(now()))
            do { try await Task.sleep(for:.seconds(wait)) } catch { return }
            guard foreground,pending?.id==request.id,!sending,identity==request.identity else { autoTask=nil;return }
            var record=request.record;if !query { record.automaticAttempts=(record.automaticAttempts ?? 0)+1 }
            do { try gateway.chatPersist(identity:request.identity,pending:record) } catch { autoTask=nil;return }
            let next=Pending(identity:request.identity,record:record);pending=next;autoTask=nil;submit(next,queryOnly:query)
        }
    }
    func refreshQuota(afterRequest:Bool=false) {
        synchronize()
        guard let identity else { return }
        if quotaLoading { quotaDirty = quotaDirty || afterRequest;return }
        let revision=contextRevision;quotaLoading=true;quotaDirty=false
        quotaTask=Task {
            do {
                let value=try await gateway.chatQuota(identity:identity)
                guard valid(identity,revision) else { return }
                quota=value;quotaLoading=false;quotaStale=false;quotaReset?.cancel()
                if foreground,let delay=value.resetDelay,delay>0 {
                    quotaReset=Task {
                        do { try await quotaResetSleep(delay) } catch { return }
                        guard !Task.isCancelled,foreground else { return }
                        refreshQuota()
                    }
                }
            } catch {
                guard valid(identity,revision) else { return }
                quotaLoading=false;quotaStale=true
            }
            if quotaDirty { refreshQuota() }
        }
    }
    func expireVisible() {
        if !sending,let identity,let current=pending {
            do { if let record=try gateway.chatRestore(identity:identity),record.id==current.id { pending=Pending(identity:identity,record:record) } }
            catch { self.error = .uncertain }
        }
        let cutoff=now().addingTimeInterval(serverOffset-168*3600)
        messages.removeAll { $0.timestamp<cutoff }
        let origins=Set(messages.filter { $0.role == .assistant }.map(\.requestID))
        proposals.removeAll { !origins.contains($0.origin_request_id ?? UUID()) }
        expiryTask?.cancel()
        let historyDelay=messages.map(\.timestamp).min().map { $0.timeIntervalSince(cutoff)+0.01 }
        let localDelay=pending.flatMap { $0.text.isEmpty ? nil : $0.record.startedAt?.addingTimeInterval(30*86400).timeIntervalSince(now()) }
        if foreground,let wait=[historyDelay,localDelay].compactMap({$0}).min() {
            expiryTask=Task {
                do { try await Task.sleep(for:.seconds(max(1,wait))) } catch { return }
                expireVisible()
            }
        }
    }
    private func valid(_ expected: ChatIdentity, _ revision: Int) -> Bool {
        synchronize()
        return identity == expected && revision == contextRevision
    }
    func loadHistory() { loadPage(older:false) }
    func loadOlder() { loadPage(older:true) }
    private func loadPage(older:Bool) {
        synchronize()
        guard let identity,!historyLoading,!older || nextCursor != nil else { return }
        let revision=contextRevision;let responses=responseRevision;let cursor=older ? nextCursor : nil
        historyLoading=true;historyError=nil
        historyTask=Task {
            do {
                let enabled=try await gateway.chatAgentEnabled(identity:identity)
                let page=try await gateway.chatPage(identity:identity,before:cursor)
                guard valid(identity,revision) else { return }
                if let server=page.serverTime { serverOffset=server.timeIntervalSince(now());recoveryEnabled=true }
                var rows=Dictionary(messages.map { ($0.id,$0) },uniquingKeysWith: { _,b in b })
                for row in page.messages { rows[row.id]=row }
                messages=rows.values.sorted {
                    if $0.timestamp != $1.timestamp { return $0.timestamp<$1.timestamp }
                    if $0.sequence != $1.sequence { return ($0.sequence ?? Int64.max)<($1.sequence ?? Int64.max) }
                    return $0.role == .user && $1.role == .assistant
                }
                for card in page.proposals {
                    if let index=proposals.firstIndex(where:{$0.id==card.id}) { if responses==responseRevision && !(proposals[index].revision==card.revision && proposals[index].state != "pending" && card.state=="pending") { proposals[index]=card } } else { proposals.append(card) }
                }
                nextCursor=page.cursor
                agentEnabled=enabled;historyLoaded=true;historyLoading=false;expireVisible();connected()
            } catch {
                guard valid(identity,revision) else { return };historyError=Self.failure(error);historyLoading=false
            }
        }
    }
    @discardableResult func send() -> Bool {
        synchronize()
        guard canSend, let identity else { return false }
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        let record = ChatPendingRecord(owner: identity.owner, user: identity.user, family: identity.family,
                                       id: UUID(), text: text, upgraded: agentEnabled, decision: nil, startedAt: now().addingTimeInterval(serverOffset))
        do { try gateway.chatPersist(identity: identity, pending: record) }
        catch { self.error = .uncertain; return false }
        let request = Pending(identity: identity, record: record)
        messages.append(ChatMessage(requestID: request.id, role: .user, content: text, timestamp: now(), delivery: .pending))
        pending = request; draft = ""; scrollRequest += 1
        adRequestStarted?(request.id)
        submit(request)
        return true
    }
    func canRetry(_ message:ChatMessage,at date:Date)->Bool {
        if pending != nil { return offersRetry(for:message) && canRetry(at:date) }
        guard !sending,identity != nil,identity == gateway.chatIdentity,offersRetry(for:message),
              let offer=message.safeRetry,(1...2).contains(offer.attempt),let expiry=ChatPage.date(offer.expires_at) else { return false }
        return date.addingTimeInterval(serverOffset)<expiry
    }
    @discardableResult func retry(_ message:ChatMessage)->Bool {
        synchronize()
        guard let current=messages.first(where:{$0.id==message.id}),canRetry(current,at:now()) else { return false }
        if pending != nil { return retry() }
        guard let identity,let offer=current.safeRetry,let start=ChatPage.date(offer.started_at) else { return false }
        let record=ChatPendingRecord(owner:identity.owner,user:identity.user,family:identity.family,
            id:current.requestID,text:current.content,upgraded:true,decision:nil,startedAt:start,retryFailedAttempt:offer.attempt)
        do { try gateway.chatPersist(identity:identity,pending:record) } catch { return false }
        let request=Pending(identity:identity,record:record)
        pending=request;scrollRequest += 1;adRequestStarted?(request.id);submit(request)
        return true
    }
    @discardableResult func retry() -> Bool {
        synchronize()
        guard canRetry(at: now()), let pending else { return false }
        scrollRequest += 1; submit(pending); return true
    }
    private func mark(_ id: UUID, _ delivery: ChatMessage.Delivery) {
        if let index = messages.firstIndex(where: { $0.requestID == id && $0.role == .user }) { messages[index].delivery = delivery }
    }
    private func lookupRequired(_ record:ChatPendingRecord)->Bool {
        guard let start=record.startedAt else { return true }
        let age=now().addingTimeInterval(serverOffset).timeIntervalSince(start)
        return record.lookupOnly == true || age>=3600 || age<0
    }
    private func submit(_ request: Pending,queryOnly:Bool=false) {
        let revision = contextRevision
        sending = true; error = nil; retryNotBefore = nil; mark(request.id, .pending)
        operation = Task {
            do {
                let lookup=queryOnly || lookupRequired(request.record)
                let reply = try await (lookup ? gateway.chatResolve(identity:request.identity,pending:request.record) : gateway.chatSubmit(identity: request.identity, pending: request.record))
                guard valid(request.identity, revision) else { return }
                guard reply.requestID == request.id, reply.role == .assistant, reply.delivery == .completed else {
                    throw ChatFailure.uncertain
                }
                // Clear only after validating the authoritative acknowledgment. Failed
                // durable clear retains the exact retry payload, never a new operation.
                try gateway.chatComplete(identity: request.identity, pending: request.record)
                responseRevision += 1
                refreshQuota(afterRequest:true)
                mark(request.id, .completed)
                if request.record.decision == nil && !reply.content.isEmpty {
                    lastLiveReply = request.id
                    messages.append(reply)
                }
                for card in reply.proposals {
                    if let index = proposals.firstIndex(where: { $0.id == card.id }) { proposals[index] = card }
                    else { proposals.append(card) }
                }
                pending = nil; error = nil; retryNotBefore = nil
                if request.record.decision == nil && !reply.content.isEmpty { adAnswerReady?(request.id) }
                guard valid(request.identity, revision) else { return }
                sending = false;loadHistory()
            } catch {
                guard valid(request.identity, revision) else { return }
                refreshQuota(afterRequest:true)
                var failure = Self.failure(error)
                if failure.consentRequired { aiConsent=nil;refreshConsent() }
                if !failure.retryable && failure.kind != .auth {
                    do { try gateway.chatComplete(identity: request.identity, pending: request.record) }
                    catch { failure = .uncertain }
                } else if failure.kind == .auth { failure = .uncertain }
                mark(request.id, .failed); sending = false; self.error = failure
                if let index=messages.firstIndex(where:{$0.requestID==request.id && $0.role == .user}) { messages[index].safeRetry=failure.safeRetry }
                var record=request.record;record.retryAt=now().addingTimeInterval(failure.retryAfter)
                if failure.retryable {
                    do { try gateway.chatPersist(identity:request.identity,pending:record) }
                    catch { pending=request;return }
                }
                pending = failure.retryable ? Pending(identity:request.identity,record:record) : nil
                retryNotBefore = record.retryAt
                if failure.retryable && recoveryEnabled && !queryOnly { connected(allowLookup:false) }
                if !failure.retryable { loadHistory() }
            }
        }
    }
    @discardableResult func decide(_ proposal: ChatProposal, approve: Bool) -> Bool {
        synchronize()
        guard let identity, !sending, pending == nil, agentEnabled, proposal.canDecide,
              proposals.contains(proposal), identity == gateway.chatIdentity else { return false }
        let record = ChatPendingRecord(owner: identity.owner, user: identity.user, family: identity.family,
            id: UUID(), text: approve ? "אישור הפעולה" : "ביטול ההצעה", upgraded: true,
            decision: ChatDecision(proposal_id: proposal.id, revision: proposal.revision, decision: approve ? "approve" : "cancel"), startedAt: now().addingTimeInterval(serverOffset))
        do { try gateway.chatPersist(identity: identity, pending: record) }
        catch { self.error = .uncertain; return false }
        let request = Pending(identity: identity, record: record)
        pending = request; submit(request); return true
    }

    private static func failure(_ error: Error) -> ChatFailure {
        if let failure = error as? ChatFailure { return failure }
        if let failure = error as? AuthFailure {
            switch failure {
            case .signedOut, .stale, .rejected(401, _), .rejected(403, _): return ChatFailure(kind: .auth)
            default: break
            }
        }
        return .uncertain
    }
    /// Used by standalone checks; does not initiate any additional operation.
    func waitForOperation() async { await consentTask?.value;await operation?.value;await historyTask?.value }
}
