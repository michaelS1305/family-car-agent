package il.fca.companion.ads

import android.app.Application
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import com.google.android.libraries.ads.mobile.sdk.nativead.NativeAd
import java.lang.reflect.Proxy
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RuntimeEnvironment
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[36],application=Application::class)
class NativeAdCardTest {
    private fun ad():NativeAd=Proxy.newProxyInstance(NativeAd::class.java.classLoader,arrayOf(NativeAd::class.java)) { _,method,_ ->
        when(method.name) {
            "getHeadline" -> "כותרת מודעת בדיקה"
            "getBody" -> "תוכן בדיקה בעברית\nעם שורה נוספת ופרטים לקריאה"
            "getAdvertiser" -> "מפרסם בדיקה"
            "getCallToAction" -> "למידע נוסף"
            "getPlacementId" -> 0L
            else -> null
        }
    } as NativeAd
    private fun children(view:View):List<View> = listOf(view)+if(view is ViewGroup) (0 until view.childCount).flatMap {children(view.getChildAt(it))} else emptyList()
    @Test fun rtlThemeAndTextScaleKeepNativeAssetsInsideCard() {
        val context=RuntimeEnvironment.getApplication()
        val original=context.resources.configuration.fontScale
        try {
            for(width in listOf(280,360,600)) for(font in listOf(1f,2f,3f)) for(rtl in listOf(true,false)) for(dark in listOf(true,false)) {
                val config=android.content.res.Configuration(context.resources.configuration).apply {fontScale=font}
                val scoped=context.createConfigurationContext(config)
                val density=scoped.resources.displayMetrics.density
                val colors=if(dark) AdCardColors(0xff1d2b36.toInt(),-1,-0x777778,0xff244762.toInt(),-1)
                    else AdCardColors(-1,0xff243341.toInt(),0xffe4e9ef.toInt(),0xff243341.toInt(),-1)
                val card=buildNativeCard(scoped,GoogleNativeHandle(ad()),colors,adCardLayout(width.toFloat(),font,density),rtl)
                val root=card.root
                val px=(width*density).toInt()
                root.measure(View.MeasureSpec.makeMeasureSpec(px,View.MeasureSpec.EXACTLY),View.MeasureSpec.makeMeasureSpec(0,View.MeasureSpec.UNSPECIFIED))
                root.layout(0,0,px,root.measuredHeight)
                assertEquals(if(rtl) View.LAYOUT_DIRECTION_RTL else View.LAYOUT_DIRECTION_LTR,root.layoutDirection)
                val texts=children(root).filterIsInstance<TextView>().filter {it.visibility==View.VISIBLE}
                assertTrue(texts.any {it.text.toString()=="פרסומת"})
                assertTrue(texts.any {it.text.toString()=="למידע נוסף"})
                texts.forEach { text ->
                    assertTrue(text.measuredWidth>0); assertTrue(text.measuredHeight>0)
                    assertEquals(if(text===root.callToActionView) colors.onAction else colors.text,text.currentTextColor)
                    // Registered asset setters install SDK listeners; attribution is not a click asset.
                    if(text.text.toString()=="פרסומת") assertFalse(text.hasOnClickListeners())
                    val bounds=android.graphics.Rect(0,0,text.width,text.height)
                    root.offsetDescendantRectToMyCoords(text,bounds)
                    assertTrue("$width/$font $bounds",bounds.left>=0 && bounds.right<=root.width && bounds.bottom<=root.height)
                    text.layout?.let { assertEquals(0,it.getEllipsisCount(it.lineCount-1)) }
                }
                assertTrue(card.media.width>=120*density-1);assertTrue(card.media.height>=120*density-1)
                // SDK installs its own root listener; FCA only registers the individual asset views.
                assertNotSame(root,root.headlineView);assertNotSame(root,root.callToActionView);root.destroy()
            }
        } finally { assertEquals(original,context.resources.configuration.fontScale) }
    }
}
