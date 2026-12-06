package il.fca.companion.ads

import android.app.Application
import il.fca.companion.BuildConfig
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLog

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], application = Application::class)
class ChatAdsDiagnosticsTest {
    @Test fun onlyDevelopmentDebugEmitsClosedVocabulary() {
        ShadowLog.clear()
        ChatAdsDiagnostics.Event.entries.forEach { ChatAdsDiagnostics.record(it, 7) }
        val logs = ShadowLog.getLogsForTag(ChatAdsDiagnostics.TAG)
        if (BuildConfig.DEBUG && BuildConfig.FLAVOR == "dev") {
            assertEquals(ChatAdsDiagnostics.Event.entries.size, logs.size)
            ChatAdsDiagnostics.Event.entries.zip(logs).forEach { (event, log) ->
                assertEquals("event=${event.name} session_generation=7", log.msg)
                assertNull(log.throwable)
            }
        } else assertTrue(logs.isEmpty())
    }
}
