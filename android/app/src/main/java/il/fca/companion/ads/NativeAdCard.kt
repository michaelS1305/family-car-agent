package il.fca.companion.ads

import android.content.Context
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.widthIn
import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import com.google.android.libraries.ads.mobile.sdk.nativead.MediaView
import com.google.android.libraries.ads.mobile.sdk.nativead.NativeAdView
import il.fca.companion.ui.FcaColorRole
import il.fca.companion.ui.fcaColor
import kotlin.math.roundToInt

internal data class AdCardColors(val surface: Int, val text: Int, val border: Int, val action: Int, val onAction: Int)
internal data class AdCardLayout(val horizontal: Boolean, val mediaWidthDp: Float, val mediaHeightDp: Float)
internal fun adCardLayout(widthDp: Float, fontScale: Float, density: Float): AdCardLayout {
    // Media >=120dp on each side and >=256 physical px on its longer side.
    val media = maxOf(120f, 256f / density.coerceAtLeast(0.1f))
    val horizontal = fontScale <= 1.3f && widthDp - 24f - media - 12f >= 150f * fontScale
    return AdCardLayout(horizontal, if (horizontal) media else (widthDp - 24f).coerceAtLeast(120f), media)
}

@Composable
internal fun NativeAdCard(visible: VisibleChatAd, modifier: Modifier = Modifier) {
    val handle = visible.handle as? GoogleNativeHandle ?: return
    val colors = AdCardColors(
        fcaColor(Color.White, FcaColorRole.SURFACE).toArgb(),
        fcaColor(Color(0xFF243341), FcaColorRole.TEXT).toArgb(),
        fcaColor(Color(0xFFE4E9EF), FcaColorRole.BORDER).toArgb(),
        fcaColor(Color(0xFF243341), FcaColorRole.ACTION).toArgb(),
        fcaColor(Color.White, FcaColorRole.ON_ACTION).toArgb())
    val density = LocalDensity.current
    val rtl = LocalLayoutDirection.current == LayoutDirection.Rtl
    BoxWithConstraints(modifier.widthIn(max = 620.dp).fillMaxWidth()) {
        val layout = adCardLayout(maxWidth.value, density.fontScale, density.density)
        key(visible.opportunity, colors, layout, rtl) {
            AndroidView(
                modifier = Modifier.fillMaxWidth(),
                factory = { context ->
                    runCatching {
                        buildNativeCard(context, handle, colors, layout, rtl).let { card ->
                            card.root.registerNativeAd(handle.ad, card.media)
                            card.root
                        }
                    }.getOrElse { FrameLayout(context) } // SDK rendering cannot break chat.
                },
                onRelease = { view -> (view as? NativeAdView)?.destroy() },
                update = {})
        }
    }
}

internal data class NativeCardViews(val root: NativeAdView, val media: MediaView)

internal fun buildNativeCard(context: Context, handle: GoogleNativeHandle, colors: AdCardColors,
    layout: AdCardLayout, rtl: Boolean): NativeCardViews {
    val density = context.resources.displayMetrics.density
    fun dp(value: Float) = (value * density).roundToInt()
    fun background(color: Int, radius: Float) = GradientDrawable().apply {
        setColor(color); cornerRadius = dp(radius).toFloat()
    }
    fun text(value: String?, size: Float, bold: Boolean = false) = TextView(context).apply {
        text = value.orEmpty(); textSize = size; setTextColor(colors.text)
        textDirection = View.TEXT_DIRECTION_FIRST_STRONG
        if (bold) setTypeface(typeface, Typeface.BOLD)
        visibility = if (value.isNullOrBlank()) View.GONE else View.VISIBLE
        // No line truncation; the card grows at larger accessibility text sizes.
    }
    val ad = handle.ad
    val root = NativeAdView(context).apply {
        layoutDirection = if (rtl) View.LAYOUT_DIRECTION_RTL else View.LAYOUT_DIRECTION_LTR
        background = background(colors.surface, 18f).apply { setStroke(dp(1f), colors.border) }
        layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
    }
    val column = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL; setPadding(dp(12f), dp(4f), dp(12f), dp(12f))
    }
    root.addView(column, FrameLayout.LayoutParams(-1, -2))
    // Reserve a full top strip for the SDK's official AdChoices overlay at top right.
    val attribution = text("פרסומת", 15f).apply {
        // AdChoices occupies the physical top-right corner in either UI direction.
        layoutDirection = View.LAYOUT_DIRECTION_LTR
        gravity = Gravity.CENTER_VERTICAL or Gravity.START
        setPaddingRelative(0, 0, dp(48f), 0)
        minimumHeight = dp(36f)
    }
    column.addView(attribution, LinearLayout.LayoutParams(-1, -2))
    val content = LinearLayout(context).apply {
        orientation = if (layout.horizontal) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
        gravity = Gravity.CENTER_VERTICAL
    }
    column.addView(content, LinearLayout.LayoutParams(-1, -2))
    val media = MediaView(context).apply { imageScaleType = ImageView.ScaleType.FIT_CENTER }
    content.addView(media, LinearLayout.LayoutParams(dp(layout.mediaWidthDp), dp(layout.mediaHeightDp)).apply {
        if (layout.horizontal) marginEnd = dp(12f) else bottomMargin = dp(12f)
    })
    val assets = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
    content.addView(assets, if (layout.horizontal) LinearLayout.LayoutParams(0, -2, 1f) else LinearLayout.LayoutParams(-1, -2))
    ad.icon?.drawable?.let { drawable ->
        val icon = ImageView(context).apply { setImageDrawable(drawable); scaleType = ImageView.ScaleType.FIT_CENTER }
        assets.addView(icon, LinearLayout.LayoutParams(dp(40f), dp(40f)))
        root.iconView = icon
    }
    val headline = text(ad.headline, 16f, true)
    assets.addView(headline); root.headlineView = headline
    val advertiser = text(ad.advertiser, 12f)
    assets.addView(advertiser); root.advertiserView = advertiser
    val body = text(ad.body, 14f)
    assets.addView(body); root.bodyView = body
    val action = text(ad.callToAction, 14f, true).apply {
        setTextColor(colors.onAction); background = background(colors.action, 12f)
        gravity = Gravity.CENTER; minimumHeight = dp(48f); setPadding(dp(10f), dp(8f), dp(10f), dp(8f))
    }
    assets.addView(action, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10f) })
    root.callToActionView = action
    // No custom click, touch, impression tracking or clickable card/whitespace.
    return NativeCardViews(root, media)
}
