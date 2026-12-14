import Foundation

enum Catalog {
    static let names = ["personal", "family_s", "family_m"]
    static let ids = names.map { "fca_dev_plus_\($0)_monthly" }
    static let accounts = ["A", "B", "C"]
    static func user(_ namespace: UUID, _ label: String) -> String {
        precondition(accounts.contains(label))
        return "probe-\(namespace.uuidString.lowercased())-\(label)"
    }
    static func valid(_ bundle: String?, _ key: String) -> Bool {
        bundle == "com.familycaragent.app.dev" && key.hasPrefix("appl_") &&
        key.count > 12 && key.allSatisfy { $0.isLetter || $0.isNumber || $0 == "_" }
    }
}
