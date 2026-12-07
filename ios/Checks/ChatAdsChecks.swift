import Foundation
#if !canImport(Combine)
protocol ObservableObject: AnyObject {}
@propertyWrapper struct Published<Value> { var wrappedValue: Value }
#endif

@MainActor private final class Resource: ChatAdResource {
    var released = false
    func release() { released = true }
}
// Exercise the SDK delegate-to-continuation boundary without importing the SDK.
// Keeping an actor-owned alias reproduces the compiler's sending diagnostic if
// the existential loses its checked Sendable requirement.
@MainActor private final class ResourceDelivery {
    var retained: (any ChatAdResource)?
    private var callback: CheckedContinuation<(any ChatAdResource)?, Never>?
    func receive(_ resource: (any ChatAdResource)?) async -> (any ChatAdResource)? {
        retained = resource
        return await withCheckedContinuation { callback in
            self.callback = callback
            finish(resource)
        }
    }
    func finish(_ resource: (any ChatAdResource)?) {
        let pending = callback; callback = nil
        pending?.resume(returning: resource)
    }
}
@MainActor private final class Source: ChatAdSource {
    var loads = 0
    var fail = false
    var gate: CheckedContinuation<Void, Never>?
    var hold = false
    var resources: [Resource] = []
    func load(unit: String, valid: @escaping @MainActor () -> Bool) async -> (any ChatAdResource)? {
        precondition(unit == ChatAdsConfiguration.testUnit)
        loads += 1
        if hold { await withCheckedContinuation { gate = $0 } }
        guard valid(), !fail else { return nil }
        let resource = Resource(); resources.append(resource); return resource
    }
}
@MainActor private final class Fixture {
    var identity: ChatIdentity? = ChatIdentity(owner: UUID(), user: 1, family: 1, generation: 0, version: 1)
    var clock: Double = 1000
    var consent = true
    var mode = "test"
    var version = 2
    var policyFailure = false
    var claimFailure = false
    var claimStatus = "granted"
    var policyGate: CheckedContinuation<Void, Never>?
    var holdPolicy = false
    var reads = 0
    var claims: [UUID] = []
    var claimedSession: String?
    let source = Source()
    lazy var controller = ChatAdsController(identity: { [unowned self] in identity },
        request: { [unowned self] _, path, body in try await request(path, body) },
        source: source, consent: { [unowned self] in consent }, production: false, now: { [unowned self] in clock })
    func request(_ path: String, _ body: Data?) async throws -> Data {
        if path == "api/chat/ads/policy" {
            reads += 1
            if holdPolicy { await withCheckedContinuation { policyGate = $0 } }
            if policyFailure { throw URLError(.notConnectedToInternet) }
            if mode == "off" { return Data(#"{"status":"disabled"}"#.utf8) }
            return Data("""
                {"status":"enabled","mode":"\(mode)","ads_allowed":true,"version":\(version),"frequency":2,"permit_seconds":300,"effective_at":"2026-12-06T00:00:00Z","server_time":"2026-12-06T12:00:00Z","personalized":false,"rdp":"regional_consent","entitlement":"standard"}
                """.utf8)
        }
        let id = UUID(uuidString: String(path.dropFirst("api/chat/ads/opportunities/".count).dropLast("/claim".count)))!
        let object = try JSONSerialization.jsonObject(with: body!) as! [String: String]
        precondition(object.count == 1 && ChatAdPolicy.date(object["session_started_at"]) != nil)
        claimedSession = object["session_started_at"]
        claims.append(id)
        if claimFailure { throw URLError(.timedOut) }
        return Data("""
            {"status":"\(claimStatus)","mode":"test","version":\(version),"opportunity_id":"\(UUID())","anchor_request_id":"\(id)","server_time":"2026-12-06T12:00:00Z","expires_at":"2026-12-06T12:05:00Z","personalized":false,"rdp":"regional_consent"}
            """.utf8)
    }
    func event(_ id: UUID = UUID()) -> UUID {
        controller.requestStarted(id); controller.answerReady(id); controller.answerDisplayed(id); return id
    }
}

@main struct ChatAdsChecks {
    @MainActor static func main() async throws {
        var checks = 0
        func check(_ value: Bool, _ label: String) { precondition(value, label); checks += 1 }
        let delivery = ResourceDelivery(), resource = Resource()
        let delivered = await delivery.receive(resource)
        check(delivered === resource && delivery.retained === resource, "continuation preserves actor-owned resource identity")
        delivery.finish(nil) // A repeated completion must not resume twice.
        check(!resource.released, "delivery does not release live resource")
        delivered?.release()
        check(resource.released, "delivered resource remains MainActor-accessible")
        let failed = await delivery.receive(nil)
        check(failed == nil && delivery.retained == nil, "failed load returns nil")
        func until(_ predicate: () -> Bool) async {
            for _ in 0..<10000 { if predicate() { return }; await Task.yield() }
            preconditionFailure("Synthetic async operation did not complete")
        }
        for production in [false, true] {
            check(ChatAdsConfiguration.unit(mode: "test", production: production) == ChatAdsConfiguration.testUnit, "test IDs")
            for mode in ["off", "commercial", "unknown"] { check(ChatAdsConfiguration.unit(mode: mode, production: production) == nil, "fail closed IDs") }
        }
        let contracts = Fixture()
        let policyData = try await contracts.request("api/chat/ads/policy", nil)
        let policy = try JSONDecoder().decode(ChatAdPolicy.self, from: policyData)
        check(policy.enabled(production: false), "valid policy")
        let policyObject = try JSONSerialization.jsonObject(with: policyData) as! [String: Any]
        for (field, value) in [("version", 0 as Any), ("frequency", 0), ("permit_seconds", 301),
                               ("personalized", true), ("rdp", "unknown"), ("entitlement", "plus"),
                               ("effective_at", "2027-01-01T00:00:00Z"), ("server_time", "2026-12-06T12:00:00")] {
            var invalid = policyObject; invalid[field] = value
            let decoded = try JSONDecoder().decode(ChatAdPolicy.self, from: JSONSerialization.data(withJSONObject: invalid))
            check(!decoded.enabled(production: false), "reject policy field \(field)")
        }
        let anchor = UUID()
        let grantObject: [String: Any] = ["status": "granted", "mode": "test", "version": 2,
            "opportunity_id": UUID().uuidString, "anchor_request_id": anchor.uuidString,
            "server_time": "2026-12-06T12:00:00Z", "expires_at": "2026-12-06T12:05:00Z",
            "personalized": false, "rdp": "regional_consent"]
        let grant = try JSONDecoder().decode(ChatAdGrant.self, from: JSONSerialization.data(withJSONObject: grantObject))
        check(grant.remaining(policy: policy, anchor: anchor, elapsed: 25) == 275, "subtract full roundtrip")
        check(grant.remaining(policy: policy, anchor: anchor, elapsed: 300) == nil, "roundtrip exhausts permit")
        check(grant.remaining(policy: policy, anchor: anchor, elapsed: -1) == nil, "negative clock interval rejected")
        for (field, value) in [("version", 3 as Any), ("mode", "commercial"), ("personalized", true),
                               ("rdp", "unknown"), ("anchor_request_id", UUID().uuidString),
                               ("expires_at", "2026-12-06T12:05:01Z"), ("server_time", "2026-12-06T12:05:01Z")] {
            var invalid = grantObject; invalid[field] = value
            let decoded = try JSONDecoder().decode(ChatAdGrant.self, from: JSONSerialization.data(withJSONObject: invalid))
            check(decoded.remaining(policy: policy, anchor: anchor, elapsed: 0) == nil, "reject grant field \(field)")
        }
        let f = Fixture(); f.controller.enter(); await until { f.reads == 1 }
        let id = f.event(); await until { f.controller.visible != nil }
        check(f.claims == [id] && f.source.loads == 1, "one claim and load")
        f.controller.answerDisplayed(id); f.controller.answerReady(id); f.controller.requestStarted(id)
        for _ in 0..<30 { await Task.yield() }
        check(f.claims.count == 1, "no duplicate after render/retry")
        let old = f.source.resources[0]; f.source.fail = true
        _ = f.event(); await until { f.source.loads == 2 }
        for _ in 0..<30 { await Task.yield() }
        check(f.controller.visible?.anchor == id && !old.released, "no fill retains previous")
        f.source.fail = false
        let replacement = f.event(); await until { f.controller.visible?.anchor == replacement }
        check(old.released && f.source.resources.count == 2, "replacement releases old")
        f.clock += 301; f.controller.expireIfNeeded()
        check(f.controller.visible == nil && f.source.resources.last!.released, "monotonic permit expiry")
        f.controller.leave(); f.controller.enter()
        f.controller.answerReady(id); f.controller.answerDisplayed(id)
        for _ in 0..<30 { await Task.yield() }
        check(f.claims.count == 3, "history/reentry never claims")
        f.controller.leave()

        let race = Fixture(); race.holdPolicy = true; race.controller.enter()
        await until { race.policyGate != nil }
        let queued = race.event()
        check(race.claims.isEmpty, "defer while policy refresh busy")
        race.clock += 10
        race.holdPolicy = false; race.policyGate?.resume(); race.policyGate = nil
        await until { race.controller.visible != nil }
        check(race.claims == [queued], "policy race retains event")
        check(race.claimedSession == "2026-12-06T11:59:50Z", "policy latency cannot move session start past a live request")
        race.source.hold = true; _ = race.event()
        await until { race.source.gate != nil }
        let next = race.event()
        check(race.claims.count == 2, "defer while load busy")
        race.source.hold = false; race.source.gate?.resume(); race.source.gate = nil
        await until { race.controller.visible?.anchor == next }
        check(race.claims.count == 3 && Set(race.claims).count == 3, "load race exactly once")
        race.controller.leave()

        for scenario in ["off", "commercial", "noConsent", "policyFailure", "claimFailure", "not_due", "already_consumed", "expired"] {
            let x = Fixture()
            if ["off", "commercial"].contains(scenario) { x.mode = scenario }
            x.consent = scenario != "noConsent"; x.policyFailure = scenario == "policyFailure"
            x.claimFailure = scenario == "claimFailure"
            if ["not_due", "already_consumed", "expired"].contains(scenario) { x.claimStatus = scenario }
            x.controller.enter(); _ = x.event()
            for _ in 0..<100 { await Task.yield() }
            check(x.controller.visible == nil && x.source.loads == 0, "blocked scenario \(scenario)")
            check(x.claims.count <= 1, "no retries \(scenario)")
            x.controller.leave()
        }
        for exit in ["leave", "identity", "consent", "expiry"] {
            let x = Fixture(); x.source.hold = true; x.controller.enter(); _ = x.event()
            await until { x.source.gate != nil }
            _ = x.event()
            switch exit {
            case "leave": x.controller.leave()
            case "identity": x.identity = nil
            case "consent": x.consent = false; x.controller.consentChanged()
            default: x.clock += 301
            }
            x.source.hold = false; x.source.gate?.resume(); x.source.gate = nil
            for _ in 0..<100 { await Task.yield() }
            check(x.controller.visible == nil, "late callbacks rejected \(exit)")
            check(x.claims.count == 1, "queued invalid event not claimed \(exit)")
            x.controller.leave()
        }
        let kill = Fixture(); kill.controller.enter(); _ = kill.event()
        await until { kill.controller.visible != nil }
        kill.mode = "off"; _ = kill.event()
        await until { kill.controller.visible == nil }
        check(kill.claims.count == 1, "kill switch removes without another claim")
        kill.controller.leave()
        let version = Fixture(); version.controller.enter(); _ = version.event()
        await until { version.controller.visible != nil }
        version.version += 1; _ = version.event()
        await until { version.controller.visible == nil }
        check(version.claims.count == 1, "version change invalidates opportunity")
        version.controller.leave()
        print("Chat ads checks passed: \(checks). Synthetic only; no SDK or network calls.")
    }
}
