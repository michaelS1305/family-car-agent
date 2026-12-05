package il.fca.companion.ui

import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.AbsoluteAlignment
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.draw.scale
import androidx.compose.ui.layout.SubcomposeLayout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.*
import il.fca.companion.R
import kotlin.math.cos
import kotlin.math.sin

internal enum class DashboardCategory(val label: String, val asset: Int,
                                      val anchorX: Float, val anchorY: Float) {
    FAMILY("משפחה", R.drawable.family_icon, .50f, .20f),
    VEHICLES("רכבים", R.drawable.vehicles_icon, .77f, .44f),
    SETTINGS("הגדרות", R.drawable.settings_icon, .67f, .73f),
    HISTORY("היסטוריה", R.drawable.history_icon, .35f, .75f),
    BOOKING_CENTER("מרכז הזמנות", R.drawable.booking_center_icon, .19f, .39f)
}

internal fun dashboardGreeting(name: String): String {
    val firstName = name.trim().split(Regex("[\\s\\p{Z}]+"), limit = 2).firstOrNull().orEmpty()
    return if (firstName.isEmpty()) "היי" else "היי, $firstName"
}

private val DashboardInk: Color
    @Composable get() = fcaColor(Color(0xFF243341), FcaColorRole.TEXT)
private val DashboardBackground: Color
    @Composable get() = fcaColor(Color(0xFFF6F7F7), FcaColorRole.BACKGROUND)

@Composable
internal fun DashboardScreen(name: String, openCategory: (DashboardCategory) -> Unit,
                             logout: () -> Unit, logoutBusy: Boolean, logoutError: String?, quota: il.fca.companion.net.ChatQuota? = null,
                             quotaStale:Boolean=false, quotaLoading:Boolean=false) {
    BoxWithConstraints(Modifier.fillMaxSize().background(DashboardBackground)) {
        val compact = maxHeight < 540.dp
        val viewport = with(LocalDensity.current) { maxHeight.roundToPx() }
        SubcomposeLayout(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal=8.dp,vertical=4.dp)) { constraints ->
            val loose=constraints.copy(minHeight=0,maxHeight=Constraints.Infinity)
            val header=subcompose("header") {
                val wordmarkBlend=if (LocalFcaDark.current) BlendMode.SrcOver else BlendMode.Multiply
                Image(painterResource(if (LocalFcaDark.current) R.drawable.family_car_agent_road_logo_1__dark else R.drawable.fca_header_wordmark),"Family Car Agent",
                    Modifier.widthIn(max=255.dp).fillMaxWidth().height(if(compact) 64.dp else 85.dp).scale(.9f)
                        .graphicsLayer { compositingStrategy=CompositingStrategy.Offscreen;blendMode=wordmarkBlend })
            }.single().measure(loose.copy(minWidth=0))
            val greeting=subcompose("greeting") {
                Text(dashboardGreeting(name),color=DashboardInk,fontSize=if(compact) 24.sp else 28.sp,
                    fontWeight=FontWeight.Bold,textAlign=TextAlign.Center,modifier=Modifier.fillMaxWidth())
            }.single().measure(loose)
            val logoutArea=subcompose("logout") {
                Column(Modifier.fillMaxWidth().heightIn(min=70.dp),horizontalAlignment=Alignment.CenterHorizontally,verticalArrangement=Arrangement.Center) {
                    if(logoutError!=null) Text(logoutError,color=DashboardInk,fontSize=12.sp,textAlign=TextAlign.Center)
                    TextButton(onClick=logout,enabled=!logoutBusy,modifier=Modifier.widthIn(min=144.dp).heightIn(min=48.dp)
                        .background(fcaColor(Color.White,FcaColorRole.SURFACE).copy(alpha=.65f),RoundedCornerShape(50))
                        .border(1.dp,fcaColor(Color.White,FcaColorRole.SURFACE),RoundedCornerShape(50))) {
                        Image(painterResource(R.drawable.logout_icon),null,Modifier.size(36.dp),colorFilter=fcaControlIconFilter())
                        Spacer(Modifier.width(4.dp))
                        Text("התנתקות",color=DashboardInk,fontSize=18.sp,fontWeight=FontWeight.SemiBold)
                    }
                }
            }.single().measure(loose)
            val quotaArea=subcompose("quota") { QuotaCard(quota,quotaStale,quotaLoading) }.single().measure(loose)
            val gap=6.dp.roundToPx()
            val fixed=header.height+greeting.height+logoutArea.height+quotaArea.height+gap
            val diameter=minOf(constraints.maxWidth,maxOf(192.dp.roundToPx(),viewport-8.dp.roundToPx()-fixed))
            val wheel=subcompose("wheel") { DashboardWheel(diameter.toDp(),openCategory) }.single().measure(Constraints.fixed(diameter,diameter))
            val height=maxOf(viewport-8.dp.roundToPx(),fixed+diameter)
            layout(constraints.maxWidth,height) {
                var y=0
                header.placeRelative((constraints.maxWidth-header.width)/2,y);y+=header.height
                greeting.placeRelative(0,y);y+=greeting.height+gap
                wheel.placeRelative((constraints.maxWidth-diameter)/2,y);y+=diameter
                logoutArea.placeRelative(0,y);y+=logoutArea.height
                quotaArea.placeRelative(0,y)
            }
        }
    }
}

@Composable
internal fun QuotaCard(quota:il.fca.companion.net.ChatQuota?,stale:Boolean,loading:Boolean) {
    val ink=fcaColor(Color(0xFF14395E), FcaColorRole.TEXT)
    val track=fcaColor(Color(0xFFD8E2F0),FcaColorRole.ELEVATED)
    Column(Modifier.padding(horizontal=12.dp,vertical=6.dp).fillMaxWidth()
        .background(fcaColor(Color.White,FcaColorRole.SURFACE).copy(alpha=.8f),RoundedCornerShape(28.dp))
        .border(1.dp,track.copy(alpha=.5f),RoundedCornerShape(28.dp)).padding(14.dp),verticalArrangement=Arrangement.spacedBy(12.dp)) {
        BoxWithConstraints(Modifier.fillMaxWidth()) {
            val measurer=rememberTextMeasurer()
            val density=LocalDensity.current
            val titleStyle=TextStyle(fontSize=14.sp)
            val badgeStyle=TextStyle(fontSize=14.sp,fontWeight=FontWeight.SemiBold)
            val titleWidth=with(density) { maxOf(measurer.measure("מכסה יומית",titleStyle).size.width,measurer.measure("מכסה חודשית",titleStyle).size.width).toDp()+2.dp }
            val badgeWidth=with(density) { measurer.measure("100%",badgeStyle).size.width.toDp()+16.dp }
            val stacked=maxWidth < 28.dp+titleWidth+badgeWidth+24.dp+48.dp
            Column(verticalArrangement=Arrangement.spacedBy(12.dp)) {
                listOf(Triple("מכסה יומית",R.drawable.daily_usage_bar_icon,quota?.daily),
                    Triple("מכסה חודשית",R.drawable.monthly_usage_icon,quota?.monthly)).forEach { (title,icon,period) ->
                    Column(Modifier.fillMaxWidth().semantics(mergeDescendants=true) {
                        contentDescription=title+", "+(period?.let { "${it.remaining}% נותרו" } ?: "לא זמין")
                    },verticalArrangement=Arrangement.spacedBy(6.dp)) {
                        Row(Modifier.fillMaxWidth(),verticalAlignment=Alignment.CenterVertically,horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                            Image(painterResource(icon),null,Modifier.size(28.dp),colorFilter=fcaControlIconFilter())
                            Text(title,color=ink,style=titleStyle,maxLines=if(stacked) Int.MAX_VALUE else 1,
                                modifier=if(stacked) Modifier.weight(1f) else Modifier.width(titleWidth))
                            if(!stacked) QuotaTrack(period?.remaining,ink,track,Modifier.weight(1f))
                            Text(period?.let { "${it.remaining}%" } ?: "—",color=ink,style=badgeStyle,maxLines=1,softWrap=false,
                                textAlign=TextAlign.Center,modifier=Modifier.width(badgeWidth).background(track.copy(alpha=.6f),RoundedCornerShape(50)).padding(vertical=4.dp))
                        }
                        if(stacked) QuotaTrack(period?.remaining,ink,track,Modifier.fillMaxWidth())
                    }
                }
            }
        }
        if(stale || quota==null) Text(if(loading) "מעדכן מכסות…" else if(quota==null) "נתוני המכסה אינם זמינים כרגע" else "מוצגים נתוני המכסה האחרונים",
            fontSize=11.sp,color=ink)
    }
}

@Composable
private fun QuotaTrack(remaining:Int?,ink:Color,track:Color,modifier:Modifier) {
    Box(modifier.height(11.dp).background(track,RoundedCornerShape(50))) {
        if(remaining!=null) Box(Modifier.fillMaxHeight().fillMaxWidth(remaining/100f).background(ink,RoundedCornerShape(50)))
    }
}

@Composable
private fun DashboardWheel(diameter: Dp, openCategory: (DashboardCategory) -> Unit) {
    val palette = fcaPalette()
    Box(Modifier.size(diameter).drawWithCache {
        val center = Offset(size.width / 2f, size.height / 2f)
        val radius = size.minDimension * .46f
        val hub = radius * .23f
        val bounds = Rect(center - Offset(radius, radius), center + Offset(radius, radius))
        val sectors = (0 until 5).map { index ->
            Path().apply {
                moveTo(center.x, center.y)
                arcTo(bounds, -126f + index * 72f, 72f, false)
                close()
            }
        }
        val body = Brush.linearGradient(listOf(palette.resolve(Color.White, FcaColorRole.SURFACE).copy(alpha = .9f), palette.resolve(Color(0xFFE4EBEF), FcaColorRole.ELEVATED),
            palette.resolve(Color.White, FcaColorRole.SURFACE).copy(alpha = .8f)), Offset.Zero, Offset(size.width, size.height))
        val depth = Brush.radialGradient(listOf(palette.resolve(Color(0xFF637B97), FcaColorRole.SECONDARY).copy(alpha = .16f), Color.Transparent),
            center + Offset(0f, radius * .06f), radius * 1.1f)
        val hubFill = Brush.linearGradient(listOf(palette.resolve(Color.White, FcaColorRole.SURFACE), palette.resolve(Color(0xFFE4EBEF), FcaColorRole.ELEVATED)),
            center - Offset(hub, hub), center + Offset(hub, hub))
        onDrawBehind {
            drawCircle(depth, radius * 1.1f, center + Offset(0f, radius * .06f))
            drawCircle(body, radius)
            sectors.forEachIndexed { index, path ->
                drawPath(path, palette.resolve(Color.White, FcaColorRole.SURFACE).copy(alpha = if (index % 2 == 0) .12f else .04f))
            }
            repeat(5) { index ->
                val angle = Math.toRadians((-126.0 + index * 72.0))
                val vector = Offset(cos(angle).toFloat(), sin(angle).toFloat())
                drawLine(palette.resolve(Color.White, FcaColorRole.SURFACE).copy(alpha = .8f), center + vector * hub,
                    center + vector * radius, strokeWidth = 1.dp.toPx())
            }
            drawCircle(palette.resolve(Color.White, FcaColorRole.SURFACE).copy(alpha = .7f), radius, style = Stroke(radius * .012f))
            drawCircle(palette.resolve(Color.White, FcaColorRole.SURFACE).copy(alpha = .45f), radius * 1.05f, style = Stroke(1.dp.toPx()))
            drawCircle(palette.resolve(Color(0xFF637B97), FcaColorRole.SECONDARY).copy(alpha = .1f), hub * 1.15f, center + Offset(0f, hub * .07f))
            drawCircle(hubFill, hub)
            drawCircle(palette.resolve(Color.White, FcaColorRole.SURFACE).copy(alpha = .85f), hub, style = Stroke(hub * .12f))
        }
    }) {
        val targetWidth = (diameter * .25f).coerceAtLeast(48.dp)
        val targetHeight = (diameter * .28f).coerceAtLeast(48.dp)
        DashboardCategory.entries.forEach { category ->
            Box(Modifier.align(AbsoluteAlignment.TopLeft)
                .absoluteOffset(x = diameter * category.anchorX - targetWidth / 2,
                    y = diameter * category.anchorY - targetHeight / 2)
                .size(targetWidth, targetHeight)) {
                DashboardIcon(category, diameter * .5f) { openCategory(category) }
            }
        }
    }
}

@Composable
private fun DashboardIcon(category: DashboardCategory, visibleSize: Dp, onClick: () -> Unit) {
    val interaction = remember { MutableInteractionSource() }
    val pressed by interaction.collectIsPressedAsState()
    Box(Modifier.fillMaxSize().background(
        if (pressed) fcaColor(Color.White, FcaColorRole.SURFACE).copy(alpha = .4f) else Color.Transparent, CircleShape)
        .clickable(interactionSource = interaction, indication = null, role = Role.Button, onClick = onClick)
        .semantics { contentDescription = category.label }, contentAlignment = Alignment.Center) {
        // Preserve the complete square PNG, including its transparent margins.
        // Only transparent padding extends beyond the non-overlapping touch target.
        Image(painterResource(category.asset), null,
            Modifier.requiredSize(visibleSize).offset(y = -visibleSize * .07f)
                .graphicsLayer { alpha = if (pressed) .82f else 1f }, colorFilter = fcaControlIconFilter())
    }
}

@Composable
internal fun DashboardCategoryPlaceholder(category: DashboardCategory, back: () -> Unit) {
    Column(Modifier.fillMaxSize().background(DashboardBackground).padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Text(category.label, color = DashboardInk, fontSize = 26.sp, fontWeight = FontWeight.SemiBold)
        Text("בקרוב", color = fcaColor(Color(0xFF637B97), FcaColorRole.SECONDARY), fontSize = 16.sp)
        TextButton(onClick = back) { Text("חזרה לדשבורד", color = DashboardInk) }
    }
}
