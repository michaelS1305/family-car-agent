package il.fca.companion.ads

import android.util.Log
import il.fca.companion.BuildConfig

/** Closed vocabulary only: never accepts IDs, content, URLs, SDK errors or exceptions. */
internal object ChatAdsDiagnostics {
    const val TAG = "FCA_CHAT_ADS"
    enum class Event {
        WAIT_LOADING, WAIT_WORK, SKIP_EXPIRED, SESSION_ENTER, SESSION_LEAVE, NO_IDENTITY, REFRESH_INACTIVE, REFRESH_BUSY,
        POLICY_START, POLICY_NO_OWNER, POLICY_STALE, POLICY_DISABLED, POLICY_ACCEPTED,
        POLICY_CANCELLED, POLICY_ERROR, REQUEST_ACCEPTED, REQUEST_IGNORED,
        ANSWER_RECEIVED, ANSWER_ACCEPTED, ANSWER_IGNORED, DISPLAY_NOT_READY,
        DISPLAY_NOT_STARTED, SKIP_INACTIVE, SKIP_LOADING, SKIP_WORK_BUSY,
        SKIP_POLICY, SKIP_STALE, SKIP_CONSENT, SKIP_SESSION, CLAIM_START,
        CLAIM_GRANTED, CLAIM_NOT_DUE, CLAIM_ALREADY_CONSUMED, CLAIM_EXPIRED,
        CLAIM_DISABLED, CLAIM_UNAVAILABLE, CLAIM_UNKNOWN, PERMIT_MISMATCH,
        PERMIT_DURATION, SKIP_UNITS, SKIP_INVALID, LOAD_START, LOAD_EMPTY,
        LOAD_STALE, LOAD_VISIBLE, OPPORTUNITY_CANCELLED, OPPORTUNITY_ERROR
    }
    fun record(event: Event, generation: Long) {
        if (BuildConfig.DEBUG && BuildConfig.FLAVOR == "dev") {
            runCatching { Log.d(TAG, "event=${event.name} session_generation=$generation") }
        }
    }
}
