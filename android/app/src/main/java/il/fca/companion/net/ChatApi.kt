package il.fca.companion.net

import java.io.IOException
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

data class ChatMessage(val requestId: String, val role: String, val content: String,
    val timestamp: String, val requestStatus: String, val sequence:Long? = null, val safeRetry: SafeChatRetry? = null)

data class SafeChatRetry(val attempt:Int,val startedAt:String,val expiresAt:String)
data class ChatReply(val requestId: String, val assistant: ChatMessage, val proposals: List<ChatProposal> = emptyList())
data class ChatProposal(val id: String, val revision: Int, val state: String, val title: String, val lines: List<String>, val originRequestId: String? = null, val createdAt: String? = null, val completionText: String? = null)
data class ChatPage(val messages: List<ChatMessage>, val proposals: List<ChatProposal>, val nextCursor:String?, val serverTime:String?)
data class ChatQuotaPeriod(val remaining:Int,val exhausted:Boolean,val resetAt:String)
data class ChatQuota(val daily:ChatQuotaPeriod,val monthly:ChatQuotaPeriod,val serverTime:String) {
    val blocked get()=daily.exhausted || monthly.exhausted
    val hint get()=if(monthly.exhausted) "המכסה החודשית מוצתה" else if(daily.exhausted) "המכסה היומית מוצתה" else null
}
data class AIConsent(val state:String,val version:String,val revision:Long,val allowed:Boolean)
interface ChatGateway {
    suspend fun aiConsent(owner:String,decision:String?=null,previous:AIConsent?=null):AIConsent = throw ChatFailure.uncertain()
    suspend fun quota(owner:String):ChatQuota = throw ChatFailure.uncertain()
    suspend fun page(owner:String,before:String?):ChatPage = ChatPage(history(owner),proposals(owner),null,null)
    suspend fun resolve(request:il.fca.companion.ui.PendingChatRequest):ChatReply = throw ChatFailure.uncertain()
    suspend fun agentEnabled(owner: String): Boolean = false
    suspend fun proposals(owner: String): List<ChatProposal> = emptyList()
    suspend fun submit(request: il.fca.companion.ui.PendingChatRequest): ChatReply {
        check(request.decision == null)
        return send(request.owner, request.requestId, request.message)
    }
    suspend fun history(owner: String): List<ChatMessage>
    suspend fun send(owner: String, requestId: String, message: String): ChatReply
}

class ChatApi(private val api: FcaApi) : ChatGateway {
    private suspend fun <T> request(block: () -> T): T = withContext(Dispatchers.IO) {
        try { block() }
        catch (e: CancellationException) { throw e }
        catch (e: ChatFailure) { throw e }
        catch (e: HttpFailure) { throw ChatFailure.parse(e.status, null, null) }
        catch (_: IOException) { throw ChatFailure.uncertain() }
        catch (_: Exception) { throw ChatFailure.uncertain() }
    }
    override suspend fun aiConsent(owner:String,decision:String?,previous:AIConsent?)=request {
        val body=decision?.let { JSONObject().put("state",it).put("notice_version",requireNotNull(previous).version)
            .put("expected_revision",previous.revision).put("operation_id",UUID.randomUUID().toString()) }
        val value=JSONObject(api.chat(owner,"/api/chat/ai-consent",if(body==null) "GET" else "POST",body))
        require(value.getString("notice_version")=="openai-1") // Never approve an explanation this build cannot display.
        AIConsent(value.getString("state"),value.getString("notice_version"),value.getLong("revision"),value.getBoolean("allowed"))
    }
    override suspend fun quota(owner:String)=request {
        val obj=JSONObject(api.chat(owner,"/api/chat/agent/usage","GET",null))
        fun period(name:String):ChatQuotaPeriod {
            val v=obj.getJSONObject(name);val percent=v.getInt("remaining_percentage");require(percent in 0..100)
            val reset=v.getString("reset_at");Instant.parse(reset)
            return ChatQuotaPeriod(percent,v.getBoolean("exhausted"),reset)
        }
        ChatQuota(period("daily"),period("monthly"),obj.getString("server_time").also { Instant.parse(it) })
    }
    override suspend fun page(owner:String,before:String?) = request {
        val path="/api/chat/agent/history"+(before?.let { "?before="+java.net.URLEncoder.encode(it,"UTF-8") } ?: "")
        val raw=api.chat(owner,path,"GET",null); val obj=JSONObject(raw)
        ChatPage(parseHistory(raw),parseProposals(obj),obj.optString("next_cursor").takeIf { it.isNotEmpty() && it!="null" },obj.getString("server_time"))
    }
    override suspend fun resolve(request:il.fca.companion.ui.PendingChatRequest) = request {
        val obj=JSONObject(api.chat(request.owner,"/api/chat/agent/requests/${request.requestId}/status","POST",JSONObject()))
        if(obj.getString("state")!="settled") throw ChatFailure(ChatFailure.Kind.IN_PROGRESS,retryAfterSeconds=5,retryable=true)
        parseReply(obj.getJSONObject("response").toString(),request.requestId)
    }
    override suspend fun history(owner: String) = request {
        parseHistory(api.chat(owner, "/api/chat/history?limit=30", "GET", null))
    }
    override suspend fun send(owner: String, requestId: String, message: String) = request {
        parseReply(api.chat(owner, "/api/chat", "POST",
            JSONObject().put("request_id", requestId).put("message", message)), requestId)
    }
    override suspend fun agentEnabled(owner: String) = request {
        try {
            val obj = JSONObject(api.chat(owner, "/api/chat/agent/capabilities", "GET", null))
            obj.getString("protocol") == "agent-proposals-v1" && obj.getBoolean("enabled")
        } catch (e: ChatFailure) { if (e.status == 404) false else throw e }
    }
    override suspend fun proposals(owner: String) = request {
        parseProposals(JSONObject(api.chat(owner, "/api/chat/agent/proposals", "GET", null)))
    }

    override suspend fun submit(request: il.fca.companion.ui.PendingChatRequest): ChatReply {
        return request {
            val body = request.decision?.let(::JSONObject) ?: JSONObject().put("message", request.message)
            request.startedAt?.let { body.put("started_at",it).put("recovery_protocol","chat-recovery-v2") }
            request.retryFailedAttempt?.let { body.put("retry_failed_attempt",it) }
            body.put("request_id", request.requestId)
            if(request.upgraded) body.put(if (request.decision == null) "agent_protocol" else "protocol", "agent-proposals-v1")
            try {
                parseReply(api.chat(request.owner, if (request.decision == null) "/api/chat" else "/api/chat/agent/decisions", "POST", body), request.requestId)
            } catch (error: ChatFailure) {
                // A mixed-version node does not disprove a previous committed request.
                if (error.status in setOf(404, 422)) throw ChatFailure.uncertain()
                throw error
            }
        }
    }
    companion object {
        internal fun parseProposals(obj: JSONObject): List<ChatProposal> {
            val rows = obj.optJSONArray("proposals") ?: return emptyList()
            return (0 until rows.length()).map { index ->
            val row = rows.getJSONObject(index); val display = row.getJSONObject("presentation")
            val id = row.getString("proposal_id").also { UUID.fromString(it) }
            val revision = row.getInt("revision").also { require(it > 0) }
            val state = row.getString("state").also { require(it in setOf("pending","completed","expired","cancelled","superseded","failed","executing")) }
            Instant.parse(row.getString("expires_at"))
            val lines = display.getJSONArray("lines")
            ChatProposal(id, revision, state, display.getString("title"), (0 until lines.length()).map { lines.getString(it) },
                row.optString("origin_request_id").takeIf { it.isNotEmpty() }?.also { UUID.fromString(it) },
                row.optString("created_at").takeIf { it.isNotEmpty() }?.also { Instant.parse(it) },
                display.optString("completion_text").takeIf { it.isNotEmpty() })
        }.also { require(it.map(ChatProposal::id).distinct().size == it.size) }
        }
        private fun string(obj: JSONObject, key: String) = obj.opt(key) as? String ?: error("Invalid response")
        private fun message(obj: JSONObject, id: String, status: String): ChatMessage {
            UUID.fromString(id)
            val role = string(obj, "role").also { require(it == "user" || it == "assistant") }
            val timestamp = string(obj, "created_at").also { Instant.parse(it) }
            return ChatMessage(id, role, string(obj, "content"), timestamp, status, if(obj.has("message_id")) obj.getLong("message_id") else null, obj.optJSONObject("safe_retry")?.let {
                val attempt=it.getInt("attempt");require(attempt in 1..2)
                val start=it.getString("started_at");val expiry=it.getString("expires_at");Instant.parse(start);Instant.parse(expiry)
                SafeChatRetry(attempt,start,expiry)
            })
        }
        internal fun parseReply(body: String, expected: String): ChatReply {
            val obj = JSONObject(body)
            require(string(obj, "request_id") == expected && string(obj, "status") == "completed")
            val assistant = message(obj.getJSONObject("assistant_message"), expected, "completed")
            require(assistant.role == "assistant")
            return ChatReply(expected, assistant, parseProposals(obj))
        }
        internal fun parseHistory(body: String): List<ChatMessage> {
            val items = JSONObject(body).getJSONArray("messages")
            return (0 until items.length()).map { index ->
                val obj = items.getJSONObject(index)
                val status = string(obj, "request_status").also { require(it in setOf("processing", "completed", "failed")) }
                message(obj, string(obj, "request_id"), status)
            } // Server returns chronological order; preserve its ordering for equal timestamps.
        }
    }
}
