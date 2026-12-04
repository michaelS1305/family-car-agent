import Foundation
#if canImport(Combine)
import Combine
#endif

@MainActor final class ChatModel: ObservableObject {
    enum Mode { case chat, dashboard }
    struct Pending {
        let identity: ChatIdentity; let record: ChatPendingRecord
        var id: UUID { record.id }; var text: String { record.text }
    }
    static let suggestions = ["מי משתמש ברכב כרגע?", "אילו רכבים פנויים עכשיו?", "אני צריך להזמין את הרכב"]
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
    init(gateway: any ChatGateway, now: @escaping () -> Date = Date.init) { self.gateway = gateway; self.now = now }
    var canSend: Bool {
        identity != nil && identity == gateway.chatIdentity && historyLoaded && !historyLoading && !sending && pending == nil &&
        ChatCodec.validInput(draft.trimmingCharacters(in: .whitespacesAndNewlines))
    }
    var showSuggestions: Bool { historyLoaded && !historyLoading && messages.isEmpty }
    func canRetry(at date: Date) -> Bool {
        identity != nil && identity == gateway.chatIdentity && !sending && pending != nil && error?.retryable == true &&
        date >= (retryNotBefore ?? .distantPast)
    }
    func synchronize() {
        guard identity != gateway.chatIdentity else { return }
        operation?.cancel(); operation = nil; identity = gateway.chatIdentity; contextRevision += 1
        messages = []; draft = ""; pending = nil; sending = false; historyLoaded = false; historyLoading = false
        historyError = nil; error = nil; retryNotBefore = nil; mode = .chat; scrollRequest = 0
        proposals = []; agentEnabled = false
        if let identity {
            do {
                if let record = try gateway.chatRestore(identity: identity) {
                    guard record.matches(identity) else { throw ChatFailure.uncertain }
                    pending = Pending(identity: identity, record: record)
                    messages = record.decision == nil ? [ChatMessage(requestID: record.id, role: .user, content: record.text, timestamp: now(), delivery: .failed)] : []
                    error = .uncertain; historyLoaded = true
                }
            } catch { self.error = .uncertain; historyError = .uncertain }
        }
    }
    func enter() {
        synchronize()
        if let pending, pending.record.decision != nil, proposals.isEmpty, !historyLoading {
            let revision = contextRevision
            historyLoading = true
            operation = Task {
                let cards = try? await gateway.chatProposals(identity: pending.identity)
                guard valid(pending.identity, revision) else { return }
                historyLoading = false
                if self.pending?.id == pending.id && !sending, let cards { proposals = cards }
            }
        }
        if !historyLoaded && !historyLoading && historyError == nil { loadHistory() }
    }
    private func valid(_ expected: ChatIdentity, _ revision: Int) -> Bool {
        synchronize()
        return identity == expected && revision == contextRevision
    }
    func loadHistory() {
        synchronize()
        guard let identity, !sending, !historyLoading, pending == nil else { return }
        do {
            if let record = try gateway.chatRestore(identity: identity) {
                guard record.matches(identity) else { throw ChatFailure.uncertain }
                pending = Pending(identity: identity, record: record)
                messages = record.decision == nil ? [ChatMessage(requestID: record.id, role: .user, content: record.text, timestamp: now(), delivery: .failed)] : []
                error = .uncertain; historyError = nil; historyLoaded = true
                return
            }
        } catch { historyError = .uncertain; return }
        let revision = contextRevision
        historyLoading = true; historyError = nil
        operation = Task {
            do {
                let rows = try await gateway.chatHistory(identity: identity)
                guard valid(identity, revision) else { return }
                let enabled = try await gateway.chatAgentEnabled(identity: identity)
                let cards = enabled ? try await gateway.chatProposals(identity: identity) : []
                guard valid(identity, revision) else { return }
                messages = rows; proposals = cards; agentEnabled = enabled; historyLoaded = true; historyLoading = false
            } catch {
                guard valid(identity, revision) else { return }
                historyError = Self.failure(error); historyLoading = false
            }
        }
    }
    @discardableResult func send() -> Bool {
        synchronize()
        guard canSend, let identity else { return false }
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        let record = ChatPendingRecord(owner: identity.owner, user: identity.user, family: identity.family,
                                       id: UUID(), text: text, upgraded: agentEnabled, decision: nil)
        do { try gateway.chatPersist(identity: identity, pending: record) }
        catch { self.error = .uncertain; return false }
        let request = Pending(identity: identity, record: record)
        messages.append(ChatMessage(requestID: request.id, role: .user, content: text, timestamp: now(), delivery: .pending))
        pending = request; draft = ""; scrollRequest += 1
        submit(request)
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
    private func submit(_ request: Pending) {
        let revision = contextRevision
        sending = true; error = nil; retryNotBefore = nil; mark(request.id, .pending)
        operation = Task {
            do {
                let reply = try await gateway.chatSubmit(identity: request.identity, pending: request.record)
                guard valid(request.identity, revision) else { return }
                guard reply.requestID == request.id, reply.role == .assistant, reply.delivery == .completed else {
                    throw ChatFailure.uncertain
                }
                // Clear only after validating the authoritative acknowledgment. Failed
                // durable clear retains the exact retry payload, never a new operation.
                try gateway.chatComplete(identity: request.identity, pending: request.record)
                mark(request.id, .completed)
                if request.record.decision == nil { messages.append(reply) }
                for card in reply.proposals {
                    if let index = proposals.firstIndex(where: { $0.id == card.id }) { proposals[index] = card }
                    else { proposals.append(card) }
                }
                pending = nil; error = nil; retryNotBefore = nil
                if request.record.upgraded {
                    agentEnabled = true
                    if reply.proposals.isEmpty, let cards = try? await gateway.chatProposals(identity: request.identity), valid(request.identity, revision) { proposals = cards }
                }
                guard valid(request.identity, revision) else { return }
                sending = false
            } catch {
                guard valid(request.identity, revision) else { return }
                var failure = Self.failure(error)
                if !failure.retryable && failure.kind != .auth {
                    do { try gateway.chatComplete(identity: request.identity, pending: request.record) }
                    catch { failure = .uncertain }
                } else if failure.kind == .auth { failure = .uncertain }
                mark(request.id, .failed); sending = false; self.error = failure
                pending = failure.retryable ? request : nil
                retryNotBefore = now().addingTimeInterval(failure.retryAfter)
            }
        }
    }
    @discardableResult func decide(_ proposal: ChatProposal, approve: Bool) -> Bool {
        synchronize()
        guard let identity, !sending, pending == nil, agentEnabled, proposal.canDecide,
              proposals.contains(proposal), identity == gateway.chatIdentity else { return false }
        let record = ChatPendingRecord(owner: identity.owner, user: identity.user, family: identity.family,
            id: UUID(), text: approve ? "אישור הפעולה" : "ביטול ההצעה", upgraded: true,
            decision: ChatDecision(proposal_id: proposal.id, revision: proposal.revision, decision: approve ? "approve" : "cancel"))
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
    func waitForOperation() async { await operation?.value }
}
