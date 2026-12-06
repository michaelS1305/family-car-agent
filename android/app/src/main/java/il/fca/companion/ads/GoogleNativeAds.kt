package il.fca.companion.ads

import android.content.Context
import com.google.android.libraries.ads.mobile.sdk.MobileAds
import com.google.android.libraries.ads.mobile.sdk.common.LoadAdError
import com.google.android.libraries.ads.mobile.sdk.common.RequestConfiguration
import com.google.android.libraries.ads.mobile.sdk.common.VideoOptions
import com.google.android.libraries.ads.mobile.sdk.initialization.InitializationConfig
import com.google.android.libraries.ads.mobile.sdk.nativead.NativeAd
import com.google.android.libraries.ads.mobile.sdk.nativead.NativeAdLoader
import com.google.android.libraries.ads.mobile.sdk.nativead.NativeAdLoaderCallback
import com.google.android.libraries.ads.mobile.sdk.nativead.NativeAdRequest
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

class GoogleNativeHandle(val ad: NativeAd) : NativeAdHandle {
    private var destroyed = false
    override fun destroy() { if (!destroyed) { destroyed = true; ad.destroy() } }
}

/** Process-wide single SDK load, including across Activity recreation. No Activity retained. */
object GoogleNativeAds {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var busy = false
    private var initializedApp: String? = null
    fun source(context: Context): NativeAdSource {
        val application = context.applicationContext
        return object : NativeAdSource {
            override fun load(units: AdUnits, valid: () -> Boolean, completed: (NativeAdHandle?) -> Unit) {
                if (busy || !valid()) { completed(null); return }
                busy = true
                var finished = false
                fun finish(ad: NativeAd?) {
                    scope.launch {
                        if (finished) { ad?.destroy(); return@launch }
                        finished = true; busy = false
                        val handle = ad?.let(::GoogleNativeHandle)
                        if (!valid()) { handle?.destroy(); completed(null) }
                        else completed(handle)
                    }
                }
                scope.launch {
                    try {
                        if (!valid()) { finish(null); return@launch }
                        if (initializedApp == null) {
                            val config = initializationConfiguration(units.appId)
                            withContext(Dispatchers.IO) {
                                suspendCancellableCoroutine<Unit> { continuation ->
                                    MobileAds.initialize(application,
                                        config) {
                                        if (continuation.isActive) continuation.resume(Unit)
                                    }
                                }
                            }
                            initializedApp = units.appId
                        }
                        // Never switch an initialized SDK between test/commercial app identities.
                        if (!valid() || initializedApp != units.appId) { finish(null); return@launch }
                        val request = NativeAdRequest.Builder(units.unitId, listOf(NativeAd.NativeAdType.NATIVE))
                            .setVideoOptions(VideoOptions.Builder().setStartMuted(true).build()).build()
                        NativeAdLoader.load(request, object : NativeAdLoaderCallback {
                            override fun onNativeAdLoaded(nativeAd: NativeAd) = finish(nativeAd)
                            override fun onAdFailedToLoad(adError: LoadAdError) = finish(null)
                        })
                    } catch (_: Exception) { finish(null) }
                }
            }
        }
    }
    internal fun initializationConfiguration(appId: String): InitializationConfig =
        InitializationConfig.Builder(appId).setRequestConfiguration(privacyConfiguration())
            .disableSdkCrashReporting().build()

    internal fun privacyConfiguration(): RequestConfiguration = RequestConfiguration.Builder()
        .setCoarseLocationCollectionEnabled(false)
        .setPublisherPrivacyPersonalizationState(RequestConfiguration.PublisherPrivacyPersonalizationState.DISABLED)
        .setMaxAdContentRating(RequestConfiguration.MaxAdContentRating.MAX_AD_CONTENT_RATING_T)
        // Age is unknown: do not tag child/teen/adult or under-age as a claimed fact.
        // UMP's regional GPP/TCF signals are read by the SDK; never overwrite them or force RDP off.
        .build()
}
