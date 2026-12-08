package il.fca.companion.ads

import android.app.Activity
import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import com.google.android.ump.ConsentInformation
import com.google.android.ump.ConsentRequestParameters
import com.google.android.ump.UserMessagingPlatform

val LocalAdConsent = staticCompositionLocalOf<AdConsent?> { null }

internal interface ConsentPlatform {
    val allowed: Boolean
    val optionsRequired: Boolean
    fun update(activity: Activity, result: (Boolean) -> Unit)
    fun requiredForm(activity: Activity, result: (Boolean) -> Unit)
    fun optionsForm(activity: Activity, result: (Boolean) -> Unit)
}
private class GoogleConsentPlatform(context: Context) : ConsentPlatform {
    private val information = UserMessagingPlatform.getConsentInformation(context.applicationContext)
    override val allowed get() = information.canRequestAds()
    override val optionsRequired get() = information.privacyOptionsRequirementStatus ==
        ConsentInformation.PrivacyOptionsRequirementStatus.REQUIRED
    override fun update(activity: Activity, result: (Boolean) -> Unit) {
        // No age assertion, sync ID, device ID or debug geography.
        information.requestConsentInfoUpdate(activity, ConsentRequestParameters.Builder().build(),
            { result(true) }, { result(false) })
    }
    override fun requiredForm(activity: Activity, result: (Boolean) -> Unit) {
        UserMessagingPlatform.loadAndShowConsentFormIfRequired(activity) { result(it == null) }
    }
    override fun optionsForm(activity: Activity, result: (Boolean) -> Unit) {
        UserMessagingPlatform.showPrivacyOptionsForm(activity) { result(it == null) }
    }
}

/** UMP only; never initializes Mobile Ads or gates access to FCA. */
class AdConsent internal constructor(private val platform: ConsentPlatform) {
    constructor(context: Context) : this(GoogleConsentPlatform(context))
    var revision by mutableLongStateOf(0L); private set
    var privacyOptionsRequired by mutableStateOf(false); private set
    private var updated = false
    private var formOpen = false
    val canRequestAds get() = updated && !formOpen && runCatching { platform.allowed }.getOrDefault(false)
    private fun changed() {
        privacyOptionsRequired = runCatching { platform.optionsRequired }.getOrDefault(false)
        revision++
    }
    private fun failed() { updated = false; formOpen = false; changed() }
    fun start(activity: Activity) {
        updated = false; changed()
        // Unknown-age commercial policy remains blocked by ADS_COMMERCIAL_ENABLED.
        try {
            platform.update(activity) { success ->
                if (!success || activity.isDestroyed || activity.isFinishing) { failed(); return@update }
                formOpen = true; changed()
                try {
                    platform.requiredForm(activity) { okay ->
                        formOpen = false; updated = okay; changed()
                    }
                } catch (_: Exception) { failed() }
            }
        } catch (_: Exception) { failed() }
    }
    fun showPrivacyOptions(activity: Activity) {
        if (!privacyOptionsRequired || formOpen || activity.isDestroyed || activity.isFinishing) return
        formOpen = true; changed() // Immediately revoke ads from the previous consent state.
        try {
            platform.optionsForm(activity) { okay ->
                formOpen = false; updated = okay; changed()
            }
        } catch (_: Exception) { failed() }
    }
}
internal tailrec fun findActivity(context: Context): Activity? = when (context) {
    is Activity -> context
    is android.content.ContextWrapper -> findActivity(context.baseContext)
    else -> null
}
