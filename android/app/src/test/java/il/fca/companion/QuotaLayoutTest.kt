package il.fca.companion

import android.app.Application
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.LayoutDirection
import il.fca.companion.net.*
import il.fca.companion.ui.*
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.Shadows.shadowOf
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[36],application=Application::class)
@OptIn(ExperimentalComposeUiApi::class)
class QuotaLayoutTest {
    private fun root(view:View):ViewRootForTest? {
        if(view is ViewRootForTest) return view
        if(view is ViewGroup) for(i in 0 until view.childCount) root(view.getChildAt(i))?.let{return it}
        return null
    }
    @OptIn(ExperimentalComposeUiApi::class)
    @Test fun readableQuotaAtDifferentWidthsDensityAndFontScales() {
        for((width,font,density) in listOf(Triple(360,1f,1f),Triple(320,1f,1f),Triple(360,1.3f,2.625f),Triple(320,1.3f,2.625f),Triple(280,2f,1f),Triple(240,3f,1f))) {
            for(percent in listOf(100,75,0)) {
                val controller=Robolectric.buildActivity(ComponentActivity::class.java).setup()
                val period=ChatQuotaPeriod(percent,percent==0,"2027-01-01T00:00:00Z")
                val view=ComposeView(controller.get()).apply { setContent {
                    MaterialTheme { CompositionLocalProvider(LocalDensity provides Density(density,font),LocalLayoutDirection provides LayoutDirection.Rtl) {
                        QuotaCard(ChatQuota(period,period,"2026-12-05T00:00:00Z"),false,false)
                    } }
                } }
                try {
                    controller.get().setContentView(view);shadowOf(Looper.getMainLooper()).idle()
                    val pixels=(width*density).toInt()
                    view.measure(View.MeasureSpec.makeMeasureSpec(pixels,View.MeasureSpec.EXACTLY),View.MeasureSpec.makeMeasureSpec(1600,View.MeasureSpec.AT_MOST))
                    view.layout(0,0,pixels,view.measuredHeight);shadowOf(Looper.getMainLooper()).idle()
                    val nodes=checkNotNull(root(view)).semanticsOwner.getAllSemanticsNodes(false)
                    val tracks=nodes.filter { it.config.contains(SemanticsProperties.ProgressBarRangeInfo) }
                    assertEquals(2,tracks.size)
                    assertEquals(tracks[0].boundsInRoot.width,tracks[1].boundsInRoot.width,1f)
                    assertEquals(tracks[0].boundsInRoot.left,tracks[1].boundsInRoot.left,1f)
                    if(font<=1.3f) {
                        val labels=nodes.filter { it.config.getOrNull(SemanticsProperties.Text)?.any { t -> t.text.startsWith("מכסה ") }==true }
                        assertEquals(2,labels.size)
                        labels.zip(tracks).forEach { (label,bar) ->
                            assertEquals(label.boundsInRoot.center.y,bar.boundsInRoot.center.y,2f)
                        }
                    }
                    val layouts=mutableListOf<TextLayoutResult>()
                    for(node in nodes) node.config.getOrNull(SemanticsActions.GetTextLayoutResult)?.action?.invoke(layouts)
                    val badges=layouts.filter { it.layoutInput.text.text=="$percent%" }
                    assertEquals(2,badges.size)
                    badges.forEach { assertEquals(1,it.lineCount);assertFalse(it.hasVisualOverflow) }
                    val titles=layouts.filter { it.layoutInput.text.text.startsWith("מכסה ") }
                    assertEquals(2,titles.size);titles.forEach { assertFalse(it.hasVisualOverflow);if(font==1f) assertEquals(1,it.lineCount) }
                } finally { controller.pause().stop().destroy() }
            }
        }
    }
}
