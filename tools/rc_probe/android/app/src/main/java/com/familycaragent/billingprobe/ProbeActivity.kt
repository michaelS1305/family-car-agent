package com.familycaragent.billingprobe

import android.app.Activity
import android.content.Intent
import androidx.core.net.toUri
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.revenuecat.purchases.*
import com.revenuecat.purchases.models.StoreReplacementMode
import com.revenuecat.purchases.models.SubscriptionOption
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

private object Quiet : LogHandler {
    override fun v(tag: String, msg: String) {}
    override fun d(tag: String, msg: String) {}
    override fun i(tag: String, msg: String) {}
    override fun w(tag: String, msg: String) {}
    override fun e(tag: String, msg: String, throwable: Throwable?) {}
}

private fun CustomerInfo.sources() = subscriptionsByProductIdentifier.values.filter { it.isActive }
    .map { Source(it.store.name, it.productIdentifier, it.productPlanIdentifier, it.isSandbox) }

private fun CustomerInfo.summary(user: String) = buildString {
    appendLine("Original identity matches: " + (originalAppUserId == user))
    for (plan in plans) {
        val e = entitlements.all[plan]
        if (e == null) {
            appendLine("$plan • absent")
            continue
        }
        val source = Source(e.store.name, e.productIdentifier, e.productPlanIdentifier, e.isSandbox)
        appendLine("$plan • " + e.store.name + " • mapped=" + (source.plan == plan))
        appendLine("active=" + e.isActive + " sandbox=" + e.isSandbox + " renew=" + e.willRenew)
        appendLine("billingIssue=" + (e.billingIssueDetectedAt != null) + " expiry=" +
            (e.expirationDate?.toInstant() ?: "—"))
    }
    appendLine("Active subscription records: " + sources().size)
    sources().forEach { s ->
        appendLine(s.store + " • " + (s.plan?.let {
            if (s.store == "PLAY_STORE") fullId(it) else sku(it) + "_monthly"
        } ?: "unmapped"))
    }
}

private data class Offer(val option: SubscriptionOption, val price: String)
private data class Action(val label: String, val plan: String? = null, val mode: Mode? = null,
                          val sources: List<Source> = emptyList())

private class ProbeState : ViewModel() {
    var busy by mutableStateOf(false)
    var user by mutableStateOf<String?>(null)
    var info by mutableStateOf<CustomerInfo?>(null)
    var status by mutableStateOf("License testers only • verify Google test card")
    var offers by mutableStateOf<Map<String, Offer>>(emptyMap())
    var selected by mutableStateOf("A")
    var runId by mutableStateOf("")
    var pendingUser by mutableStateOf<String?>(null)
    var stage = ""
    fun matches() = user != null && Purchases.isConfigured && Purchases.sharedInstance.appUserID == user

    fun perform(operation: String, block: suspend () -> Unit) {
        if (busy) return
        busy = true
        stage = operation
        status = "Working…"
        info = null
        viewModelScope.launch {
            try {
                block()
            } catch (e: CancellationException) {
                throw e
            } catch (e: PurchasesException) {
                if (stage == "Purchase" && e.code == PurchasesErrorCode.PaymentPendingError) {
                    pendingUser = user
                    status = "Payment pending • do not retry"
                } else if (e.code == PurchasesErrorCode.PurchaseCancelledError) {
                    status = "Purchase cancelled • refresh"
                } else status = diagnostic(stage, e.code.code, e.code.name)
            } catch (_: Exception) {
                status = "$stage • local or identity check failed • refresh"
            } finally {
                busy = false
            }
        }
    }

    fun connect(activity: Activity, key: String) = perform("Connect") {
        offers = emptyMap()
        user = null
        val id = requireNotNull(identity(runId, selected))
        if (!Purchases.isConfigured) {
            require(key.startsWith("goog_") && key.length > 12)
            Purchases.logHandler = Quiet
            Purchases.configure(PurchasesConfiguration.Builder(activity.applicationContext, key)
                .appUserID(id).diagnosticsEnabled(false).automaticDeviceIdentifierCollectionEnabled(false)
                .showInAppMessagesAutomatically(false).build())
        } else if (Purchases.sharedInstance.appUserID != id) {
            Purchases.sharedInstance.awaitLogIn(id)
        }
        check(Purchases.sharedInstance.appUserID == id)
        user = id
        refresh("Connected")
    }

    suspend fun refresh(message: String): CustomerInfo {
        check(matches())
        stage = "$message / refresh"
        val latest = Purchases.sharedInstance.awaitCustomerInfo(CacheFetchPolicy.FETCH_CURRENT)
        check(matches())
        info = latest
        if (pendingUser == user && latest.sources().any { it.store == "PLAY_STORE" }) pendingUser = null
        status = "$message • identity verified"
        return latest
    }

    fun fetch() = perform("Catalog") {
        check(matches())
        offers = emptyMap()
        val products = Purchases.sharedInstance.awaitGetProducts(plans.map(::sku), ProductType.SUBS)
        check(matches())
        offers = plans.mapNotNull { plan ->
            val product = products.singleOrNull { it.id == fullId(plan) } ?: return@mapNotNull null
            val option = monthly(product.subscriptionOptions.orEmpty(), { it.id }, { it.isBasePlan })
                ?: return@mapNotNull null
            plan to Offer(option, product.price.formatted)
        }.toMap()
        refresh("Catalog " + offers.size + "/3")
    }

    fun mode(current: CustomerInfo, plan: String, parallel: Boolean): Mode {
        val active = current.sources()
        if (!eligible(active, current.activeSubscriptions.size, current.entitlements.active.keys,
                matches(), pendingUser != null)) return Mode.BLOCK
        return decide(active, plan, parallel)
    }

    fun confirm(activity: ComponentActivity, action: Action) = perform(action.label) {
        check(matches() && pendingUser == null)
        val rc = Purchases.sharedInstance
        val plan = action.plan
        if (plan == null) {
            rc.awaitRestore()
            refresh("Restore returned")
            return@perform
        }
        val current = refresh("Preflight")
        val mode = mode(current, plan, action.mode == Mode.PARALLEL)
        check(mode != Mode.BLOCK && mode == action.mode && current.sources() == action.sources)
        if (activity.isFinishing || activity.isDestroyed || !activity.hasWindowFocus()) {
            status = "No purchase started • return to foreground and refresh"
            return@perform
        }
        val params = PurchaseParams.Builder(activity, offers.getValue(plan).option)
        if (mode == Mode.UPGRADE || mode == Mode.DOWNGRADE) {
            params.oldProductId(sku(requireNotNull(current.sources().single().plan)))
                .replacementMode(if (mode == Mode.UPGRADE) StoreReplacementMode.CHARGE_FULL_PRICE
                    else StoreReplacementMode.DEFERRED)
        }
        stage = "Purchase"
        info = null
        rc.awaitPurchase(params.build())
        refresh("Purchase returned")
    }
}

class ProbeActivity : ComponentActivity() {
    private val model by viewModels<ProbeState> {
        androidx.lifecycle.viewmodel.viewModelFactory {
            addInitializer(ProbeState::class) { ProbeState() }
        }
    }
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        setContent { MaterialTheme { Surface { Panel(model) } } }
    }

    @Composable
    private fun Panel(m: ProbeState) {
        var key by remember { mutableStateOf("") }
        var confirm by remember { mutableStateOf<Action?>(null) }
        val free = !m.busy && confirm == null
        Column(Modifier.fillMaxSize().safeDrawingPadding().imePadding()
            .verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("FCA Billing Probe • internal only", style = MaterialTheme.typography.titleLarge)
            Text("Use a Play license tester. Cancel if the payment sheet does not show a test method.")
            if (!Purchases.isConfigured) {
                OutlinedTextField(key, { key = it.trim() }, enabled = free, singleLine = true,
                    label = { Text("Development Google SDK key") },
                    visualTransformation = PasswordVisualTransformation())
            }
            OutlinedTextField(m.runId, { m.runId = it.trim() }, enabled = free && !Purchases.isConfigured,
                singleLine = true, label = { Text("Synthetic run UUID") },
                visualTransformation = PasswordVisualTransformation())
            Row {
                for (account in listOf("A", "B", "C")) {
                    FilterChip(m.selected == account, {
                        m.selected = account
                        m.info = null
                        m.user = null
                        m.offers = emptyMap()
                        m.status = "Connect selected account"
                    }, { Text(account) }, enabled = free && m.pendingUser == null)
                }
            }
            Button({
                m.connect(this@ProbeActivity, key)
                key = ""
            }, enabled = free && m.pendingUser == null && identity(m.runId, m.selected) != null &&
                (Purchases.isConfigured || key.startsWith("goog_") && key.length > 12)) {
                Text("Connect / switch • " + m.selected)
            }
            Text(m.status)
            if (m.matches()) {
                if (m.pendingUser != null) Text("Pending • refresh only")
                Button({ m.perform("Refresh") { m.refresh("CustomerInfo refreshed") } }, enabled = free) {
                    Text("Refresh CustomerInfo")
                }
                m.info?.let { Text(it.summary(requireNotNull(m.user))) }
                Button({ m.fetch() }, enabled = free && m.pendingUser == null) { Text("Fetch products") }
                for ((plan, offer) in m.offers) {
                    val normal = m.info?.let { m.mode(it, plan, false) } ?: Mode.BLOCK
                    val parallel = m.info?.let { m.mode(it, plan, true) } ?: Mode.BLOCK
                    val mode = if (parallel == Mode.PARALLEL) parallel else normal
                    val title = (if (mode == Mode.PARALLEL) "P08 • TWO STORES" else mode.name) +
                        " • " + fullId(plan) + " • " + offer.price
                    Button({ confirm = Action(title, plan, mode, m.info?.sources().orEmpty()) },
                        enabled = free && mode != Mode.BLOCK) {
                        Text(title)
                    }
                }
                OutlinedButton({ confirm = Action("Restore purchases") },
                    enabled = free && m.pendingUser == null) { Text("Restore purchases") }
                OutlinedButton({
                    val url = "https://play.google.com/store/account/subscriptions?package=$packageName"
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, url.toUri()).setPackage("com.android.vending"))
                    } catch (_: android.content.ActivityNotFoundException) {
                        m.status = "Play Store unavailable"
                    }
                }, enabled = free) { Text("Manage in Google Play") }
            }
        }
        confirm?.let { action ->
            AlertDialog(onDismissRequest = { confirm = null },
                title = { Text(action.label) },
                text = { Text("Synthetic " + m.selected + " • Sandbox only. Verify the license tester and test payment method in Play. Never accept a real charge.") },
                confirmButton = { TextButton({
                    confirm = null
                    m.confirm(this@ProbeActivity, action)
                }, enabled = !m.busy) { Text("Continue") } },
                dismissButton = { TextButton({ confirm = null }) { Text("Cancel") } })
        }
    }
}
