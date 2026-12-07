import Foundation
#if canImport(Combine)
import Combine
#endif

enum ChatAdsConfiguration {
    static let ADS_COMMERCIAL_ENABLED = false
    static let testApp = "ca-app-pub-3940256099942544~1458002511"
    static let productionApp = "ca-app-pub-4255505944686587~9440329489"
    static let testUnit = "ca-app-pub-3940256099942544/3986624511"
    static let productionUnit = "ca-app-pub-4255505944686587/8998697549"
    static func unit(mode: String, production: Bool) -> String? {
        if mode == "test" { return testUnit }
        if mode == "commercial", production, ADS_COMMERCIAL_ENABLED { return productionUnit }
        return nil
    }
}

struct ChatAdPolicy: Decodable, Sendable {
    let status: String
    let mode: String?
    let ads_allowed: Bool?
    let version: Int?
    let frequency: Int?
    let permit_seconds: Int?
    let effective_at: String?
    let server_time: String?
    let personalized: Bool?
    let rdp: String?
    let entitlement: String?
    func enabled(production: Bool) -> Bool {
        status == "enabled" && ads_allowed == true && (version ?? 0) > 0 &&
        (1...1000).contains(frequency ?? 0) && (1...300).contains(permit_seconds ?? 0) &&
        personalized == false && rdp == "regional_consent" && entitlement == "standard" &&
        ChatAdsConfiguration.unit(mode: mode ?? "", production: production) != nil &&
        Self.date(effective_at) != nil && Self.date(server_time) != nil &&
        Self.date(effective_at)! <= Self.date(server_time)!
    }
    static func date(_ text: String?) -> Date? {
        guard let text, text.hasSuffix("Z") || text.range(of: "[+-][0-9]{2}:[0-9]{2}$", options: .regularExpression) != nil else { return nil }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.date(from: text) ?? ISO8601DateFormatter().date(from: text)
    }
}

struct ChatAdGrant: Decodable, Sendable {
    let status: String
    let mode: String?
    let version: Int?
    let opportunity_id: UUID?
    let anchor_request_id: UUID?
    let server_time: String?
    let expires_at: String?
    let personalized: Bool?
    let rdp: String?
    func remaining(policy: ChatAdPolicy, anchor: UUID, elapsed: TimeInterval) -> TimeInterval? {
        guard status == "granted", mode == policy.mode, version == policy.version,
              opportunity_id != nil, anchor_request_id == anchor, personalized == false,
              rdp == "regional_consent", let server = ChatAdPolicy.date(server_time),
              let expires = ChatAdPolicy.date(expires_at) else { return nil }
        let duration = expires.timeIntervalSince(server)
        guard duration > 0, duration <= Double(policy.permit_seconds ?? 0), duration <= 300,
              elapsed >= 0, duration > elapsed else { return nil }
        return duration - elapsed
    }
}

// Preserve checked sendability when the MainActor resource is type-erased for
// continuation delivery. Mutable SDK state remains accessible only on MainActor.
@MainActor protocol ChatAdResource: AnyObject, Sendable { func release() }
@MainActor protocol ChatAdSource: AnyObject {
    func load(unit: String, valid: @escaping @MainActor () -> Bool) async -> (any ChatAdResource)?
}

/// Only current-screen events are eligible. History and persisted recovery never populate this state.
@MainActor final class ChatAdsController: ObservableObject {
    struct Visible {
        let anchor: UUID
        let resource: any ChatAdResource
        let deadline: TimeInterval
    }
    @Published private(set) var visible: Visible?
    @Published private(set) var revision = 0
    private let identity: () -> ChatIdentity?
    private let request: (ChatIdentity, String, Data?) async throws -> Data
    private let source: any ChatAdSource
    private let consent: () -> Bool
    private let now: () -> TimeInterval
    private let production: Bool
    private var owner: ChatIdentity?
    private var generation = 0
    private var active = false
    private var work: Task<Void, Never>?
    private var expiry: Task<Void, Never>?
    private var policy: ChatAdPolicy?
    private var sessionStart: String?
    private var sessionTick: TimeInterval = 0
    private var started: Set<UUID> = []
    private var ready: [UUID: TimeInterval] = [:]
    private var displayed: [UUID] = []
    private var consumed: Set<UUID> = []

    init(identity: @escaping () -> ChatIdentity?,
         request: @escaping (ChatIdentity, String, Data?) async throws -> Data,
         source: any ChatAdSource, consent: @escaping () -> Bool, production: Bool,
         now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) {
        self.identity = identity; self.request = request; self.source = source
        self.consent = consent; self.production = production; self.now = now
    }
    func enter() {
        guard !active || owner != identity() else { return }
        leave()
        guard let current = identity() else { return }
        owner = current; active = true; sessionTick = now()
        ChatAdsDiagnostics.record(.enter)
        launch { [weak self] epoch in _ = await self?.refresh(epoch) }
    }
    func leave() {
        if active { ChatAdsDiagnostics.record(.leave) }
        active = false; generation += 1; work?.cancel(); work = nil
        owner = nil; policy = nil; sessionStart = nil
        started.removeAll(); ready.removeAll(); displayed.removeAll(); consumed.removeAll()
        clearVisible()
    }
    func consentChanged() {
        clearVisible(); ready.removeAll(); displayed.removeAll()
        // Invalidate in-flight claims/load callbacks without replaying previous events.
        let wasActive = active
        leave()
        if wasActive { enter() }
    }
    func requestStarted(_ id: UUID) {
        guard active, owner == identity(), !consumed.contains(id) else { return }
        started.insert(id)
    }
    func answerReady(_ id: UUID) {
        guard active, started.contains(id), !consumed.contains(id), ready[id] == nil else { return }
        ready[id] = now() + Double(policy?.permit_seconds ?? 300)
        revision += 1
        ChatAdsDiagnostics.record(.answer)
    }
    func answerDisplayed(_ id: UUID) {
        guard active, ready[id] != nil, !consumed.contains(id), !displayed.contains(id) else { return }
        displayed.append(id)
        if work != nil { ChatAdsDiagnostics.record(.deferred) }
        drain()
    }
    private func valid(_ epoch: Int) -> Bool {
        active && generation == epoch && owner != nil && owner == identity() && !Task.isCancelled
    }
    private func launch(_ operation: @escaping @MainActor (Int) async -> Void) {
        guard work == nil else { return }
        let epoch = generation
        work = Task { [weak self] in
            await operation(epoch)
            guard let self, self.generation == epoch else { return }
            self.work = nil
            self.drain()
        }
    }
    private func refresh(_ epoch: Int) async -> Bool {
        guard valid(epoch), let owner else { return false }
        ChatAdsDiagnostics.record(.policyStart)
        do {
            let data = try await request(owner, "api/chat/ads/policy", nil)
            guard valid(epoch) else { return false }
            let next = try JSONDecoder().decode(ChatAdPolicy.self, from: data)
            guard next.enabled(production: production), let server = ChatAdPolicy.date(next.server_time) else {
                policy = nil; clearVisible(); ready.removeAll(); displayed.removeAll()
                ChatAdsDiagnostics.record(.policyBlocked); return false
            }
            if let old = policy, old.version != next.version || old.mode != next.mode {
                clearVisible(); ready.removeAll(); displayed.removeAll()
            }
            policy = next
            if sessionStart == nil {
                // Conservative server-aligned screen entry time; never device wall clock.
                sessionStart = ISO8601DateFormatter().string(from: server.addingTimeInterval(-(now() - sessionTick)))
            }
            ChatAdsDiagnostics.record(.policyReady)
            return true
        } catch {
            guard valid(epoch) else { return false }
            policy = nil; clearVisible(); ready.removeAll(); displayed.removeAll()
            ChatAdsDiagnostics.record(.policyFailed); return false
        }
    }
    private func drain() {
        guard active, work == nil, !displayed.isEmpty else { return }
        let id = displayed.removeFirst()
        guard let deadline = ready.removeValue(forKey: id) else { drain(); return }
        started.remove(id); consumed.insert(id)
        launch { [weak self] epoch in
            guard let self else { return }
            guard self.valid(epoch), self.now() < deadline else { ChatAdsDiagnostics.record(.expired); return }
            let previousVersion = self.policy?.version
            guard await self.refresh(epoch), self.valid(epoch), self.now() < deadline,
                  let policy = self.policy, let owner = self.owner, let session = self.sessionStart else { return }
            guard previousVersion == nil || previousVersion == policy.version else { return }
            guard self.consent() else { ChatAdsDiagnostics.record(.consentBlocked); return }
            let start = self.now()
            do {
                let body = try JSONSerialization.data(withJSONObject: ["session_started_at": session])
                ChatAdsDiagnostics.record(.claimStart)
                let data = try await self.request(owner, "api/chat/ads/opportunities/\(id.uuidString.lowercased())/claim", body)
                guard self.valid(epoch), self.consent() else { return }
                let grant = try JSONDecoder().decode(ChatAdGrant.self, from: data)
                if grant.status != "granted" {
                    ChatAdsDiagnostics.claim(grant.status)
                    if grant.status == "disabled" || grant.status == "unavailable" { self.clearVisible() }
                    return
                }
                guard let remaining = grant.remaining(policy: policy, anchor: id, elapsed: self.now() - start),
                      let unit = ChatAdsConfiguration.unit(mode: grant.mode ?? "", production: self.production) else {
                    ChatAdsDiagnostics.record(.claimDeclined); return
                }
                let expires = self.now() + remaining
                ChatAdsDiagnostics.record(.loadStart)
                let resource = await self.source.load(unit: unit) { [weak self] in
                    guard let self else { return false }
                    return self.valid(epoch) && self.consent() && self.now() < expires
                }
                guard self.valid(epoch) else { resource?.release(); return }
                guard let resource else { ChatAdsDiagnostics.record(.loadFailed); return }
                guard self.valid(epoch), self.consent(), self.now() < expires else { resource.release(); return }
                self.clearVisible()
                self.visible = Visible(anchor: id, resource: resource, deadline: expires)
                ChatAdsDiagnostics.record(.loaded)
                let displayRemaining = max(0, expires - self.now())
                self.expiry = Task { [weak self] in
                    try? await Task.sleep(for: .seconds(displayRemaining))
                    guard !Task.isCancelled, let self, self.generation == epoch else { return }
                    self.expireIfNeeded()
                }
            } catch { if self.valid(epoch) { ChatAdsDiagnostics.record(.claimFailed) } }
        }
    }
    func expireIfNeeded() {
        if let visible, now() >= visible.deadline { clearVisible() }
    }
    private func clearVisible() {
        expiry?.cancel(); expiry = nil
        visible?.resource.release(); visible = nil
    }
}

enum ChatAdsDiagnostics {
    enum Event: String { case enter, leave, policyStart, policyReady, policyBlocked, policyFailed,
        answer, deferred, expired, consentBlocked, claimStart, claimDeclined, claimFailed, loadStart, loaded, loadFailed,
        notDue, alreadyConsumed, claimExpired, disabled, unavailable }
    static func claim(_ status: String) {
        switch status {
        case "not_due": record(.notDue)
        case "already_consumed": record(.alreadyConsumed)
        case "expired": record(.claimExpired)
        case "disabled": record(.disabled)
        case "unavailable": record(.unavailable)
        default: record(.claimDeclined)
        }
    }
    static func record(_ event: Event) {
        #if DEBUG && !FCA_PRODUCTION
        print("FCA_ADS_DIAG \(event.rawValue)")
        #endif
    }
}
