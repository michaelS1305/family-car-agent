package il.fca.companion.ads

import il.fca.companion.net.FcaApi
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

data class AdPolicy(val mode: String, val version: Long, val permitSeconds: Int, val serverTime: Instant)
data class AdPermit(val mode: String, val version: Long, val opportunity: String,
    val anchor: String, val serverTime: Instant, val expiresAt: Instant)
data class AdClaim(val status: String, val permit: AdPermit? = null)
interface ChatAdsGateway {
    suspend fun policy(owner: String): AdPolicy?
    suspend fun claim(owner: String, requestId: String, sessionStart: Instant): AdClaim
}

class ChatAdsApi(private val api: FcaApi) : ChatAdsGateway {
    override suspend fun policy(owner: String) = withContext(Dispatchers.IO) {
        parsePolicy(JSONObject(api.ads(owner, "/api/chat/ads/policy", "GET", null)))
    }
    override suspend fun claim(owner: String, requestId: String, sessionStart: Instant) = withContext(Dispatchers.IO) {
        UUID.fromString(requestId)
        parseClaim(JSONObject(api.ads(owner, "/api/chat/ads/opportunities/$requestId/claim", "POST",
            JSONObject().put("session_started_at", sessionStart.toString()))), requestId)
    }
    companion object {
        private fun privacy(value: JSONObject) {
            require(value.get("personalized") == false && value.getString("rdp") == "regional_consent")
        }
        internal fun parsePolicy(value: JSONObject): AdPolicy? {
            if (value.getString("status") in setOf("disabled", "unavailable")) return null
            require(value.getString("status") == "enabled" && value.get("ads_allowed") == true)
            privacy(value)
            require(value.getString("entitlement") == "standard")
            val mode = value.getString("mode").also { require(it in setOf("test", "commercial")) }
            val version = value.getLong("version").also { require(it > 0) }
            require(value.getInt("frequency") in 1..1000) // Validation only: never a device counter.
            val seconds = value.getInt("permit_seconds").also { require(it in 1..300) }
            val now = Instant.parse(value.getString("server_time"))
            require(!Instant.parse(value.getString("effective_at")).isAfter(now))
            return AdPolicy(mode, version, seconds, now)
        }
        internal fun parseClaim(value: JSONObject, expected: String): AdClaim {
            val status = value.getString("status")
            if (status != "granted") {
                require(status in setOf("not_due", "already_consumed", "expired", "disabled", "unavailable"))
                return AdClaim(status)
            }
            privacy(value)
            val anchor = value.getString("anchor_request_id").also { require(it == expected); UUID.fromString(it) }
            val mode = value.getString("mode").also { require(it in setOf("test", "commercial")) }
            val version = value.getLong("version").also { require(it > 0) }
            val opportunity = value.getString("opportunity_id").also { UUID.fromString(it) }
            val now = Instant.parse(value.getString("server_time"))
            val expires = Instant.parse(value.getString("expires_at"))
            require(expires > now && expires <= now.plusSeconds(300))
            return AdClaim(status, AdPermit(mode, version, opportunity, anchor, now, expires))
        }
    }
}
