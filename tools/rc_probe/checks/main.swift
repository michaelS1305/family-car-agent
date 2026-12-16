import Foundation
let id = UUID()
let a = Catalog.user(id, "A")
precondition(a == Catalog.user(id, "A"))
precondition(a != Catalog.user(UUID(), "A"))
precondition(Set(Catalog.accounts.map { Catalog.user(id, $0) }).count == 3)
precondition(Catalog.ids == ["fca_dev_plus_personal_monthly", "fca_dev_plus_family_s_monthly", "fca_dev_plus_family_m_monthly"])
let fake = "appl_" + String(repeating: "x", count: 12)
precondition(Catalog.valid("com.familycaragent.app.dev", fake))
precondition(!Catalog.valid("com.familycaragent.app", fake))
precondition(!Catalog.valid("com.familycaragent.app.dev", ""))
precondition(!Catalog.valid("com.familycaragent.app.dev", "sk_" + fake))
print("8 catalog and identity checks passed")

let now = Date()
func eligible(_ product: String = Catalog.ids[0], name: String = "plus_personal",
              count: Int = 1, sdk: String? = "42", store: UInt64 = 42,
              sandbox: Bool = true, apple: Bool = true, purchased: Bool = true,
              revoked: Bool = false, upgraded: Bool = false, expiry: Date? = now.addingTimeInterval(1)) -> Bool {
    Catalog.refundMatches(product: product, entitlement: name, activeCount: count,
        sdkTransaction: sdk, storeTransaction: store, sdkSandbox: sandbox, storeSandbox: apple,
        purchased: purchased, revoked: revoked, upgraded: upgraded, expiry: expiry, now: now)
}
precondition(eligible())
precondition(eligible(Catalog.ids[2], name: "plus_family_m"))
precondition(!eligible("unknown"))
precondition(!eligible(name: "plus_family_s"))
precondition(!eligible(count: 0))
precondition(!eligible(count: 2))
precondition(!eligible(sdk: nil))
precondition(!eligible(sdk: "43"))
precondition(!eligible(sdk: "0", store: 0))
precondition(!eligible(sandbox: false))
precondition(!eligible(apple: false))
precondition(!eligible(purchased: false))
precondition(!eligible(revoked: true))
precondition(!eligible(upgraded: true))
precondition(!eligible(expiry: nil))
precondition(!eligible(expiry: now))
precondition(!eligible(expiry: now.addingTimeInterval(-1)))
print("17 refund eligibility checks passed")
