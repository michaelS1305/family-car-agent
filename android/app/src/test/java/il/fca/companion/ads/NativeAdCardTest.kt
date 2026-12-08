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
    private fun ad(withIcon:Boolean=false, short:Boolean=false):NativeAd=Proxy.newProxyInstance(NativeAd::class.java.classLoader,arrayOf(NativeAd::class.java)) { _,method,_ ->
        when(method.name) {
            "getHeadline" -> if(short) "נסיעה טובה" else "כותרת מודעת בדיקה"
            "getBody" -> if(short) "לגלות משהו חדש" else "תוכן בדיקה בעברית\nעם שורה נוספת ופרטים לקריאה"
            "getAdvertiser" -> if(short) "מפרסם" else "מפרסם בדיקה"
            "getIcon" -> if(withIcon) com.google.android.libraries.ads.mobile.sdk.common.Image(
                android.graphics.drawable.ColorDrawable(android.graphics.Color.BLUE), android.net.Uri.EMPTY, 1.0) else null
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
            for(width in listOf(280,343,360,520)) for(font in listOf(1f,2f,3f)) for(rtl in listOf(true,false)) for(dark in listOf(true,false)) for(hasIcon in listOf(true,false)) {
                val config=android.content.res.Configuration(context.resources.configuration).apply {fontScale=font}
                val scoped=context.createConfigurationContext(config)
                val density=scoped.resources.displayMetrics.density
                val colors=if(dark) AdCardColors(0xff1d2b36.toInt(),-1,-0x777778,0xff244762.toInt(),-1)
                    else AdCardColors(-1,0xff243341.toInt(),0xffe4e9ef.toInt(),0xff243341.toInt(),-1)
                val layout=adCardLayout(width.toFloat(),font,density,hasIcon)
                val card=buildNativeCard(scoped,GoogleNativeHandle(ad(hasIcon)),colors,layout,rtl)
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
                assertEquals(layout.mediaHeightDp*density,card.media.height.toFloat(),1f)
                if(hasIcon) {
                    assertEquals(28*density,card.root.iconView!!.width.toFloat(),1f)
                    assertEquals(28*density,card.root.iconView!!.height.toFloat(),1f)
                } else assertNull(card.root.iconView)
                // SDK installs its own root listener; FCA only registers the individual asset views.
                assertNotSame(root,root.headlineView);assertNotSame(root,root.callToActionView);root.destroy()
            }
        } finally { assertEquals(original,context.resources.configuration.fontScale) }
    }

    @Test fun compactReferenceHasFixedMediaAndInlineIconAtNormalTextSize() {
        val app=RuntimeEnvironment.getApplication()
        for(dpi in listOf(320,480)) for(width in listOf(343,358,398)) for(hasIcon in listOf(true,false)) {
            val config=android.content.res.Configuration(app.resources.configuration).apply { densityDpi=dpi; fontScale=1f }
            val context=app.createConfigurationContext(config)
            val density=context.resources.displayMetrics.density
            val layout=adCardLayout(width.toFloat(),1f,density,hasIcon)
            assertTrue(layout.horizontal)
            val card=buildNativeCard(context,GoogleNativeHandle(ad(hasIcon,true)),AdCardColors(-1,-0x1000000,-0x777778,-0x1000000,-1),layout,true)
            val px=(width*density).toInt()
            card.root.measure(View.MeasureSpec.makeMeasureSpec(px,View.MeasureSpec.EXACTLY),View.MeasureSpec.makeMeasureSpec(0,View.MeasureSpec.UNSPECIFIED))
            card.root.layout(0,0,px,card.root.measuredHeight)
            val height=card.root.height/density
            assertTrue("$dpi/$width/icon=$hasIcon height=$height",height in 166f..190f)
            assertEquals(if(dpi==320)128*density else 120*density,card.media.height.toFloat(),1f)
            assertEquals(card.media.width,card.media.height)
            if(hasIcon) {
                val icon=card.root.iconView!!
                val headline=card.root.headlineView!!
                val i=android.graphics.Rect(0,0,icon.width,icon.height)
                val h=android.graphics.Rect(0,0,headline.width,headline.height)
                card.root.offsetDescendantRectToMyCoords(icon,i);card.root.offsetDescendantRectToMyCoords(headline,h)
                assertEquals(i.top,h.top)
                assertTrue(i.left>=h.right || h.left>=i.right)
            }
            card.root.destroy()
        }
    }
}
