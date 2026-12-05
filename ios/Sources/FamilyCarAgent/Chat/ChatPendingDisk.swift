import Foundation

/// Shares the deletion exclusion lock and authoritative account tombstone with the
/// offline queue. Logout never erases this file; no credential is stored here.
enum ChatPendingDisk {
    private static func prefix(_ environment: AppEnvironment, _ owner: UUID) -> String {
        environment.bundleIdentifier + ".agent-pending." + owner.uuidString + "."
    }
    private static func file(_ directory: URL, _ environment: AppEnvironment, _ identity: ChatIdentity) -> URL {
        directory.appendingPathComponent(prefix(environment, identity.owner) + String(identity.family) + ".json")
    }
    private static func live<T>(_ directory: URL, _ environment: AppEnvironment, _ identity: ChatIdentity, _ body: () throws -> T) throws -> T {
        let name = environment.backendURL.absoluteString + "|" + environment.supabaseURL.absoluteString
        return try VehicleEventQueue.withAccount(directory: directory, environment: name, owner: identity.owner, body)
    }
    private static func load(_ url: URL, _ identity: ChatIdentity, directory override: URL? = nil) throws -> ChatPendingRecord? {
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        guard try url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink != true else { throw AuthFailure.storage }
        let data = try Data(contentsOf: url)
        guard data.count <= 32768 else { throw AuthFailure.storage }
        let value = try JSONDecoder().decode(ChatPendingRecord.self, from: data)
        guard value.matches(identity) else { throw AuthFailure.storage }
        return value
    }
    static func read(environment: AppEnvironment, identity: ChatIdentity, directory override: URL? = nil) throws -> ChatPendingRecord? {
        let directory = try override ?? VehicleEventQueue.applicationDirectory()
        return try live(directory, environment, identity) {
            let url=file(directory,environment,identity)
            guard var record=try load(url,identity) else { return nil }
            if (record.startedAt == nil || record.startedAt! < Date().addingTimeInterval(-30*86400)) && !record.text.isEmpty {
                record.text="";record.lookupOnly=true
                try store(record,url)
            }
            return record
        }
    }
    static func write(environment: AppEnvironment, identity: ChatIdentity, record: ChatPendingRecord, directory override: URL? = nil) throws {
        guard record.matches(identity) else { throw AuthFailure.stale }
        let directory = try override ?? VehicleEventQueue.applicationDirectory()
        try live(directory, environment, identity) {
            let url = file(directory, environment, identity)
            if let existing = try load(url, identity) {
                var comparable=existing
                comparable.automaticAttempts=record.automaticAttempts;comparable.retryAt=record.retryAt
                guard comparable == record, (record.automaticAttempts ?? 0) >= (existing.automaticAttempts ?? 0), (record.automaticAttempts ?? 0)<=3 else { throw AuthFailure.storage }
            }
            try store(record,url)

        }
    }
    private static func store(_ record:ChatPendingRecord,_ destination:URL) throws {
        var url=destination
        #if os(iOS)
        let options: Data.WritingOptions = [.atomic, .completeFileProtectionUntilFirstUserAuthentication]
        #else
        let options: Data.WritingOptions = [.atomic]
        #endif
        try JSONEncoder().encode(record).write(to: url, options: options)
        var attributes = URLResourceValues(); attributes.isExcludedFromBackup = true
        try url.setResourceValues(attributes)
        let handle = try FileHandle(forWritingTo: url)
        defer { try? handle.close() }
        try handle.synchronize()
        try VehicleEventQueue.synchronizeDirectory(url.deletingLastPathComponent())
    }
    static func complete(environment: AppEnvironment, identity: ChatIdentity, record: ChatPendingRecord, directory override: URL? = nil) throws {
        let directory = try override ?? VehicleEventQueue.applicationDirectory()
        try live(directory, environment, identity) {
            let url = file(directory, environment, identity)
            if let existing = try load(url, identity) {
                guard existing == record else { throw AuthFailure.storage }
                try FileManager.default.removeItem(at: url)
                try VehicleEventQueue.synchronizeDirectory(directory)
            }
        }
    }
    /// Called only inside authoritative account-deletion cleanup's exclusion lock.
    static func erase(directory: URL, environment: AppEnvironment, owner: UUID) throws {
        for url in try FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: [.isSymbolicLinkKey])
            where url.lastPathComponent.hasPrefix(prefix(environment, owner)) {
            guard try url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink != true else { throw AuthFailure.storage }
            try FileManager.default.removeItem(at: url)
        }
        try VehicleEventQueue.synchronizeDirectory(directory)
    }
}
