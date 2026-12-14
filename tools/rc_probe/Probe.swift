#if !FCA_RC_DEV || !DEBUG || !os(iOS)
#error("Development probe only")
#endif
import SwiftUI
import StoreKit
import RevenueCat

@main
struct ProbeApp: App {
    var body: some Scene { WindowGroup { Panel() } }
}

@MainActor
struct Panel: View {
    @State private var key = ""
    @State private var namespace = ""
    @State private var selected = "A"
    @State private var initialized = false
    @State private var ready = false
    @State private var busy = false
    @State private var products: [StoreProduct] = []
    @State private var pending: StoreProduct?
    @State private var status = "Development · Sandbox only"
    @State private var snapshot = ""

    private var identity: String? {
        UUID(uuidString: namespace).map { Catalog.user($0, selected) }
    }

    var body: some View {
        Form {
            Section("FCA • Sandbox · no FCA account") {
                if !initialized {
                    SecureField("Development public SDK key", text: $key)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField("Synthetic run UUID", text: $namespace)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                }
                Picker("Synthetic account", selection: $selected) {
                    ForEach(Catalog.accounts, id: \.self) { Text($0) }
                }.onChange(of: selected) { _, _ in
                    ready = false
                    snapshot = ""
                    products = []
                    status = "Connect selected identity"
                }
                Button("Connect / switch") { run(.connect) }
                    .disabled(identity == nil || ready)
            }
            if ready {
                Section("StoreKit") {
                    Button("Fetch products (\(products.count)/3)") { run(.list) }
                    ForEach(products, id: \.productIdentifier) { item in
                        Button("\(item.productIdentifier) · \(item.localizedPriceString)") {
                            pending = item
                        }
                    }
                    Button("Restore purchases") { run(.restore) }
                    Button("Refresh CustomerInfo") { run(.info) }
                }
            }
            Section("Observation • \(selected)") {
                Text(busy ? "Working…" : status)
                Text(snapshot)
            }
        }
        .disabled(busy)
        .alert("Confirm Apple Sandbox only", isPresented: Binding(
            get: { pending != nil }, set: { if !$0 { pending = nil } }
        ), presenting: pending) { item in
            Button("Cancel", role: .cancel) {}
            Button("Sandbox purchase") { run(.buy(item)) }
        } message: { item in
            Text("\(selected) · \(item.productIdentifier) · \(item.localizedPriceString)")
        }
    }

    enum Operation { case connect, list, info, restore, buy(StoreProduct) }

    private func run(_ operation: Operation) {
        guard !busy, let user = identity else { return }
        busy = true
        snapshot = ""
        Task { @MainActor in
            defer { busy = false }
            do {
                if case .connect = operation {
                    ready = false
                    products = []
                    if !initialized {
                        guard Catalog.valid(Bundle.main.bundleIdentifier, key) else {
                            status = "Check development bundle and public key format"
                            return
                        }
                        Purchases.logHandler = { _, _ in }
                        Purchases.configure(withAPIKey: key, appUserID: user)
                        key = ""
                        initialized = true
                    } else {
                        _ = try await Purchases.shared.logIn(user)
                    }
                    ready = Purchases.shared.appUserID == user
                }
                guard ready, Purchases.shared.appUserID == user else {
                    ready = false
                    status = "Identity mismatch"
                    return
                }
                let info: CustomerInfo
                switch operation {
                case .connect, .info:
                    info = try await Purchases.shared.customerInfo(fetchPolicy: .fetchCurrent)
                    status = "CustomerInfo refreshed"
                case .list:
                    let items = await Purchases.shared.products(Catalog.ids)
                    products = items.filter { Catalog.ids.contains($0.productIdentifier) }
                    status = "Missing: " + Catalog.ids.filter { id in
                        !products.contains { $0.productIdentifier == id }
                    }.joined(separator: ", ")
                    return
                case .restore:
                    info = try await Purchases.shared.restorePurchases()
                    status = "Restore returned"
                case .buy(let item):
                    guard Catalog.ids.contains(item.productIdentifier),
                          case .verified(let app) = try await AppTransaction.shared,
                          app.environment == .sandbox, app.bundleID == Bundle.main.bundleIdentifier,
                          Purchases.shared.appUserID == user else {
                        status = "Sandbox not verified • purchase blocked"
                        return
                    }
                    let result = try await Purchases.shared.purchase(product: item)
                    status = result.userCancelled ? "Cancelled" : "Purchase returned"
                    info = result.customerInfo
                }
                snapshot = Catalog.names.map { name in
                    guard let e = info.entitlements.all["plus_" + name] else {
                        return name + " — absent"
                    }
                    let expiry = e.expirationDate?.ISO8601Format() ?? "—"
                    let matches = e.productIdentifier == "fca_dev_plus_\(name)_monthly"
                    return "\(name) active=\(e.isActive) sandbox=\(e.isSandbox) mapped=\(matches) renew=\(e.willRenew) expiry=\(expiry)"
                }.joined(separator: "\n")
            } catch {
                status = "Operation error \((error as NSError).code) • refresh before retry"
            }
        }
    }
}
