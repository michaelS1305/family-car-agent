import Foundation

struct ChatIdentity: Codable, Equatable, Sendable {
    let owner: UUID
    let user: Int64
    let family: Int64
    let generation: Int
    let version: Int
}

struct SafeChatRetry: Codable, Equatable, Sendable {
    let attempt:Int;let started_at:String;let expires_at:String
}

struct ChatMessage: Identifiable, Equatable, Sendable {
    enum Role: String, Sendable { case user, assistant }
    enum Delivery: Sendable { case pending, completed, failed }
    let requestID: UUID
    let role: Role
    let content: String
    let timestamp: Date
    var delivery: Delivery
    var proposals: [ChatProposal] = []
    var sequence: Int64? = nil
    var safeRetry: SafeChatRetry? = nil
    var id: String { requestID.uuidString + ":" + role.rawValue }
}

enum ChatTimeline {
    static func rows(_ messages: [ChatMessage], proposals: [ChatProposal]) -> [ChatMessage] {
        return messages
    }
}

enum ChatCodec {
    private struct Row: Decodable {
        let request_id: UUID?
        let role: String
        let content: String
        let created_at: String
        let request_status: String?
        let message_id: Int64?
        let safe_retry: SafeChatRetry?
    }
    private struct History: Decodable { let messages: [Row] }
    static func page(_ data:Data) throws -> ChatPage {
        struct Meta:Decodable { let proposals:[ChatProposal];let next_cursor:String?;let server_time:String }
        let meta=try JSONDecoder().decode(Meta.self,from:data)
        guard let date=ChatPage.date(meta.server_time) else { throw ChatFailure.uncertain }
        return ChatPage(messages:try history(data),proposals:meta.proposals,cursor:meta.next_cursor,serverTime:date)
    }
    private struct Reply: Decodable { let request_id: UUID; let status: String; let assistant_message: Row; let proposals: [ChatProposal]? }
    private static func message(_ row: Row, id: UUID, status: String) throws -> ChatMessage {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let fractional = formatter.date(from: row.created_at)
        formatter.formatOptions = [.withInternetDateTime]
        guard let date = fractional ?? formatter.date(from: row.created_at),
              let role = ChatMessage.Role(rawValue: row.role), ["processing", "completed", "failed"].contains(status) else {
            throw ChatFailure.uncertain
        }
        return ChatMessage(requestID: id, role: role, content: row.content, timestamp: date,
                           delivery: status == "processing" ? .pending : status == "failed" ? .failed : .completed, sequence:row.message_id, safeRetry:row.safe_retry)
    }
    static func history(_ data: Data) throws -> [ChatMessage] {
        do {
            let rows = try JSONDecoder().decode(History.self, from: data).messages.map { row in
                guard let id = row.request_id, let status = row.request_status else { throw ChatFailure.uncertain }
                return try message(row, id: id, status: status)
            }
            guard Set(rows.map(\.id)).count == rows.count else { throw ChatFailure.uncertain }
            return rows // Preserve server ordering, including equal timestamps.
        } catch { throw ChatFailure.uncertain }
    }
    static func reply(_ data: Data, expected: UUID) throws -> ChatMessage {
        do {
            let reply = try JSONDecoder().decode(Reply.self, from: data)
            guard reply.request_id == expected, reply.status == "completed",
                  reply.assistant_message.role == "assistant",
                  reply.assistant_message.request_id == nil || reply.assistant_message.request_id == expected else {
                throw ChatFailure.uncertain
            }
            var result = try message(reply.assistant_message, id: expected, status: reply.status)
            result.proposals = reply.proposals ?? []
            return result
        } catch { throw ChatFailure.uncertain }
    }
    static func validInput(_ text: String) -> Bool { (1...4000).contains(text.unicodeScalars.count) }
}

/// No raw response, server message, token or request text is retained in errors.
struct ChatFailure: Error, Equatable, Sendable {
    enum Kind: Sendable { case auth, validation, conflict, terminal, inProgress, rateLimited, uncertain, unknown }
    let kind: Kind
    var status: Int? = nil
    var retryAfter: TimeInterval = 0
    var retryable = false
    var safeRetry:SafeChatRetry? = nil
    var consentRequired = false
    static let uncertain = ChatFailure(kind: .uncertain, retryable: true)
    static func parse(status: Int, data: Data, retryHeader: String?, now: Date = Date()) -> Self {
        let json = data.count <= 16384 ? (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] : nil
        let detail = json?["detail"] as? [String: Any]
        let rawCode = detail?["code"] as? String ?? ""
        let code = rawCode.count <= 128 ? rawCode : ""
        let bodyDelay = detail?["retry_after_seconds"] as? Double
        func bounded(_ value: Double?) -> Double {
            guard let value, value.isFinite, value >= 0, value <= Double(Int32.max) else { return 0 }
            return ceil(value)
        }
        var headerDelay: Double = 0
        if let retryHeader {
            if let seconds = Int64(retryHeader) { headerDelay = bounded(Double(seconds)) }
            else {
                let formatter = DateFormatter()
                formatter.locale = Locale(identifier: "en_US_POSIX")
                formatter.timeZone = TimeZone(secondsFromGMT: 0)
                formatter.dateFormat = "EEE, dd MMM yyyy HH:mm:ss zzz"
                if let date = formatter.date(from: retryHeader) {
                    headerDelay = min(Double(Int32.max), max(0, ceil(date.timeIntervalSince(now))))
                }
            }
        }
        let kind: Kind
        if status == 401 || status == 403 { kind = .auth }
        else if status == 400 || status == 422 { kind = .validation }
        else if ["IDEMPOTENCY_KEY_REUSED", "REQUEST_CONTEXT_CHANGED", "SAFE_RETRY_UNAVAILABLE"].contains(code) { kind = .conflict }
        else if ["AI_UNAVAILABLE", "AGENT_TOOL_UNAVAILABLE", "CHAT_ATTEMPTS_EXHAUSTED"].contains(code) { kind = .terminal }
        else if ["CHAT_IN_PROGRESS", "CHAT_CONCURRENCY_LIMITED", "CHAT_LEASE_LOST"].contains(code) { kind = .inProgress }
        else if status == 429 { kind = .rateLimited }
        else if ["CHAT_RECOVERY_REQUIRED", "GEMINI_CAPACITY_UNAVAILABLE", "AI_CAPACITY_UNAVAILABLE"].contains(code) { kind = .uncertain }
        else { kind = .unknown }
        let safe:SafeChatRetry? = (detail?["safe_retry"] as? [String:Any]).flatMap { value in
            guard let data=try? JSONSerialization.data(withJSONObject:value),let offer=try? JSONDecoder().decode(SafeChatRetry.self,from:data),
                (1...2).contains(offer.attempt),ChatPage.date(offer.started_at) != nil,ChatPage.date(offer.expires_at) != nil else { return nil }
            return offer
        }
        return Self(kind: kind, status: status, retryAfter: max(bounded(bodyDelay), headerDelay),
                    retryable: code == "AI_CONSENT_REQUIRED" || [.inProgress, .rateLimited, .uncertain].contains(kind) || (status >= 500 && kind == .unknown),safeRetry:safe,consentRequired:code == "AI_CONSENT_REQUIRED")
    }
}

struct ChatScrollPolicy {
    private(set) var following = true
    private var initialized = false
    private var keys: [String] = []
    mutating func userScrolled(distance: Double) { following = distance <= 48 }
    mutating func sent() { following = true }
    mutating func update(_ next: [String], ready: Bool) -> Bool {
        guard ready else { return false }
        let prepended = initialized && !keys.isEmpty && next.count > keys.count && Array(next.suffix(keys.count)) == keys
        initialized = true; keys = next
        return following && !prepended
    }
}

struct ChatPage: Sendable {
    let messages:[ChatMessage];let proposals:[ChatProposal];let cursor:String?;let serverTime:Date?
    static func date(_ text:String)->Date? {
        let f=ISO8601DateFormatter();f.formatOptions=[.withInternetDateTime,.withFractionalSeconds]
        if let date=f.date(from:text) { return date };f.formatOptions=[.withInternetDateTime];return f.date(from:text)
    }
}
struct AIConsent: Codable, Equatable, Sendable {
    let state:String;let notice_version:String;let revision:Int64;let allowed:Bool
}

/// Presentation only. Refreshes never dismiss an open notice or imply consent.
struct AIConsentPresentation {
    private(set) var isPresented = false
    private var offered = false
    private var submitted: (state: String, revision: Int64)?

    mutating func open() {
        isPresented = true
        offered = true
        submitted = nil
    }

    mutating func leave() {
        isPresented = false
        submitted = nil
    }

    mutating func submit(_ state: String, revision: Int64) {
        submitted = (state, revision)
    }

    mutating func update(_ consent: AIConsent?, busy: Bool, failed: Bool, offerAutomatically: Bool) {
        if let submitted, !busy {
            if !failed, let consent, consent.revision > submitted.revision, consent.state == submitted.state {
                leave()
            }
            self.submitted = nil
        }
        if !isPresented, !offered, offerAutomatically, consent?.state == "undecided" {
            open()
        }
    }
}
@MainActor protocol ChatGateway: AnyObject {
    func aiConsent(identity:ChatIdentity,decision:String?,previous:AIConsent?) async throws -> AIConsent
    var chatIdentity: ChatIdentity? { get }
    func chatQuota(identity: ChatIdentity) async throws -> ChatQuota
    func chatPage(identity:ChatIdentity,before:String?) async throws -> ChatPage
    func chatResolve(identity:ChatIdentity,pending:ChatPendingRecord) async throws -> ChatMessage
    func chatHistory(identity: ChatIdentity) async throws -> [ChatMessage]
    func chatSend(identity: ChatIdentity, id: UUID, message: String) async throws -> ChatMessage
    func chatAgentEnabled(identity: ChatIdentity) async throws -> Bool
    func chatProposals(identity: ChatIdentity) async throws -> [ChatProposal]
    func chatSubmit(identity: ChatIdentity, pending: ChatPendingRecord) async throws -> ChatMessage
    func chatComplete(identity: ChatIdentity, pending: ChatPendingRecord) throws
    func chatRestore(identity: ChatIdentity) throws -> ChatPendingRecord?
    func chatPersist(identity: ChatIdentity, pending: ChatPendingRecord?) throws
}

extension ChatGateway {
    func aiConsent(identity:ChatIdentity,decision:String?,previous:AIConsent?) async throws -> AIConsent { throw ChatFailure.uncertain }
    func chatQuota(identity: ChatIdentity) async throws -> ChatQuota { throw ChatFailure.uncertain }
    func chatPage(identity:ChatIdentity,before:String?) async throws -> ChatPage {
        ChatPage(messages:try await chatHistory(identity:identity),proposals:try await chatProposals(identity:identity),cursor:nil,serverTime:nil)
    }
    func chatResolve(identity:ChatIdentity,pending:ChatPendingRecord) async throws -> ChatMessage { throw ChatFailure.uncertain }
    func chatAgentEnabled(identity: ChatIdentity) async throws -> Bool { false }
    func chatProposals(identity: ChatIdentity) async throws -> [ChatProposal] { [] }
    func chatSubmit(identity: ChatIdentity, pending: ChatPendingRecord) async throws -> ChatMessage {
        guard pending.decision == nil else { throw ChatFailure(kind: .validation) }
        return try await chatSend(identity: identity, id: pending.id, message: pending.text)
    }
    func chatComplete(identity: ChatIdentity, pending: ChatPendingRecord) throws { try chatPersist(identity: identity, pending: nil) }
    func chatRestore(identity: ChatIdentity) throws -> ChatPendingRecord? { nil }
    func chatPersist(identity: ChatIdentity, pending: ChatPendingRecord?) throws {}
}

struct ChatProposal: Codable, Equatable, Sendable, Identifiable {
    struct Presentation: Codable, Equatable, Sendable { let title: String; let lines: [String]; var completion_text: String? = nil }
    let proposal_id: UUID
    let revision: Int
    let state: String
    let presentation: Presentation
    let expires_at: String
    var origin_request_id: UUID? = nil
    var created_at: String? = nil
    var id: UUID { proposal_id }
    var canDecide: Bool { state == "pending" }
    static func decode(_ data: Data) throws -> [Self] {
        struct Envelope: Decodable { let proposals: [ChatProposal] }
        let values = try JSONDecoder().decode(Envelope.self, from: data).proposals
        guard Set(values.map(\.id)).count == values.count,
              values.allSatisfy({ $0.revision > 0 && ["pending","executing","completed","cancelled","expired","failed","superseded"].contains($0.state) }) else { throw ChatFailure.uncertain }
        return values
    }
}

struct ChatDecision: Codable, Equatable, Sendable {
    let proposal_id: UUID
    let revision: Int
    let decision: String
}

struct ChatPendingRecord: Codable, Equatable, Sendable {
    let owner: UUID
    let user: Int64
    let family: Int64
    let id: UUID
    var text: String
    let upgraded: Bool
    let decision: ChatDecision?
    var startedAt: Date? = nil
    var automaticAttempts: Int? = nil
    var retryAt: Date? = nil
    var lookupOnly: Bool? = nil
    var retryFailedAttempt:Int? = nil
    func matches(_ identity: ChatIdentity) -> Bool {
        owner == identity.owner && user == identity.user && family == identity.family && (ChatCodec.validInput(text) || (lookupOnly == true && text.isEmpty)) &&
        (decision == nil || (upgraded && decision!.revision > 0 && ["approve", "cancel"].contains(decision!.decision)))
    }
}

protocol AgentChatTransport: Sendable {
    func agentChat(token: String, path: String, body: Data?) async throws -> Data
}

protocol ChatTransport: Sendable {
    func chat(token: String, id: UUID?, message: String?) async throws -> Data
}

struct ChatQuota: Codable, Equatable, Sendable {
    struct Period: Codable, Equatable, Sendable {
        let remaining_percentage: Int
        let exhausted: Bool
        let reset_at: String
    }
    let daily: Period
    let monthly: Period
    let server_time: String
    var blocked: Bool { daily.exhausted || monthly.exhausted }
    var hint: String? { monthly.exhausted ? "המכסה החודשית מוצתה" : daily.exhausted ? "המכסה היומית מוצתה" : nil }
    var resetDelay: TimeInterval? {
        let formatter=ISO8601DateFormatter()
        func date(_ text:String)->Date? {
            formatter.formatOptions=[.withInternetDateTime,.withFractionalSeconds]
            if let value=formatter.date(from:text) { return value }
            formatter.formatOptions=[.withInternetDateTime];return formatter.date(from:text)
        }
        guard let server=date(server_time),let day=date(daily.reset_at),let month=date(monthly.reset_at),
              (0...100).contains(daily.remaining_percentage),(0...100).contains(monthly.remaining_percentage) else { return nil }
        return min(day,month).timeIntervalSince(server)
    }
}
