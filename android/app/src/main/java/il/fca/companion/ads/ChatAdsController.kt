package il.fca.companion.ads

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.setValue
import il.fca.companion.ads.ChatAdsDiagnostics.Event
import java.time.Duration
import java.time.Instant
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

data class AdUnits(val appId: String, val unitId: String)
object AdIdentifiers {
    const val TEST_APP = "ca-app-pub-3940256099942544~3347511713"
    const val TEST_NATIVE = "ca-app-pub-3940256099942544/2247696110"
    const val TEST_VIDEO = "ca-app-pub-3940256099942544/1044960115"
    fun select(mode: String, flavor: String, commercialApproved: Boolean, app: String, unit: String): AdUnits? = when {
        flavor !in setOf("dev", "prod") -> null
        mode == "test" -> AdUnits(TEST_APP, TEST_NATIVE)
        mode == "commercial" && flavor == "prod" && commercialApproved -> AdUnits(app, unit)
        else -> null
    }
}
interface NativeAdHandle { fun destroy() }
interface NativeAdSource {
    /** One callback, on the main thread. Never retries. valid is rechecked before SDK IO. */
    fun load(units: AdUnits, valid: () -> Boolean, completed: (NativeAdHandle?) -> Unit)
}
interface ChatAdEvents {
    fun requestStarted(requestId: String)
    fun answerReady(requestId: String)
}
data class VisibleChatAd(val anchor: String, val opportunity: String, val deadline: Long, val handle: NativeAdHandle)

/** Activity/screen lifetime only. No persistence, frequency counter or message content. */
class ChatAdsController(
    private val gateway: ChatAdsGateway,
    private val source: NativeAdSource,
    private val scope: CoroutineScope,
    private val identity: () -> String?,
    private val consent: () -> Boolean,
    private val units: (String) -> AdUnits?,
    private val elapsed: () -> Long = android.os.SystemClock::elapsedRealtime,
) : ChatAdEvents {
    var visible by mutableStateOf<VisibleChatAd?>(null); private set
    var answerRevision by mutableLongStateOf(0L); private set
    private var active = false
    private var owner: String? = null
    private var generation = 0L
    private var policy: AdPolicy? = null
    private var sessionStart: Instant? = null
    private var work: Job? = null
    private var expiry: Job? = null
    private var loading = false
    private val started = mutableSetOf<String>()
    private val ready = mutableSetOf<String>()
    private val seen = mutableSetOf<String>()
    private val readyDeadlines = mutableMapOf<String, Long>()
    private val displayed = linkedMapOf<String, Long>()

    private fun diagnostic(event: Event) = ChatAdsDiagnostics.record(event, generation)

    fun enter() {
        leave()
        owner = identity() ?: run { diagnostic(Event.NO_IDENTITY); return }
        active = true
        diagnostic(Event.SESSION_ENTER)
        refresh()
    }
    fun leave() {
        diagnostic(Event.SESSION_LEAVE)
        active = false; generation++
        work?.cancel(); work = null; loading = false
        started.clear(); ready.clear(); seen.clear(); readyDeadlines.clear(); displayed.clear(); sessionStart = null; policy = null; owner = null
        clearVisible()
    }
    private fun current(g: Long) = active && generation == g && owner != null && identity() == owner
    private fun clearVisible() {
        expiry?.cancel(); expiry = null
        val old = visible; visible = null
        runCatching { old?.handle?.destroy() }
    }
    fun retainAnchors(anchors: Set<String>) { if (visible?.anchor?.let { it !in anchors } == true) clearVisible() }
    private fun discardDisplayed() {
        displayed.keys.forEach { ready.remove(it); started.remove(it); readyDeadlines.remove(it) }
        displayed.clear()
    }
    private fun disable() { policy = null; discardDisplayed(); clearVisible() }
    fun consentChanged() {
        // Also discard old-consent asynchronous loads; never queue missed opportunities.
        if (active) enter() else clearVisible()
    }
    fun refresh() {
        if (!active) { diagnostic(Event.REFRESH_INACTIVE); return }
        if (work?.isActive == true) { diagnostic(Event.REFRESH_BUSY); return }
        val g = generation
        launchWork(g) { readPolicy(g) }
    }
    private suspend fun readPolicy(g: Long): AdPolicy? {
        fun diagnostic(event: Event) = ChatAdsDiagnostics.record(event, g)
        diagnostic(Event.POLICY_START)
        return try {
            val value = gateway.policy(owner ?: run { diagnostic(Event.POLICY_NO_OWNER); return null })
            if (!current(g)) { diagnostic(Event.POLICY_STALE); return null }
            if (value == null || units(value.mode) == null) { diagnostic(Event.POLICY_DISABLED); disable(); return null }
            if (policy?.let { it.mode != value.mode || it.version != value.version || it.permitSeconds != value.permitSeconds } == true) {
                discardDisplayed(); clearVisible()
            }
            policy = value
            // Conservative boundary: requests sent before the first server clock are missed.
            if (sessionStart == null) sessionStart = value.serverTime
            if (!consent()) { discardDisplayed(); clearVisible() }
            diagnostic(Event.POLICY_ACCEPTED)
            value
        } catch (e: CancellationException) { diagnostic(Event.POLICY_CANCELLED); throw e }
        catch (_: Exception) { diagnostic(Event.POLICY_ERROR); if (current(g)) disable(); null }
    }
    override fun requestStarted(requestId: String) {
        if (active && identity() == owner && seen.add(requestId)) { started.add(requestId); diagnostic(Event.REQUEST_ACCEPTED) }
        else diagnostic(Event.REQUEST_IGNORED)
    }
    override fun answerReady(requestId: String) {
        if (active && requestId in started && ready.add(requestId)) {
            readyDeadlines[requestId] = elapsed() + minOf(300_000L, (policy?.permitSeconds ?: 300) * 1000L)
            answerRevision++; diagnostic(Event.ANSWER_ACCEPTED)
        }
    }
    /** Called after the answer and its proposal group have entered composition. */
    fun answerDisplayed(requestId: String) {
        // Composition/history repeats are not new opportunities and need no repeated log.
        if (requestId !in ready || requestId !in started || requestId in displayed) return
        if (!active) return
        displayed[requestId] = readyDeadlines[requestId] ?: return
        if (loading) diagnostic(Event.WAIT_LOADING)
        else if (work?.isActive == true) diagnostic(Event.WAIT_WORK)
        drainDisplayed()
    }
    private fun launchWork(g: Long, block: suspend () -> Unit) {
        // Assign before starting, including with Main.immediate and synchronous gateways.
        val job = scope.launch(start = CoroutineStart.LAZY) {
            try { block() }
            finally {
                if (generation == g) { work = null; drainDisplayed() }
            }
        }
        work = job
        job.start()
    }
    private fun drainDisplayed() {
        if (!active || loading || work?.isActive == true) return
        if (!current(generation)) { discardDisplayed(); return }
        val next = displayed.entries.firstOrNull() ?: return
        val requestId = next.key
        val deadline = next.value
        displayed.remove(requestId)
        ready.remove(requestId); started.remove(requestId); readyDeadlines.remove(requestId)
        val g = generation
        launchWork(g) {
            fun diagnostic(event: Event) = ChatAdsDiagnostics.record(event, g)
            if (elapsed() >= deadline) { diagnostic(Event.SKIP_EXPIRED); return@launchWork }
            val p = readPolicy(g) ?: run { diagnostic(Event.SKIP_POLICY); return@launchWork }
            if (!current(g)) { diagnostic(Event.SKIP_STALE); return@launchWork }
            if (!consent()) { diagnostic(Event.SKIP_CONSENT); return@launchWork }
            if (elapsed() >= deadline) { diagnostic(Event.SKIP_EXPIRED); return@launchWork }
            val start = sessionStart ?: run { diagnostic(Event.SKIP_SESSION); return@launchWork }
            val requestAt = elapsed()
            try {
                diagnostic(Event.CLAIM_START)
                val claim = gateway.claim(owner!!, requestId, start)
                diagnostic(when (claim.status) {
                    "granted" -> Event.CLAIM_GRANTED
                    "not_due" -> Event.CLAIM_NOT_DUE
                    "already_consumed" -> Event.CLAIM_ALREADY_CONSUMED
                    "expired" -> Event.CLAIM_EXPIRED
                    "disabled" -> Event.CLAIM_DISABLED
                    "unavailable" -> Event.CLAIM_UNAVAILABLE
                    else -> Event.CLAIM_UNKNOWN
                })
                if (!current(g)) { diagnostic(Event.SKIP_STALE); return@launchWork }
                if (claim.status in setOf("disabled", "unavailable")) { disable(); return@launchWork }
                val grant = claim.permit ?: return@launchWork
                if (grant.version != p.version || grant.mode != p.mode || grant.anchor != requestId) {
                    diagnostic(Event.PERMIT_MISMATCH); disable(); return@launchWork
                }
                val duration = Duration.between(grant.serverTime, grant.expiresAt).toMillis()
                if (duration !in 1..minOf(300_000L, p.permitSeconds * 1000L)) { diagnostic(Event.PERMIT_DURATION); disable(); return@launchWork }
                // Subtract the entire HTTP round-trip; wall-clock changes cannot extend a permit.
                val deadline = requestAt + duration
                val selected = units(p.mode) ?: run { diagnostic(Event.SKIP_UNITS); return@launchWork }
                fun valid() = current(g) && consent() && policy?.version == p.version &&
                    policy?.mode == p.mode && elapsed() < deadline
                if (!valid()) { diagnostic(Event.SKIP_INVALID); return@launchWork }
                loading = true
                diagnostic(Event.LOAD_START)
                source.load(selected, ::valid) { handle ->
                    try {
                        if (generation == g) loading = false
                        if (handle == null) { diagnostic(Event.LOAD_EMPTY); return@load } // Existing ad retains its original deadline.
                        if (!valid()) { diagnostic(Event.LOAD_STALE); runCatching { handle.destroy() }; return@load }
                        clearVisible()
                        visible = VisibleChatAd(requestId, grant.opportunity, deadline, handle)
                        diagnostic(Event.LOAD_VISIBLE)
                        expiry = scope.launch { delay((deadline - elapsed()).coerceAtLeast(0)); clearVisible() }
                    } finally { if (generation == g) drainDisplayed() }
                }
            } catch (e: CancellationException) { diagnostic(Event.OPPORTUNITY_CANCELLED); throw e }
            catch (_: Exception) { diagnostic(Event.OPPORTUNITY_ERROR); if (current(g)) { loading = false; disable() } }
        }
    }
}
