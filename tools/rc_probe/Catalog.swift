import Foundation

enum Catalog {
    static let names = ["personal", "family_s", "family_m"]
    static let ids = names.map { "fca_dev_plus_\($0)_monthly" }
    static let accounts = ["A", "B", "C"]
    static func refundMatches(product: String, entitlement: String, activeCount: Int,
                              sdkTransaction: String?, storeTransaction: UInt64,
                              sdkSandbox: Bool, storeSandbox: Bool, purchased: Bool,
                              revoked: Bool, upgraded: Bool, expiry: Date?, now: Date) -> Bool {
        guard activeCount == 1, let index = ids.firstIndex(of: product),
              entitlement == "plus_" + names[index], let expiry, expiry > now else { return false }
        return sdkSandbox && storeSandbox && purchased && !revoked && !upgraded
            && storeTransaction != 0 && sdkTransaction == String(storeTransaction)
    }
    static func user(_ namespace: UUID, _ label: String) -> String {
        precondition(accounts.contains(label))
        return "probe-\(namespace.uuidString.lowercased())-\(label)"
    }
    static func valid(_ bundle: String?, _ key: String) -> Bool {
        bundle == "com.familycaragent.app.dev" && key.hasPrefix("appl_") &&
        key.count > 12 && key.allSatisfy { $0.isLetter || $0.isNumber || $0 == "_" }
    }
}
