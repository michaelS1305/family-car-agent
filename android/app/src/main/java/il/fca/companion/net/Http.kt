package il.fca.companion.net

import java.net.HttpURLConnection
import java.net.URI
import java.io.IOException
import org.json.JSONObject

class HttpFailure(val status: Int, val diagnosticCode: String? = null) : IOException("HTTP $status")

object Http {
    private val diagnosticCodes = setOf(
        "DEVICE_NOT_FOUND_OR_UNAVAILABLE", "VEHICLE_NOT_FOUND_OR_UNAVAILABLE",
        "DEVICE_OR_VEHICLE_UNAVAILABLE", "VEHICLE_LICENSE_PLATE_IN_USE", "INVALID_VEHICLE_LICENSE_PLATE"
    )
    internal fun failure(connection: HttpURLConnection, status: Int): HttpFailure {
        // Bound memory; never retain the body/message or attach parsing exceptions.
        val code = try {
            connection.errorStream?.use { stream ->
                val bytes = stream.readNBytes(4097)
                if (bytes.size > 4096) null else {
                    val detail = JSONObject(bytes.toString(Charsets.UTF_8)).opt("detail")
                    when {
                        detail is String && detail == "Not Found" -> "route_not_found"
                        detail is JSONObject -> (detail.opt("code") as? String)?.takeIf { it in diagnosticCodes }
                        else -> null
                    }
                }
            }
        } catch (_: Exception) { null }
        return HttpFailure(status, code)
    }
    // No redirects, logging, retries or exception messages containing URL/body.
    fun request(base: String, path: String, method: String = "GET", body: JSONObject? = null,
                bearer: String? = null, apiKey: String? = null): String =
        execute(base, path, method, body, bearer, apiKey, error = ::failure)

    internal fun chatRequest(base: String, path: String, method: String, body: JSONObject?, bearer: String): String {
        val page = Regex("/api/chat/agent/history(?:\\?before=[A-Za-z0-9_%=-]+)?").matches(path)
        val status = Regex("/api/chat/agent/requests/[0-9a-fA-F-]{36}/status").matches(path)
        require((path=="/api/chat/ai-consent" && method in setOf("GET","POST")) || (page && method=="GET") || (status && method=="POST") || (path in setOf("/api/chat", "/api/chat/agent/decisions") && method == "POST") ||
            (path in setOf("/api/chat/history?limit=30", "/api/chat/agent/capabilities", "/api/chat/agent/usage", "/api/chat/agent/proposals") && method == "GET"))
        return execute(base, path, method, body, bearer, null,
            readTimeoutMillis = if (method == "POST") 90000 else 15000, error = ChatFailure::read)
    }

    internal fun onboardingRequest(base: String, path: String, method: String, body: JSONObject?,
                                   bearer: String): String {
        require(OnboardingFailure.supports(path, method))
        return execute(base, path, method, body, bearer, null) { connection, status ->
            OnboardingFailure.read(connection, status, path)
        }
    }

    internal fun bookingRequest(base: String, path: String, method: String, body: JSONObject, bearer: String): String {
        require(BookingFailure.supports(path, method))
        return execute(base, path, method, body, bearer, null, error = BookingFailure::read)
    }

    private fun execute(base: String, path: String, method: String, body: JSONObject?,
                        bearer: String?, apiKey: String?,
                        readTimeoutMillis: Int = 15000,
                        error: (HttpURLConnection, Int) -> IOException): String {
        val origin = URI(base)
        require(origin.scheme == "https" && origin.host != null && origin.userInfo == null &&
            origin.rawQuery == null && origin.rawFragment == null)
        val connection = URI(base.trimEnd('/') + path).toURL().openConnection() as HttpURLConnection
        val started = System.nanoTime()
        var responseStatus = 0
        try {
            connection.instanceFollowRedirects = false
            connection.requestMethod = method
            connection.connectTimeout = 15000
            connection.readTimeout = readTimeoutMillis
            connection.setRequestProperty("Accept", "application/json")
            bearer?.let { connection.setRequestProperty("Authorization", "Bearer $it") }
            apiKey?.let { connection.setRequestProperty("apikey", it) }
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            val status = connection.responseCode
            responseStatus = status
            if (status !in 200..299) throw error(connection, status)
            return connection.inputStream.bufferedReader().use { it.readText() }
        } finally {
            connection.disconnect()
            if (il.fca.companion.BuildConfig.DEBUG) {
                // Fixed categories only: never log URLs, identifiers, headers or exception text.
                val operation = when {
                    path == "/api/me" -> "bootstrap"
                    path.startsWith("/auth/v1/") -> "auth"
                    path.startsWith("/api/vehicles") -> "vehicles"
                    path.startsWith("/api/family") -> "family"
                    path.startsWith("/api/car/history") -> "history"
                    path.startsWith("/api/reservations") -> "bookings"
                    path.startsWith("/api/chat") -> "chat"
                    else -> "other"
                }
                android.util.Log.d("FCA_LOADING", "operation=$operation status=$responseStatus duration_ms=${(System.nanoTime() - started) / 1_000_000}")
            }
        }
    }
}
