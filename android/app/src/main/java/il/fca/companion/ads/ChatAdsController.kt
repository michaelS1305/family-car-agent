package il.fca.companion.ads

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.setValue
import java.time.Duration
import java.time.Instant
import kotlinx.coroutines.CancellationException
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

    fun enter() {
        leave()
        owner = identity() ?: return
        active = true
        refresh()
    }
    fun leave() {
        active = false; generation++
        work?.cancel(); work = null; loading = false
        started.clear(); ready.clear(); sessionStart = null; policy = null; owner = null
        clearVisible()
    }
    private fun current(g: Long) = active && generation == g && owner != null && identity() == owner
    private fun clearVisible() {
        expiry?.cancel(); expiry = null
        val old = visible; visible = null
        runCatching { old?.handle?.destroy() }
    }
    fun retainAnchors(anchors: Set<String>) { if (visible?.anchor?.let { it !in anchors } == true) clearVisible() }
    private fun disable() { policy = null; clearVisible() }
    fun consentChanged() {
        // Also discard old-consent asynchronous loads; never queue missed opportunities.
        if (active) enter() else clearVisible()
    }
    fun refresh() {
        if (!active || work?.isActive == true) return
        val g = generation
        work = scope.launch { readPolicy(g) }
    }
    private suspend fun readPolicy(g: Long): AdPolicy? {
        return try {
            val value = gateway.policy(owner ?: return null)
            if (!current(g)) return null
            if (value == null || units(value.mode) == null) { disable(); return null }
            if (policy?.let { it.mode != value.mode || it.version != value.version || it.permitSeconds != value.permitSeconds } == true) {
                clearVisible()
            }
            policy = value
            // Conservative boundary: requests sent before the first server clock are missed.
            if (sessionStart == null) sessionStart = value.serverTime
            if (!consent()) clearVisible()
            value
        } catch (e: CancellationException) { throw e }
        catch (_: Exception) { if (current(g)) disable(); null }
    }
    override fun requestStarted(requestId: String) {
        if (active && identity() == owner) started.add(requestId)
    }
    override fun answerReady(requestId: String) {
        if (active && requestId in started && ready.add(requestId)) answerRevision++
    }
    /** Called after the answer and its proposal group have entered composition. */
    fun answerDisplayed(requestId: String) {
        if (!ready.remove(requestId) || !started.remove(requestId)) return
        // Consume locally even if busy/off/no consent: no delayed replay of opportunities.
        if (!active) return
        if (loading || work?.isActive == true) { refresh(); return }
        val g = generation
        work = scope.launch {
            val p = readPolicy(g) ?: return@launch
            if (!current(g) || !consent()) return@launch
            val start = sessionStart ?: return@launch
            val requestAt = elapsed()
            try {
                val claim = gateway.claim(owner!!, requestId, start)
                if (!current(g)) return@launch
                if (claim.status in setOf("disabled", "unavailable")) { disable(); return@launch }
                val grant = claim.permit ?: return@launch
                if (grant.version != p.version || grant.mode != p.mode || grant.anchor != requestId) {
                    disable(); return@launch
                }
                val duration = Duration.between(grant.serverTime, grant.expiresAt).toMillis()
                if (duration !in 1..minOf(300_000L, p.permitSeconds * 1000L)) { disable(); return@launch }
                // Subtract the entire HTTP round-trip; wall-clock changes cannot extend a permit.
                val deadline = requestAt + duration
                val selected = units(p.mode) ?: return@launch
                fun valid() = current(g) && consent() && policy?.version == p.version &&
                    policy?.mode == p.mode && elapsed() < deadline
                if (!valid()) return@launch
                loading = true
                source.load(selected, ::valid) { handle ->
                    if (generation == g) loading = false
                    if (handle == null) return@load // Existing ad retains its original deadline.
                    if (!valid()) { runCatching { handle.destroy() }; return@load }
                    clearVisible()
                    visible = VisibleChatAd(requestId, grant.opportunity, deadline, handle)
                    expiry = scope.launch { delay((deadline - elapsed()).coerceAtLeast(0)); clearVisible() }
                }
            } catch (e: CancellationException) { throw e }
            catch (_: Exception) { if (current(g)) { loading = false; disable() } }
        }
    }
}
