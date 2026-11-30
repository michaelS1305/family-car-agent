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

data class PendingChatRequest(val owner: String, val requestId: String, val message: String, val family: Long = 0, val upgraded: Boolean = false, val decision: String? = null)
data class ChatDisplayMessage(val message: ChatMessage, val delivery: Delivery) {
    enum class Delivery { PENDING, COMPLETED, FAILED }
}
data class ChatState(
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
)

/** Main-thread actions; memory only. Phase 2 must call activateOwner on session changes.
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
) : ViewModel() {
    var state by mutableStateOf(ChatState()); private set
    private var owner: String? = null
    private var family: Long? = null
    private var generation = 0L
    var ownerGeneration by mutableStateOf(0L); private set
    private val scope get() = testScope ?: viewModelScope

    fun activateOwner() {
        val current = activeOwner()
        if (current != owner || family != activeFamily()) {
            generation++
            ownerGeneration = generation
            owner = current; family = activeFamily()
            state = ChatState()
            if (current != null && family != null) {
                try {
                    pendingStore?.read(current, family!!)?.let { pending ->
                        state = ChatState(historyLoaded = true, pendingRequest = pending, error = ChatFailure.uncertain(),
                            messages = if (pending.decision != null) emptyList() else listOf(ChatDisplayMessage(ChatMessage(pending.requestId, "user", pending.message,
                                Instant.ofEpochMilli(now()).toString(), "processing"), ChatDisplayMessage.Delivery.FAILED)))
                    }
                } catch (_: Exception) { state = ChatState(historyError = ChatFailure.uncertain()) }
            }
        }
    }
    fun enter() {
        activateOwner()
        val pending = state.pendingRequest
        if (pending?.decision != null && state.proposals.isEmpty() && !state.historyLoading) {
            val version = generation
            state = state.copy(historyLoading = true)
            scope.launch {
                try {
                    val cards = gateway.proposals(pending.owner)
                    if (valid(pending.owner,version) && state.pendingRequest == pending && !state.sending)
                        state = state.copy(proposals = cards)
                } catch (e: CancellationException) { throw e }
                catch (_: Exception) { /* The exact durable decision remains retryable. */ }
                finally { if (valid(pending.owner,version)) state = state.copy(historyLoading = false) }
            }
        }
        if (!state.historyLoaded && !state.historyLoading && state.historyError == null) loadHistory()
    }
    private fun valid(expected: String, version: Long): Boolean {
        activateOwner()
        return owner == expected && generation == version
    }
    fun loadHistory() {
        activateOwner()
        val current = owner ?: return
        // Never overwrite an optimistic/uncertain request with a truncated history window.
        if (state.sending || state.historyLoading || state.pendingRequest != null) return
        try {
            family?.let { pendingStore?.read(current, it) }?.let { pending ->
                state = state.copy(historyLoaded = true, historyError = null, pendingRequest = pending, error = ChatFailure.uncertain(),
                    messages = if (pending.decision != null) emptyList() else listOf(ChatDisplayMessage(ChatMessage(pending.requestId, "user", pending.message,
                        Instant.ofEpochMilli(now()).toString(), "processing"), ChatDisplayMessage.Delivery.FAILED)))
                return
            }
        } catch (_: Exception) { state = state.copy(historyError = ChatFailure.uncertain()); return }
        val version = generation
        state = state.copy(historyLoading = true, historyError = null)
        scope.launch {
            try {
                val rows = gateway.history(current)
                val enabled = gateway.agentEnabled(current)
                val cards = if (enabled) gateway.proposals(current) else emptyList()
                if (valid(current, version)) state = state.copy(messages = rows.map {
                    ChatDisplayMessage(it, if (it.requestStatus == "failed") ChatDisplayMessage.Delivery.FAILED
                    else ChatDisplayMessage.Delivery.COMPLETED)
                }, historyLoading = false, historyLoaded = true, agentEnabled = enabled, proposals = cards)
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) {
                if (valid(current, version)) state = state.copy(historyLoading = false,
                    historyError = e as? ChatFailure ?: ChatFailure.uncertain())
            }
        }
    }
    fun sendMessage(text: String): Boolean {
        activateOwner()
        val current = owner ?: return false
        if (family == null || state.historyError != null || state.sending || state.historyLoading || state.pendingRequest != null) return false
        val message = text.trim()
        // Backend counts Unicode code points, not UTF-16 code units.
        if (message.codePointCount(0, message.length) !in 1..4000) {
            state = state.copy(error = ChatFailure(ChatFailure.Kind.VALIDATION, code = "INVALID_MESSAGE"))
            return false
        }
        val request = PendingChatRequest(current, uuid(), message, family!!, state.agentEnabled)
        try { pendingStore?.save(request) }
        catch (_: Exception) { state = state.copy(error = ChatFailure.uncertain()); return false }
        state = state.copy(messages = state.messages + ChatDisplayMessage(
            ChatMessage(request.requestId, "user", message, Instant.ofEpochMilli(now()).toString(), "processing"),
            ChatDisplayMessage.Delivery.PENDING), pendingRequest = request)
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
        val request = PendingChatRequest(current, uuid(), if (approve) "אישור הפעולה" else "ביטול ההצעה", currentFamily, true, decision)
        try { pendingStore?.save(request) }
        catch (_: Exception) { state = state.copy(error = ChatFailure.uncertain()); return false }
        state = state.copy(pendingRequest = request)
        submit(request); return true
    }
    private fun mark(request: PendingChatRequest, delivery: ChatDisplayMessage.Delivery) = state.messages.map {
        if (it.message.requestId == request.requestId && it.message.role == "user") it.copy(delivery = delivery) else it
    }
    private fun submit(request: PendingChatRequest) {
        val version = generation
        state = state.copy(sending = true, error = null, retryNotBefore = null,
            messages = mark(request, ChatDisplayMessage.Delivery.PENDING))
        scope.launch {
            try {
                val reply = gateway.submit(request)
                if (!valid(request.owner, version)) return@launch
                if (reply.requestId != request.requestId || reply.assistant.requestId != request.requestId ||
                    reply.assistant.role != "assistant") throw ChatFailure.uncertain()
                pendingStore?.complete(request)
                val completed = mark(request, ChatDisplayMessage.Delivery.COMPLETED).map {
                    if (it.message.requestId == request.requestId) it.copy(message = it.message.copy(requestStatus = "completed")) else it
                }
                state = state.copy(messages = if (request.decision == null) completed + ChatDisplayMessage(reply.assistant, ChatDisplayMessage.Delivery.COMPLETED) else completed,
                    proposals = state.proposals.filterNot { old -> reply.proposals.any { it.id == old.id } } + reply.proposals,
                    pendingRequest = null, error = null, retryNotBefore = null)
                if (request.upgraded) {
                    state = state.copy(agentEnabled = true)
                    try {
                        if (reply.proposals.isEmpty()) {
                            val cards = gateway.proposals(request.owner)
                            if (valid(request.owner, version)) state = state.copy(proposals = cards)
                        }
                    } catch (_: Exception) { /* Existing server states are revalidated on every decision. */ }
                }
                if (valid(request.owner, version)) state = state.copy(sending = false)
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) {
                if (!valid(request.owner, version)) return@launch
                var failure = e as? ChatFailure ?: ChatFailure.uncertain()
                if (failure.kind == ChatFailure.Kind.AUTH) failure = ChatFailure.uncertain()
                if (!failure.retryable) {
                    try { pendingStore?.complete(request) }
                    catch (_: Exception) { failure = ChatFailure.uncertain() }
                }
                state = state.copy(sending = false, error = failure,
                    messages = mark(request, ChatDisplayMessage.Delivery.FAILED),
                    pendingRequest = if (failure.retryable) request else null,
                    retryNotBefore = failure.retryAfterSeconds?.let { now() + it * 1000 })
            }
        }
    }
}

internal fun chatTimeline(messages: List<ChatDisplayMessage>, proposals: List<ChatProposal>): List<ChatDisplayMessage> {
    val result = messages.toMutableList()
    for (card in proposals) {
        val origin = card.originRequestId ?: continue
        if (result.any { it.message.requestId == origin && it.message.role == "assistant" }) continue
        val raw = card.createdAt ?: continue
        val date = runCatching { Instant.parse(raw) }.getOrNull() ?: continue
        val anchor = ChatDisplayMessage(ChatMessage(origin, "assistant", "", raw, "completed"), ChatDisplayMessage.Delivery.COMPLETED)
        val index = result.indexOfFirst { Instant.parse(it.message.timestamp) > date }
        result.add(if (index < 0) result.size else index, anchor)
    }
    return result
}
