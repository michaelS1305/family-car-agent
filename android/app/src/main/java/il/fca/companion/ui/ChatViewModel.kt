package il.fca.companion.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import il.fca.companion.net.*
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

data class PendingChatRequest(val owner: String, val requestId: String, val message: String, val family: Long = 0, val upgraded: Boolean = false, val decision: String? = null, val startedAt: String? = null, val automaticAttempts: Int = 0, val retryAt: Long = 0, val lookupOnly: Boolean = false, val retryFailedAttempt:Int? = null)
data class ChatDisplayMessage(val message: ChatMessage, val delivery: Delivery) {
    enum class Delivery { PENDING, COMPLETED, FAILED }
}
data class ChatState(
    val aiConsent: AIConsent? = null,
    val consentBusy: Boolean = false,
    val consentError: Boolean = false,
    val networkAvailable: Boolean = true,
    val quota:ChatQuota?=null,
    val quotaLoading:Boolean=false,
    val quotaStale:Boolean=false,
    val nextCursor: String? = null,
    val recoveryEnabled: Boolean = false,
    val agentEnabled: Boolean = false,
    val proposals: List<ChatProposal> = emptyList(),
    val historyLoaded: Boolean = false,
    val messages: List<ChatDisplayMessage> = emptyList(),
    val historyLoading: Boolean = false,
    val historyError: ChatFailure? = null,
    val sending: Boolean = false,
    val pendingRequest: PendingChatRequest? = null,
    val error: ChatFailure? = null,
    val retryNotBefore: Long? = null,
    val lastLiveReply: String? = null,
)

internal fun ChatState.offersRetry(message: ChatDisplayMessage): Boolean =
    message.message.role == "user" && message.delivery == ChatDisplayMessage.Delivery.FAILED &&
        ((pendingRequest?.requestId == message.message.requestId && pendingRequest?.decision == null && error?.retryable == true) ||
        (pendingRequest == null && message.message.safeRetry != null))

/** Main-thread presentation and durable, owner-scoped recovery.
 * activeOwner must match BOTH SessionStore.owner() and LocalStore.activeOwner().
 */
class ChatViewModel(
    private val gateway: ChatGateway,
    private val activeOwner: () -> String?,
    private val uuid: () -> String = { UUID.randomUUID().toString() },
    private val now: () -> Long = System::currentTimeMillis,
    private val testScope: CoroutineScope? = null,
    private val activeFamily: () -> Long? = { 0L },
    private val pendingStore: ChatPendingStore? = null,
    private val timerScope: CoroutineScope? = null,
) : ViewModel() {
    var state by mutableStateOf(ChatState()); private set
    private var owner: String? = null
    private var family: Long? = null
    private var generation = 0L
    private var serverOffset = 0L
    private var foreground = false
    var adEvents: il.fca.companion.ads.ChatAdEvents? = null
    private var responseRevision = 0L
    private val timers get() = timerScope ?: viewModelScope
    private var autoJob: kotlinx.coroutines.Job? = null
    private var quotaDirty=false
    private var quotaJob:kotlinx.coroutines.Job?=null
    private var quotaReset:kotlinx.coroutines.Job?=null
    private var historyJob: kotlinx.coroutines.Job? = null
    private var expiryJob: kotlinx.coroutines.Job? = null
    var ownerGeneration by mutableStateOf(0L); private set
    private val scope get() = testScope ?: viewModelScope

    fun activateOwner() {
        val current = activeOwner()
        if (current != owner || family != activeFamily()) {
            autoJob?.cancel(); historyJob?.cancel(); expiryJob?.cancel();quotaJob?.cancel();quotaReset?.cancel()
            generation++
            ownerGeneration = generation
            owner = current; family = activeFamily()
            state = ChatState(networkAvailable = state.networkAvailable); serverOffset=0;responseRevision=0;quotaDirty=false
            if (current != null && family != null) {
                try {
                    pendingStore?.read(current, family!!)?.let { pending ->
                        state = ChatState(networkAvailable = state.networkAvailable, historyLoaded = true, pendingRequest = pending, error = ChatFailure.uncertain(),
                            messages = if (pending.decision != null || pending.message.isEmpty()) emptyList() else listOf(ChatDisplayMessage(ChatMessage(pending.requestId, "user", pending.message,
                                (pending.startedAt ?: Instant.ofEpochMilli(now()).toString()), "processing"), ChatDisplayMessage.Delivery.FAILED)))
                    }
                } catch (_: Exception) { state = ChatState(networkAvailable = state.networkAvailable, historyError = ChatFailure.uncertain()) }
            }
        }
    }
    fun refreshConsent(decision:String?=null) {
        activateOwner();val current=owner ?: return
        if(state.consentBusy) return
        val previous=state.aiConsent
        if(decision!=null && previous==null) return
        val version=generation
        state=state.copy(consentBusy=true,consentError=false)
        scope.launch {
            try {
                val result=gateway.aiConsent(current,decision,previous)
                if(valid(current,version)) state=state.copy(aiConsent=result,consentBusy=false,consentError=false)
            } catch(e:CancellationException) { throw e }
            catch(_:Exception) { if(valid(current,version)) state=state.copy(aiConsent=null,consentBusy=false,consentError=true) }
        }
    }
    fun enter() { foreground=true;refreshQuota(); activateOwner();refreshConsent(); expireVisible(); loadHistory() }
    fun background() { quotaReset?.cancel();foreground=false;autoJob?.cancel();autoJob=null;expiryJob?.cancel() }
    fun networkChanged(available: Boolean) { state = state.copy(networkAvailable = available) }
    fun connected() { foreground=true; activateOwner();refreshQuota();refreshConsent(); if(state.historyLoaded) resumeAutomatic(true) }
    private fun lookupRequired(request:PendingChatRequest):Boolean = request.lookupOnly || request.startedAt?.let {
        val age=now()+serverOffset-Instant.parse(it).toEpochMilli();age>=3600000 || age<0
    } ?: true
    private fun resumeAutomatic(allowLookup:Boolean=false) {
        val request = state.pendingRequest ?: return
        val query=lookupRequired(request)
        // Exhausted transport retries do not authorize closing an absent server request.
        if (!query && (request.automaticAttempts>=3 || state.error?.code=="AI_CONSENT_REQUIRED")) return
        if (!foreground || !state.recoveryEnabled || state.sending || (query && !allowLookup) || autoJob?.isActive == true) return
        autoJob = timers.launch {
            kotlinx.coroutines.delay((maxOf(request.retryAt, now()+2000)-now()).coerceAtLeast(0))
            if (!foreground || state.pendingRequest != request || state.sending || activeOwner()!=request.owner) return@launch
            val next=if(query) request else request.copy(automaticAttempts=request.automaticAttempts+1)
            try { pendingStore?.save(next) } catch (_:Exception) { return@launch }
            state=state.copy(pendingRequest=next)
            autoJob=null
            submit(next,query)
        }
    }
    fun refreshQuota(afterRequest:Boolean=false) {
        activateOwner();val current=owner ?: return
        if(state.quotaLoading) { quotaDirty=quotaDirty || afterRequest;return }
        val version=generation;quotaDirty=false;state=state.copy(quotaLoading=true)
        quotaJob=scope.launch {
            try {
                val value=gateway.quota(current)
                if(!valid(current,version)) return@launch
                state=state.copy(quota=value,quotaLoading=false,quotaStale=false)
                quotaReset?.cancel()
                val wait=minOf(Instant.parse(value.daily.resetAt),Instant.parse(value.monthly.resetAt)).toEpochMilli()-Instant.parse(value.serverTime).toEpochMilli()
                if(foreground && wait>0) quotaReset=timers.launch { kotlinx.coroutines.delay(wait);refreshQuota() }
            } catch(e:CancellationException) { throw e }
            catch(_:Exception) { if(valid(current,version)) state=state.copy(quotaLoading=false,quotaStale=true) }
            if(valid(current,version) && quotaDirty) refreshQuota()
        }
    }
    fun expireVisible() {
        if(!state.sending) state.pendingRequest?.let { old ->
            try { pendingStore?.read(old.owner,old.family)?.let { refreshed -> state=state.copy(pendingRequest=refreshed) } }
            catch (_:Exception) { state=state.copy(error=ChatFailure.uncertain()) }
        }
        val cutoff=now()+serverOffset-168L*3600000
        val rows=state.messages.filter { Instant.parse(it.message.timestamp).toEpochMilli() >= cutoff }
        val ids=rows.filter { it.message.role=="assistant" }.map { it.message.requestId }.toSet()
        state=state.copy(messages=rows,proposals=state.proposals.filter { it.originRequestId in ids })
        expiryJob?.cancel()
        val historyDelay=rows.minOfOrNull { Instant.parse(it.message.timestamp).toEpochMilli()-cutoff+1 }
        val localDelay=state.pendingRequest?.takeIf { it.message.isNotEmpty() }?.startedAt?.let {
            Instant.parse(it).toEpochMilli()+30L*86400000-now()+1
        }
        if(foreground) listOfNotNull(historyDelay,localDelay).minOrNull()?.let { wait ->
            expiryJob=timers.launch { kotlinx.coroutines.delay(wait.coerceAtLeast(1000));expireVisible() }
        }
    }
    private fun mergeCards(incoming: List<ChatProposal>): List<ChatProposal> =
        (state.proposals+incoming).groupBy { it.id }.values.map { cards ->
            cards.reduce { a,b -> if(a.revision==b.revision && a.state!="pending" && b.state=="pending") a else b }
        }
    private fun valid(expected: String, version: Long): Boolean {
        activateOwner()
        return owner == expected && generation == version
    }
    fun loadHistory() = loadPage(false)
    fun loadOlder() = loadPage(true)
    private fun loadPage(older:Boolean) {
        activateOwner()
        val current=owner ?: return
        if (state.historyLoading || older && state.nextCursor==null) return
        val version=generation
        val responses=responseRevision
        val cursor=if(older) state.nextCursor else null
        state=state.copy(historyLoading=true,historyError=null)
        historyJob=scope.launch {
            try {
                val enabled=gateway.agentEnabled(current)
                val page=gateway.page(current,cursor)
                if (!valid(current,version)) return@launch
                page.serverTime?.let { serverOffset=Instant.parse(it).toEpochMilli()-now() }
                val incoming=page.messages.map { ChatDisplayMessage(it,when(it.requestStatus) { "failed" -> ChatDisplayMessage.Delivery.FAILED; "processing" -> ChatDisplayMessage.Delivery.PENDING; else -> ChatDisplayMessage.Delivery.COMPLETED }) }
                val merged=(if(older) incoming+state.messages else state.messages+incoming)
                    .associateBy { it.message.requestId+":"+it.message.role }.values.sortedWith(compareBy<ChatDisplayMessage> { Instant.parse(it.message.timestamp) }.thenBy { it.message.sequence ?: Long.MAX_VALUE }.thenBy { if(it.message.role=="user") 0 else 1 })
                state=state.copy(messages=merged,proposals=if(responses==responseRevision) mergeCards(page.proposals) else (page.proposals+state.proposals).associateBy { it.id }.values.toList(),
                    historyLoading=false,historyLoaded=true,agentEnabled=enabled,recoveryEnabled=page.serverTime!=null,
                    nextCursor=page.nextCursor)
                expireVisible();resumeAutomatic(true)
            } catch(e:CancellationException) { throw e }
            catch(e:Exception) { if(valid(current,version)) state=state.copy(historyLoading=false,historyError=e as? ChatFailure ?: ChatFailure.uncertain()) }
        }
    }
    fun sendMessage(text: String): Boolean {
        activateOwner()
        val current = owner ?: return false
        if (state.aiConsent?.allowed!=true || state.consentBusy || !state.networkAvailable || state.quota?.blocked==true || family == null || state.historyError != null || state.sending || state.historyLoading || state.pendingRequest != null) return false
        val message = text.trim()
        // Backend counts Unicode code points, not UTF-16 code units.
        if (message.codePointCount(0, message.length) !in 1..4000) {
            state = state.copy(error = ChatFailure(ChatFailure.Kind.VALIDATION, code = "INVALID_MESSAGE"))
            return false
        }
        val request = PendingChatRequest(current, uuid(), message, family!!, state.agentEnabled, startedAt=Instant.ofEpochMilli(now()+serverOffset).toString())
        try { pendingStore?.save(request) }
        catch (_: Exception) { state = state.copy(error = ChatFailure.uncertain()); return false }
        state = state.copy(messages = state.messages + ChatDisplayMessage(
            ChatMessage(request.requestId, "user", message, Instant.ofEpochMilli(now()).toString(), "processing"),
            ChatDisplayMessage.Delivery.PENDING), pendingRequest = request)
        runCatching { adEvents?.requestStarted(request.requestId) }
        submit(request)
        return true
    }
    fun canRetryMessage(id:String):Boolean {
        val row=state.messages.find { it.message.requestId==id && state.offersRetry(it) } ?: return false
        if(state.sending || now()<(state.retryNotBefore ?: 0)) return false
        if(state.pendingRequest!=null) return state.pendingRequest?.requestId==id
        return row.message.safeRetry?.let { now()+serverOffset<Instant.parse(it.expiresAt).toEpochMilli() } == true
    }
    fun retryMessage(id:String):Boolean {
        activateOwner()
        if(!canRetryMessage(id)) return false
        if(state.pendingRequest!=null) return if(state.pendingRequest?.requestId==id) retryPendingRequest() else false
        val row=state.messages.find { it.message.requestId==id && state.offersRetry(it) } ?: return false
        val offer=row.message.safeRetry ?: return false
        if(state.sending || now()+serverOffset>=Instant.parse(offer.expiresAt).toEpochMilli()) return false
        val current=owner ?: return false
        val request=PendingChatRequest(current,id,row.message.content,family ?: return false,true,
            startedAt=offer.startedAt,retryFailedAttempt=offer.attempt)
        try { pendingStore?.save(request) } catch (_:Exception) { return false }
        state=state.copy(pendingRequest=request)
        runCatching { adEvents?.requestStarted(id) }
        submit(request)
        return true
    }
    fun retryPendingRequest(): Boolean {
        activateOwner()
        val request = state.pendingRequest ?: return false
        if (state.sending || state.error?.retryable != true || now() < (state.retryNotBefore ?: 0)) return false
        submit(request)
        return true
    }
    fun decide(proposal: ChatProposal, approve: Boolean): Boolean {
        activateOwner()
        val current = owner ?: return false
        val currentFamily = family ?: return false
        if (!state.agentEnabled || state.sending || state.pendingRequest != null || proposal.state != "pending" || proposal !in state.proposals) return false
        val decision = org.json.JSONObject().put("proposal_id", proposal.id).put("revision", proposal.revision)
            .put("decision", if (approve) "approve" else "cancel").toString()
        val request = PendingChatRequest(current, uuid(), if (approve) "אישור הפעולה" else "ביטול ההצעה", currentFamily, true, decision, startedAt=Instant.ofEpochMilli(now()+serverOffset).toString())
        try { pendingStore?.save(request) }
        catch (_: Exception) { state = state.copy(error = ChatFailure.uncertain()); return false }
        state = state.copy(pendingRequest = request)
        submit(request); return true
    }
    private fun mark(request: PendingChatRequest, delivery: ChatDisplayMessage.Delivery) = state.messages.map {
        if (it.message.requestId == request.requestId && it.message.role == "user") it.copy(delivery = delivery) else it
    }
    private fun submit(request: PendingChatRequest, queryOnly:Boolean=false) {
        val version = generation
        state = state.copy(sending = true, error = null, retryNotBefore = null,
            messages = mark(request, ChatDisplayMessage.Delivery.PENDING))
        scope.launch {
            try {
                val reply = if (queryOnly || lookupRequired(request))
                    gateway.resolve(request) else gateway.submit(request)
                if (!valid(request.owner, version)) return@launch
                if (reply.requestId != request.requestId || reply.assistant.requestId != request.requestId ||
                    reply.assistant.role != "assistant") throw ChatFailure.uncertain()
                pendingStore?.complete(request)
                responseRevision++;refreshQuota(true)
                val completed = mark(request, ChatDisplayMessage.Delivery.COMPLETED).map {
                    if (it.message.requestId == request.requestId) it.copy(message = it.message.copy(requestStatus = "completed")) else it
                }
                state = state.copy(messages = if (request.decision == null && reply.assistant.content.isNotEmpty()) completed + ChatDisplayMessage(reply.assistant, ChatDisplayMessage.Delivery.COMPLETED) else completed,
                    lastLiveReply = request.requestId.takeIf { request.decision == null && reply.assistant.content.isNotEmpty() },
                    proposals = state.proposals.filterNot { old -> reply.proposals.any { it.id == old.id } } + reply.proposals,
                    pendingRequest = null, error = null, retryNotBefore = null)
                if (request.decision == null && reply.assistant.content.isNotEmpty())
                    runCatching { adEvents?.answerReady(request.requestId) }
                if (valid(request.owner, version)) { state = state.copy(sending = false); loadHistory() }
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) {
                if (!valid(request.owner, version)) return@launch
                var failure = e as? ChatFailure ?: ChatFailure.uncertain()
                refreshQuota(true)
                if (failure.kind == ChatFailure.Kind.AUTH) failure = ChatFailure.uncertain()
                if(failure.code=="AI_CONSENT_REQUIRED") { state=state.copy(aiConsent=null);refreshConsent() }
                if (!failure.retryable) {
                    try { pendingStore?.complete(request) }
                    catch (_: Exception) { failure = ChatFailure.uncertain() }
                }
                val retained=request.copy(retryAt=now()+(failure.retryAfterSeconds?.times(1000) ?: 0L))
                if(failure.retryable) try { pendingStore?.save(retained) } catch (_:Exception) { state=state.copy(sending=false,error=ChatFailure.uncertain());return@launch }
                state = state.copy(sending = false, error = failure,
                    messages = mark(request, ChatDisplayMessage.Delivery.FAILED).map { row -> if(row.message.requestId==request.requestId && row.message.role=="user") row.copy(message=row.message.copy(safeRetry=failure.safeRetry)) else row },
                    pendingRequest = if (failure.retryable) retained else null,
                    retryNotBefore = retained.retryAt)
                if(failure.retryable && state.recoveryEnabled && !queryOnly) resumeAutomatic()
                if(!failure.retryable) loadHistory()
            }
        }
    }
}

internal fun chatTimeline(messages: List<ChatDisplayMessage>, proposals: List<ChatProposal>): List<ChatDisplayMessage> {
    return messages
}
