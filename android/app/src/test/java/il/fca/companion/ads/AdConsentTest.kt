package il.fca.companion.ads

import android.app.Activity
import android.app.Application
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[36],application=Application::class)
class AdConsentTest {
    private class Platform:ConsentPlatform {
        override var allowed=true
        override var optionsRequired=true
        var updates=0
        var forms=0
        var updateCallback:((Boolean)->Unit)?=null
        var formCallback:((Boolean)->Unit)?=null
        override fun update(activity:Activity,result:(Boolean)->Unit) { updates++;updateCallback=result }
        override fun requiredForm(activity:Activity,result:(Boolean)->Unit) { forms++;formCallback=result }
        override fun optionsForm(activity:Activity,result:(Boolean)->Unit) { forms++;formCallback=result }
    }
    @Test fun cachedConsentCannotBypassLaunchUpdateAndForm() {
        val activity=Robolectric.buildActivity(Activity::class.java).setup()
        try {
            val p=Platform();val c=AdConsent(p)
            assertFalse(c.canRequestAds);c.start(activity.get());assertFalse(c.canRequestAds)
            p.updateCallback!!(true);assertFalse(c.canRequestAds);assertEquals(1,p.forms)
            p.formCallback!!(true);assertTrue(c.canRequestAds);assertTrue(c.privacyOptionsRequired)
            val revision=c.revision;c.showPrivacyOptions(activity.get());assertFalse(c.canRequestAds);assertTrue(c.revision>revision)
            p.allowed=false;p.formCallback!!(true);assertFalse(c.canRequestAds)
            c.start(activity.get());assertEquals(2,p.updates);p.updateCallback!!(false);assertFalse(c.canRequestAds)
        } finally {activity.pause().stop().destroy()}
    }
    @Test fun updateOrFormFailureFailsClosedAndNeverBlocksApp() {
        val activity=Robolectric.buildActivity(Activity::class.java).setup()
        try {
            val p=Platform();val c=AdConsent(p)
            c.start(activity.get());p.updateCallback!!(false);assertEquals(0,p.forms);assertFalse(c.canRequestAds)
            c.start(activity.get());p.updateCallback!!(true);p.formCallback!!(false);assertFalse(c.canRequestAds)
            p.optionsRequired=false;c.start(activity.get());p.updateCallback!!(true);p.formCallback!!(true)
            val forms=p.forms;c.showPrivacyOptions(activity.get());assertEquals(forms,p.forms)
        } finally {activity.pause().stop().destroy()}
    }
}
