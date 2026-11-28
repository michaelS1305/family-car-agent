package il.fca.companion

import android.app.Application
import android.content.pm.PackageManager
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class ProductionMapsConfigurationTest {
    @Test fun productionPreviewUsesProductionManifestInput() {
        val context = RuntimeEnvironment.getApplication()
        val metadata = context.packageManager.getApplicationInfo(context.packageName, PackageManager.GET_META_DATA).metaData
        val key = metadata.getString("com.google.android.geo.API_KEY") ?: ""
        assertEquals(key.matches(Regex("AIza[A-Za-z0-9_-]{35}")), BuildConfig.ADDRESS_MAPS_ENABLED)
        assertEquals("com.familycaragent.app", BuildConfig.APPLICATION_ID)
        assertEquals("1.0.0", BuildConfig.VERSION_NAME)
        assertEquals(2, BuildConfig.VERSION_CODE)
    }
}
