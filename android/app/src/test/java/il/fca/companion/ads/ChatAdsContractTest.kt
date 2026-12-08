package il.fca.companion.ads

import android.app.Application
import com.google.android.libraries.ads.mobile.sdk.common.RequestConfiguration
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[36], application=Application::class)
class ChatAdsContractTest {
    private val id="123e4567-e89b-42d3-a456-426614174000"
    private fun policy()=JSONObject("""{"status":"enabled","ads_allowed":true,"mode":"test","version":1,"frequency":2,"permit_seconds":300,"server_time":"2026-12-06T12:00:00Z","effective_at":"2026-12-06T11:00:00Z","personalized":false,"rdp":"regional_consent","entitlement":"standard"}""")
    private fun claim()=JSONObject("""{"status":"granted","mode":"test","version":1,"opportunity_id":"123e4567-e89b-42d3-a456-426614174001","anchor_request_id":"$id","server_time":"2026-12-06T12:00:00Z","expires_at":"2026-12-06T12:05:00Z","personalized":false,"rdp":"regional_consent"}""")
    @Test fun validateFullPolicyAndPermit() {
        assertEquals(300,ChatAdsApi.parsePolicy(policy())!!.permitSeconds)
        assertEquals(id,ChatAdsApi.parseClaim(claim(),id).permit!!.anchor)
        assertNull(ChatAdsApi.parsePolicy(JSONObject("""{"status":"disabled","mode":"off","ads_allowed":false}""")))
        assertNull(ChatAdsApi.parseClaim(JSONObject("""{"status":"already_consumed"}"""),id).permit)
    }
    @Test fun unsafeOrMalformedResponsesFailClosed() {
        for((field,value) in listOf("personalized" to true,"rdp" to "off","mode" to "unknown","version" to 0,"permit_seconds" to 301,"frequency" to 0,"ads_allowed" to false,"entitlement" to "plus","effective_at" to "2027-01-01T00:00:00Z"))
            assertTrue(field,runCatching { ChatAdsApi.parsePolicy(policy().put(field,value)) }.isFailure)
        for((field,value) in listOf("personalized" to true,"rdp" to "off","expires_at" to "2026-12-06T12:05:01Z","anchor_request_id" to "other","opportunity_id" to "bad","expires_at" to "2026-12-06T12:00:00Z"))
            assertTrue(field,runCatching { ChatAdsApi.parseClaim(claim().put(field,value),id) }.isFailure)
        assertTrue(runCatching { ChatAdsApi.parseClaim(JSONObject("""{"status":"unknown"}"""),id) }.isFailure)
    }
    @Test fun testIdsCannotSelectCommercialAndUnknownFlavorFailsClosed() {
        for(flavor in listOf("dev","prod")) {
            assertEquals(AdIdentifiers.TEST_NATIVE,AdIdentifiers.select("test",flavor,false,"commercial-app","commercial-unit")!!.unitId)
            assertNull(AdIdentifiers.select("commercial",flavor,false,"commercial-app","commercial-unit"))
            assertNull(AdIdentifiers.select("off",flavor,true,"commercial-app","commercial-unit"))
        }
        assertNull(AdIdentifiers.select("commercial","dev",true,"commercial-app","commercial-unit"))
        assertNull(AdIdentifiers.select("test","unknown",false,"commercial-app","commercial-unit"))
        assertEquals("commercial-unit",AdIdentifiers.select("commercial","prod",true,"commercial-app","commercial-unit")!!.unitId)
    }
    @Test fun sdkPrivacyIsConfiguredBeforeAnyInitialization() {
        val initialization=GoogleNativeAds.initializationConfiguration(AdIdentifiers.TEST_APP)
        assertTrue(initialization.sdkCrashReportingDisabled)
        assertEquals(AdIdentifiers.TEST_APP,initialization.applicationId)
        val config=initialization.requestConfiguration
        assertFalse(config.isCoarseLocationCollectionEnabled)
        assertEquals(RequestConfiguration.PublisherPrivacyPersonalizationState.DISABLED,config.publisherPrivacyPersonalizationState)
        assertEquals(RequestConfiguration.MaxAdContentRating.MAX_AD_CONTENT_RATING_T,config.maxAdContentRating)
        // SDK includes its built-in emulator test ID; FCA supplies no identifiers.
        assertEquals(RequestConfiguration.Builder().build().testDeviceIds, config.testDeviceIds)
    }
    @Test fun manifestPreservesBusinessPermissionsWithoutAdvertisingIdOrPhoneState() {
        val app=org.robolectric.RuntimeEnvironment.getApplication()
        val info=app.packageManager.getPackageInfo(app.packageName,
            android.content.pm.PackageManager.PackageInfoFlags.of(android.content.pm.PackageManager.GET_PERMISSIONS.toLong()))
        val permissions=info.requestedPermissions.orEmpty().toSet()
        assertFalse(permissions.contains("com.google.android.gms.permission.AD_ID"))
        assertFalse(permissions.contains("android.permission.READ_BASIC_PHONE_STATE"))
        for(name in listOf("ACCESS_COARSE_LOCATION","ACCESS_FINE_LOCATION","ACCESS_BACKGROUND_LOCATION","RECEIVE_BOOT_COMPLETED"))
            assertTrue(name,permissions.contains("android.permission.$name"))
    }
    @Test fun mediaDimensionsAndAccessibleLayoutAtDifferentWidths() {
        for(width in listOf(240f,280f,320f,360f,412f,600f)) for(font in listOf(1f,1.3f,2f,3f)) for(density in listOf(1f,2.625f,3f)) {
            val l=adCardLayout(width,font,density)
            assertTrue(l.mediaWidthDp>=120f);assertTrue(l.mediaHeightDp>=120f)
            assertTrue(maxOf(l.mediaHeightDp,l.mediaWidthDp)*density>=256f)
            assertTrue(l.mediaWidthDp<=width-16f)
            assertEquals(width-16f-l.mediaHeightDp-8f>=102f*font+34f,l.horizontal)
            if(l.horizontal) assertEquals(l.mediaWidthDp,l.mediaHeightDp,0f)
        }
        assertTrue(adCardLayout(360f,1f,3f).horizontal)
        assertTrue(adCardLayout(343f,1f,2f).horizontal)
        assertTrue(adCardLayout(520f,2f,3f).horizontal)
        assertFalse(adCardLayout(320f,2f,3f).horizontal)
        assertEquals(128f,adCardLayout(343f,1f,2f).mediaHeightDp,0f)
        assertEquals(120f,adCardLayout(343f,1f,3f).mediaHeightDp,0f)
    }
}
