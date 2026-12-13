
package il.fca.companion.ui


import android.graphics.RenderEffect
import android.graphics.RuntimeShader
import androidx.compose.animation.core.*
import androidx.compose.ui.MotionDurationScale
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.AbsoluteAlignment
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.asComposeRenderEffect
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import il.fca.companion.R
import il.fca.companion.net.ChatFailure
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.delay
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.nestedscroll.nestedScroll

/**
 * Presentation model only; no fixture conversations, persistence or API calls.
 */
internal data class ChatMessagePresentation(
    val text: String,
    val timestamp: String,
    val fromUser: Boolean
)

@Composable
internal fun ChatScreen(
    state: ChatState,
    consentControls: @Composable () -> Unit = {},
    ads: il.fca.companion.ads.ChatAdsController? = null,
    send: (String) -> Boolean,
    retry: () -> Boolean,
    reloadHistory: () -> Unit,
    userName: String,
    retryMessage: (String) -> Boolean = { retry() },
    canRetryMessage: (String) -> Boolean = { true },
    loadOlder: () -> Unit = {},
    onConnected: () -> Unit = {},
    onNetworkChanged: (Boolean) -> Unit = {},
    onBackground: () -> Unit = {},
    decide: (il.fca.companion.net.ChatProposal, Boolean) -> Boolean = { _, _ -> false },
) {
    val context=androidx.compose.ui.platform.LocalContext.current
    val lifecycle=androidx.lifecycle.compose.LocalLifecycleOwner.current
    val phase by lifecycle.lifecycle.currentStateFlow.collectAsState()
    val motion = rememberCoroutineScope().coroutineContext[MotionDurationScale]
    val animate = phase == androidx.lifecycle.Lifecycle.State.RESUMED &&
        (motion?.scaleFactor ?: 1f) > 0f && android.animation.ValueAnimator.areAnimatorsEnabled()
    val live = state.lastLiveReply
    val replyOrigin = TransformOrigin(if (LocalLayoutDirection.current == LayoutDirection.Rtl) 0f else 1f, 0f)
    var seen by remember { mutableStateOf(live) }
    val reveal = remember(live, animate) { Animatable(if (animate && live != null && live != seen) 0f else 1f) }
    SideEffect { seen = live }
    LaunchedEffect(reveal) {
        if (reveal.value < 1f) reveal.animateTo(1f, tween(250, easing = EaseInOut))
    }
    val currentAds by rememberUpdatedState(ads)
    DisposableEffect(lifecycle) {
        val manager=context.getSystemService(android.net.ConnectivityManager::class.java)
        fun updateNetwork() {
            val available = manager.getNetworkCapabilities(manager.activeNetwork)
                ?.hasCapability(android.net.NetworkCapabilities.NET_CAPABILITY_INTERNET) == true
            onNetworkChanged(available)
        }
        updateNetwork()
        val observer=androidx.lifecycle.LifecycleEventObserver { _,event ->
            if(event==androidx.lifecycle.Lifecycle.Event.ON_STOP) onBackground()
            if(event==androidx.lifecycle.Lifecycle.Event.ON_RESUME) { updateNetwork();reloadHistory();onConnected() }
        }
        lifecycle.lifecycle.addObserver(observer)
        val main=android.os.Handler(android.os.Looper.getMainLooper())
        val callback=object:android.net.ConnectivityManager.NetworkCallback() {
            override fun onLost(network:android.net.Network) { main.post { updateNetwork() } }
            override fun onCapabilitiesChanged(network:android.net.Network, capabilities:android.net.NetworkCapabilities) { main.post { updateNetwork() } }
            override fun onAvailable(network:android.net.Network) { main.post { updateNetwork(); if(lifecycle.lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)) { onConnected(); currentAds?.refresh() } } }
        }
        manager.registerDefaultNetworkCallback(callback)
        updateNetwork()
        onDispose { onBackground(); lifecycle.lifecycle.removeObserver(observer);manager.unregisterNetworkCallback(callback) }
    }
    SideEffect { ads?.retainAnchors(state.messages.filter { it.message.role == "assistant" }.map { it.message.requestId }.toSet()) }
    val clipboard=context.getSystemService(android.content.ClipboardManager::class.java)

    val ink = fcaColor(Color(0xFF243341), FcaColorRole.TEXT)
    val density = LocalDensity.current
    val scroll = rememberScrollState()
    val scrollPolicy = remember { ChatScrollPolicy() }
    val threshold = with(density) { 48.dp.roundToPx() }
    val userScroll = remember(scroll, threshold) {
        object : NestedScrollConnection {
            override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
                if (source == NestedScrollSource.UserInput && available.y > 0)
                    scrollPolicy.userScrolled(Int.MAX_VALUE, threshold)
                return Offset.Zero
            }
            override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource): Offset {
                if (source == NestedScrollSource.UserInput)
                    scrollPolicy.userScrolled(scroll.maxValue - scroll.value, threshold)
                return Offset.Zero
            }
        }
    }
    val currentState by rememberUpdatedState(state)
    LaunchedEffect(scroll,state.nextCursor) {
        snapshotFlow { scroll.value }.collect { value ->
            if(value==0 && scroll.maxValue>0 && currentState.nextCursor!=null && !currentState.historyLoading) loadOlder()
        }
    }
    LaunchedEffect(scroll) {
        var previousMessageKeys = emptyList<String>()
        var previousMax = 0
        var pendingPrepend = false
        snapshotFlow {
            Triple(currentState.messages.map { it.message.requestId + ":" + it.message.role } + currentState.proposals.map { it.id + ":" + it.state },
                currentState.historyLoaded || currentState.messages.isNotEmpty(), scroll.maxValue)
        }.collect { (keys, ready, maximum) ->
            if (maximum == Int.MAX_VALUE) return@collect // Not measured yet.
            val messageKeys=currentState.messages.map { it.message.requestId+":"+it.message.role }
            if (previousMessageKeys.isNotEmpty() && messageKeys.size > previousMessageKeys.size &&
                messageKeys.takeLast(previousMessageKeys.size) == previousMessageKeys) pendingPrepend = true
            val follow = scrollPolicy.update(keys, ready)
            if (pendingPrepend) {
                if (maximum != previousMax) {
                    scroll.scrollTo((scroll.value + maximum - previousMax).coerceAtLeast(0))
                    pendingPrepend = false
                }
            } else if (follow) {
                // Immediate positioning avoids fighting the user's drag with a long animation.
                scroll.scrollTo(maximum)
            }
            previousMessageKeys = messageKeys
            previousMax = maximum
        }
    }
    val headerHeight = with(density) {
        WindowInsets.safeDrawing.getTop(this).toFloat() + 89.dp.toPx()
    }
    val maxBlurRadius = with(density) { 6.dp.toPx() }
    val headerBlur = remember(headerHeight, maxBlurRadius) {
        fun pass(x: Float, y: Float): RenderEffect {
            val shader = RuntimeShader(HeaderBlurShader).apply {
                setFloatUniform("headerHeight", headerHeight)
                setFloatUniform("maxRadius", maxBlurRadius)
                setFloatUniform("direction", x, y)
            }
            return RenderEffect.createRuntimeShaderEffect(shader, "content")
        }
        RenderEffect.createChainEffect(
            pass(0f, 1f),
            pass(1f, 0f)
        ).asComposeRenderEffect()
    }

    val timeline = chatTimeline(state.messages, state.proposals)
    val messages = timeline.map {
        ChatMessagePresentation(
            it.message.content,
            DateTimeFormatter
                .ofPattern("HH:mm")
                .withZone(ZoneId.systemDefault())
                .format(Instant.parse(it.message.timestamp)),
            it.message.role == "user"
        )
    }

    var retryReady by remember(state.retryNotBefore) {
        mutableStateOf(
            System.currentTimeMillis() >= (state.retryNotBefore ?: 0)
        )
    }

    LaunchedEffect(state.retryNotBefore) {
        delay(
            ((state.retryNotBefore ?: 0) - System.currentTimeMillis())
                .coerceAtLeast(0)
        )
        retryReady = true
    }

    var draft by remember {
        mutableStateOf("")
    }

    Box(
        modifier = Modifier.fillMaxSize()
    ) {
        Column(
            modifier = Modifier.fillMaxSize()
        ) {
            // Conversation area.
            // The top space is inside the scrollable content rather than
            // being a separate header row, so messages can move behind the
            // fixed wordmark/header treatment while scrolling.
            Column(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    // Preserve the existing header effect; no bottom fade overlay.
                    .graphicsLayer { renderEffect = headerBlur }
                    .nestedScroll(userScroll)
                    .verticalScroll(scroll)
                    .padding(horizontal = 16.dp)
                    .padding(
                        top = WindowInsets.safeDrawing
                            .asPaddingValues()
                            .calculateTopPadding() + 93.dp
                    ),
                verticalArrangement =
                    if (messages.isEmpty()) {
                        Arrangement.Bottom
                    } else {
                        Arrangement.spacedBy(12.dp)
                    }
            ) {
                consentControls()
                if (
                    state.historyLoading ||
                    !state.historyLoaded &&
                    state.historyError == null
                ) {
                    Text(
                        text = "...",
                        modifier = Modifier.align(
                            Alignment.CenterHorizontally
                        ),
                        color = ink
                    )
                }

                state.historyError?.let {
                    Text(
                        text = "לא ניתן לטעון את השיחה כרגע",
                        color = ink,
                        fontSize = 12.sp
                    )

                    TextButton(
                        onClick = reloadHistory,
                        enabled = !state.historyLoading
                    ) {
                        Text("נסה שוב")
                    }
                }

                messages.forEachIndexed { index, message ->
                    if (message.text.isNotEmpty()) {
                    Column(
                        modifier = Modifier
                            .align(
                                if (message.fromUser) {
                                    Alignment.Start
                                } else {
                                    Alignment.End
                                }
                            )
                            .widthIn(
                                max = 264.dp
                            )
                    ) {
                        var copyMenu by remember(message) { mutableStateOf(false) }
                        var menuRetryReady by remember(copyMenu,state) { mutableStateOf(canRetryMessage(timeline[index].message.requestId)) }
                        LaunchedEffect(copyMenu,state) {
                            while(copyMenu) {
                                menuRetryReady=canRetryMessage(timeline[index].message.requestId)
                                delay(1000)
                            }
                        }
                        Box {
                        DropdownMenu(expanded=copyMenu,onDismissRequest={copyMenu=false}) {
                            if (state.offersRetry(timeline[index])) {
                                DropdownMenuItem(text={Text("ניסיון חוזר")},
                                    leadingIcon={Icon(painterResource(R.drawable.ic_chat_retry), contentDescription=null)},
                                    enabled=retryReady && !state.sending && menuRetryReady,
                                    onClick={copyMenu=false;if(retryMessage(timeline[index].message.requestId)) scrollPolicy.sent()})
                            }
                            DropdownMenuItem(text={Text("העתקה")},onClick={
                                clipboard.setPrimaryClip(android.content.ClipData.newPlainText("",if(message.fromUser) message.text else safeChatAnswer(message.text).text));copyMenu=false
                            })
                        }
                        Text(
                            text = if (message.fromUser) AnnotatedString(message.text) else safeChatAnswer(message.text),
                            modifier = Modifier
                                .then(if (!message.fromUser && timeline[index].message.requestId == live)
                                    Modifier.graphicsLayer {
                                        alpha = reveal.value
                                        scaleX = 0.96f + 0.04f * alpha
                                        scaleY = scaleX
                                        transformOrigin = replyOrigin
                                    } else Modifier)
                                .combinedClickable(onClick={},onLongClick={copyMenu=true},onLongClickLabel="העתקה")
                                .background(
                                    color =
                                        if (message.fromUser) {
                                            fcaColor(Color(0xFF243341), FcaColorRole.CHAT_OUTGOING)
                                        } else {
                                            fcaColor(Color(0xFFE9EEF0), FcaColorRole.CHAT_INCOMING)
                                        },
                                    shape = RoundedCornerShape(
                                        18.dp
                                    )
                                )
                                .padding(
                                    horizontal = 11.dp,
                                    vertical = 9.dp
                                ),
                            color =
                                if (message.fromUser) {
                                    fcaColor(Color.White, FcaColorRole.TEXT)
                                } else {
                                    ink
                                },
                            fontSize = 14.sp,
                            lineHeight = 20.sp
                        )
                        }

                        CompositionLocalProvider(
                            LocalLayoutDirection provides
                                    if (message.fromUser) {
                                        LocalLayoutDirection.current
                                    } else {
                                        LayoutDirection.Ltr
                                    }
                        ) {
                            Row(
                                modifier =
                                    if (message.fromUser) {
                                        Modifier
                                    } else {
                                        Modifier.align(
                                            AbsoluteAlignment.Left
                                        )
                                    },
                                verticalAlignment =
                                    Alignment.CenterVertically
                            ) {
                                if (!message.fromUser) {
                                    Image(
                                        painter = painterResource(
                                            R.drawable.fca_logo
                                        ),
                                        contentDescription = null,
                                        modifier = Modifier
                                            .padding(
                                                top = 4.dp
                                            )
                                            .size(
                                                26.dp
                                            )
                                            .background(
                                                fcaColor(Color.White, FcaColorRole.SURFACE),
                                                CircleShape
                                            )
                                    )
                                } else {
                                    UserAvatar(
                                        name = userName,
                                        size = 26.dp,
                                        modifier = Modifier.padding(top = 4.dp)
                                    )
                                }

                                Text(
                                    text = message.timestamp,
                                    modifier = Modifier.padding(
                                        5.dp
                                    ),
                                    fontSize = 10.sp,
                                    color = fcaColor(Color(0xFF637B97), FcaColorRole.SECONDARY)
                                )
                            }
                        }
                    }

                    if (
                        timeline[index].delivery ==
                        ChatDisplayMessage.Delivery.FAILED
                    ) {
                        Text(
                            text = "ההודעה לא הושלמה",
                            color = ink,
                            fontSize = 12.sp
                        )
                    }
                    }
                state.proposals.filter { it.originRequestId == timeline[index].message.requestId && !message.fromUser }.forEach { proposal ->
                    Column(Modifier.align(Alignment.End).widthIn(max = 320.dp).fillMaxWidth()
                        .background(fcaColor(Color(0xFFE9EEF0), FcaColorRole.CHAT_INCOMING), RoundedCornerShape(18.dp))
                        .padding(14.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text(proposal.title, style = MaterialTheme.typography.titleMedium)
                        proposal.lines.forEach { Text(it, style = MaterialTheme.typography.bodyMedium) }
                        if (state.sending && state.pendingRequest?.decision?.let { runCatching { org.json.JSONObject(it).getString("proposal_id") }.getOrNull() } == proposal.id) {
                            CircularProgressIndicator(Modifier.size(24.dp))
                        } else if (proposal.state == "pending") {
                            Button(onClick = { decide(proposal, true) }, colors = ButtonDefaults.buttonColors(containerColor = fcaColor(Color(0xFF243341), FcaColorRole.ACTION), contentColor = fcaColor(Color.White, FcaColorRole.ON_ACTION)), enabled = state.agentEnabled && state.pendingRequest == null,
                                modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text("אישור") }
                            OutlinedButton(onClick = { decide(proposal, false) }, enabled = state.agentEnabled && state.pendingRequest == null,
                                modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text("ביטול") }
                        } else {
                            Text(mapOf("completed" to (proposal.completionText ?: "הפעולה הושלמה"), "cancelled" to "ההצעה בוטלה", "expired" to "תוקף ההצעה פג",
                                "superseded" to "ההצעה הוחלפה", "failed" to "הפעולה לא בוצעה")[proposal.state] ?: "הבקשה בעיבוד")
                        }
                    }
                }
                if (!message.fromUser && timeline.indexOfLast {
                        it.message.role == "assistant" && it.message.requestId == timeline[index].message.requestId
                    } == index) {
                    val requestId = timeline[index].message.requestId
                    LaunchedEffect(ads, requestId, ads?.answerRevision) { ads?.answerDisplayed(requestId) }
                    ads?.visible?.takeIf { it.anchor == requestId }?.let { ad ->
                        key(ad.opportunity) {
                            il.fca.companion.ads.NativeAdCard(ad, Modifier.align(Alignment.CenterHorizontally))
                        }
                    }
                }
                }

                if (state.sending && state.pendingRequest?.decision == null) {
                    WaitingDots(animate, ink,
                        modifier = Modifier
                            .align(
                                Alignment.End
                            )
                            .widthIn(
                                max = 264.dp
                            )
                            .background(
                                fcaColor(Color(0xFFE9EEF0), FcaColorRole.CHAT_INCOMING),
                                RoundedCornerShape(
                                    18.dp
                                )
                            )
                            .padding(
                                horizontal = 11.dp,
                                vertical = 9.dp
                            ),
                    )
                }

                state.error?.let { failure ->
                    Text(
                        text =
                            if (
                                failure.kind ==
                                ChatFailure.Kind.AUTH
                            ) {
                                "לא ניתן לאמת את ההתחברות כרגע"
                            } else {
                                "לא ניתן להשלים את הבקשה כרגע"
                            },
                        color = ink,
                        fontSize = 12.sp
                    )

                    if (
                        state.pendingRequest != null &&
                        failure.retryable
                    ) {
                        TextButton(
                            onClick = {
                                if (retry()) scrollPolicy.sent()
                            },
                            enabled =
                                retryReady &&
                                        !state.sending
                        ) {
                            Text(
                                if (retryReady) {
                                    "נסה שוב"
                                } else {
                                    "אפשר לנסות שוב בעוד רגע"
                                }
                            )
                        }
                    }
                }

                // Suggestions
                if (state.showSuggestions()) {
                    Column(
                        modifier = Modifier
                            .align(
                                AbsoluteAlignment.Right
                            )
                            .fillMaxWidth(
                                0.8f
                            )
                            .padding(
                                bottom = 20.dp
                            ),
                        verticalArrangement =
                            Arrangement.spacedBy(
                                8.dp
                            )
                    ) {
                        listOf(
                            "מי משתמש ברכב כרגע?",
                            "אילו רכבים פנויים עכשיו?",
                            "אני צריך להזמין את הרכב"
                        ).forEach { suggestion ->
                            CompositionLocalProvider(
                                LocalLayoutDirection provides
                                        LayoutDirection.Rtl
                            ) {
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .height(
                                            44.dp
                                        )
                                        .clip(
                                            RoundedCornerShape(
                                                15.dp
                                            )
                                        )
                                        .background(
                                            fcaColor(Color.White, FcaColorRole.SURFACE).copy(
                                                alpha = 0.65f
                                            )
                                        )
                                        .border(
                                            width = 1.dp,
                                            color = fcaColor(Color(0xFFD9DEE7), FcaColorRole.BORDER),
                                            shape =
                                                RoundedCornerShape(
                                                    15.dp
                                                )
                                        )
                                        .clickable {
                                            draft = suggestion
                                        }
                                        .padding(
                                            horizontal = 10.dp
                                        ),
                                    verticalAlignment =
                                        Alignment.CenterVertically
                                ) {
                                    Text(
                                        text = "‹",
                                        color = ink,
                                        fontSize = 18.sp
                                    )

                                    Spacer(
                                        modifier = Modifier.width(
                                            4.dp
                                        )
                                    )

                                    Text(
                                        text = suggestion,
                                        modifier = Modifier.weight(
                                            1f
                                        ),
                                        color = ink,
                                        fontSize = 9.sp,
                                        textAlign =
                                            TextAlign.Right,
                                        maxLines = 1,
                                        softWrap = false
                                    )
                                }
                            }
                        }
                    }
                }
            }

            // Composer
            state.quota?.hint?.let { Text(it,color=ink,fontSize=13.sp,modifier=Modifier.padding(horizontal=16.dp)) }
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(
                        horizontal = 14.dp,
                        vertical = 4.dp
                    ),
                verticalAlignment =
                    Alignment.CenterVertically
            ) {
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .height(
                            52.dp
                        )
                        .background(
                            fcaColor(Color.White, FcaColorRole.SURFACE).copy(
                                alpha = 0.9f
                            ),
                            RoundedCornerShape(
                                28.dp
                            )
                        )
                        .border(
                            width = 1.dp,
                            color = fcaColor(Color(0xFFE0E5E7), FcaColorRole.BORDER),
                            shape =
                                RoundedCornerShape(
                                    28.dp
                                )
                        )
                        .padding(
                            horizontal = 18.dp
                        ),
                    contentAlignment =
                        Alignment.CenterStart
                ) {
                    BasicTextField(
                        value = draft,
                        onValueChange = {
                            draft = it
                        },
                        modifier = Modifier
                            .fillMaxWidth(),
                        singleLine = true,
                        textStyle = TextStyle(
                            color = ink,
                            fontSize = 15.sp,
                            textDirection =
                                TextDirection.ContentOrRtl
                        ),
                        cursorBrush =
                            SolidColor(ink),
                        decorationBox = {
                                innerTextField ->
                            Box {
                                if (draft.isEmpty()) {
                                    Text(
                                        text =
                                            "איך אפשר לעזור..",
                                        color = fcaColor(Color(0xFF7B8995), FcaColorRole.SECONDARY),
                                        fontSize =
                                            15.sp
                                    )
                                }

                                innerTextField()
                            }
                        }
                    )
                }

                Spacer(
                    modifier = Modifier.width(
                        10.dp
                    )
                )

                IconButton(
                    onClick = {
                        if (
                            state.canSend(draft)
                        ) {
                            draft =
                                draftAfterChatSend(
                                    draft,
                                    { text -> send(text).also { if (it) scrollPolicy.sent() } }
                                )
                        }
                    },
                    enabled =
                        state.canSend(draft),
                    modifier = Modifier
                        .size(
                            48.dp
                        )
                        .background(
                            if (
                                state.canSend(draft)
                            ) {
                                ChatSendActive
                            } else {
                                ChatSendInactive
                            },
                            CircleShape
                        )
                ) {
                    Image(
                        painter = painterResource(
                            R.drawable.ic_send
                        ),
                        contentDescription =
                            "שליחה",
                        modifier = Modifier.size(28.dp),
                        colorFilter = if (LocalFcaDark.current) androidx.compose.ui.graphics.ColorFilter.tint(
                            if (state.canSend(draft)) LocalFcaColors.current.onSelected else LocalFcaColors.current.onDisabled
                        ) else null
                    )
                }
            }
        }

        // Fixed wordmark overlay.
        // It no longer occupies a separate header row.
        Box(
            modifier = Modifier
                .align(
                    Alignment.TopCenter
                )
                .fillMaxWidth()
                .windowInsetsPadding(
                    WindowInsets.safeDrawing.only(
                        WindowInsetsSides.Top
                    )
                )
                .padding(
                    horizontal = 16.dp,
                    vertical = 4.dp
                ),
            contentAlignment =
                Alignment.Center
        ) {
            val wordmarkBlend = if (LocalFcaDark.current) BlendMode.SrcOver else BlendMode.Multiply
            Image(
                painter = painterResource(
                    if (LocalFcaDark.current) R.drawable.family_car_agent_road_logo_1__dark else R.drawable.fca_header_wordmark
                ),
                contentDescription =
                    "Family Car Agent",
                modifier = Modifier
                    .widthIn(
                        max = 255.dp
                    )
                    .fillMaxWidth()
                    .height(
                        85.dp
                    )
                    .scale(
                        0.9f
                    )
                    .graphicsLayer {
                        compositingStrategy =
                            CompositingStrategy.Offscreen
                        blendMode =
                            wordmarkBlend
                    }
            )
        }
    }
}

private val ChatSendInactive: Color
    @Composable get() = fcaColor(Color(0xFFDDE5EA), FcaColorRole.ELEVATED)

private val ChatSendActive: Color
    @Composable get() = fcaColor(Color(0xFFB6C7D3), FcaColorRole.ACTION)

// Two separable nine-tap Gaussian-like passes. The radius varies smoothly per
// pixel: 0 at the wordmark bottom, 16dp at the window top. This is a sampled
// approximation to a spatially varying Gaussian, not a uniform blur/scrim.
// Pixels below the header return their input unchanged in BOTH passes.
private const val HeaderBlurShader = """
uniform shader content;
uniform float headerHeight;
uniform float maxRadius;
uniform float2 direction;

half4 main(float2 p) {
    if (p.y >= headerHeight) {
        return content.eval(p);
    }
    float progress = clamp(1.0 - p.y / headerHeight, 0.0, 1.0);
    float radius = maxRadius * progress * progress * (3.0 - 2.0 * progress);
    float2 step = direction * radius * 0.5;
    half4 color = content.eval(p) * 0.204162;
    color += (content.eval(p - step) + content.eval(p + step)) * 0.180174;
    color += (content.eval(p - step * 2.0) + content.eval(p + step * 2.0)) * 0.123832;
    color += (content.eval(p - step * 3.0) + content.eval(p + step * 3.0)) * 0.066282;
    color += (content.eval(p - step * 4.0) + content.eval(p + step * 4.0)) * 0.027631;
    return color;
}
"""

@Composable
private fun WaitingDots(animate: Boolean, ink: Color, modifier: Modifier) {
    val cycle = if (animate) rememberInfiniteTransition(label = "Waiting").animateFloat(
        0f, 1500f, infiniteRepeatable(tween(1500, easing = LinearEasing)), label = "Dot phase"
    ) else null
    Row(modifier.clearAndSetSemantics { contentDescription = "ממתין לתשובת הסוכן" }) {
        repeat(3) { index ->
            Text(".", color = ink, fontSize = 14.sp, modifier = Modifier.graphicsLayer {
                val time = cycle?.value ?: run {
                    alpha = 1f
                    scaleX = 1f
                    scaleY = 1f
                    return@graphicsLayer
                }
                val pulse = (0.5 - 0.5 * kotlin.math.cos((time - index * 200) * 2 * Math.PI / 1500)).toFloat()
                alpha = 0.3f + 0.7f * pulse
                scaleX = 0.85f + 0.30f * pulse
                scaleY = scaleX
                transformOrigin = TransformOrigin(0.5f, 0.75f)
            })
        }
    }
}

internal fun safeChatAnswer(text: String): AnnotatedString = buildAnnotatedString {
    val pattern = Regex("\\[([^\\]]+)\\]\\((https://[^)]+)\\)")
    var offset = 0
    fun clean(value: String) = value.replace(Regex("[*`#]+"), "")
    for (match in pattern.findAll(text)) {
        append(clean(text.substring(offset, match.range.first)))
        val url = runCatching { java.net.URI(match.groupValues[2]) }.getOrNull()
        if (url?.scheme == "https" && url.host == "familycaragent.com" && url.rawUserInfo == null && url.port == -1) {
            withLink(LinkAnnotation.Url(url.toString())) { append(clean(match.groupValues[1])) }
        } else append(clean(match.groupValues[1]))
        offset = match.range.last + 1
    }
    append(clean(text.substring(offset)))
}

@Composable
internal fun AIConsentControls(state:ChatState,refresh:()->Unit,decide:(String)->Unit,firstEntry:Boolean=false) {
    val consentContext=androidx.compose.ui.platform.LocalContext.current
    var opened by remember { mutableStateOf(false) }
    var dismissed by remember { mutableStateOf(false) }
    val value=state.aiConsent
    val show=opened || (firstEntry && value?.state=="undecided" && !dismissed)
    Column {
        if(state.consentError) Text("לא התקבל אישור מהשרת לשינוי ההסכמה. יש לבדוק שוב את המצב לפני המשך.")
        if (!firstEntry) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("הסכמה לשימוש בסוכן", Modifier.weight(1f), color = LocalFcaColors.current.text)
                Switch(
                    checked = value?.allowed == true,
                    onCheckedChange = { opened = true },
                    enabled = value != null && !state.consentBusy,
                    modifier = Modifier.semantics { contentDescription = "הסכמה לשימוש בסוכן" },
                    colors = SwitchDefaults.colors(
                        checkedTrackColor = fcaColor(Color(0xFF326CB6), FcaColorRole.ACTION),
                        uncheckedTrackColor = fcaColor(Color(0xFFE4E9EF), FcaColorRole.BORDER)
                    )
                )
            }
        }
        if (state.consentError) {
            TextButton(onClick = refresh, enabled = !state.consentBusy) { Text("בדיקת מצב ההסכמה") }
        } else if (firstEntry && value != null && !value.allowed) {
            TextButton(onClick = { opened = true }, enabled = !state.consentBusy) { Text("הפעלת הסוכן החכם") }
        }
    }
    if(show) AlertDialog(
        containerColor=LocalFcaColors.current.surface,
        titleContentColor=LocalFcaColors.current.text,
        textContentColor=LocalFcaColors.current.secondaryText,
        onDismissRequest={ if(!state.consentBusy) { opened=false;dismissed=true } },
        title={ Text("שימוש בסוכן החכם") },
        text={ Column(Modifier.verticalScroll(rememberScrollState())) { Text(AI_CONSENT_NOTICE)
            TextButton(onClick={openPublicLink(consentContext, PRIVACY.url)}) { Text("מדיניות הפרטיות") }
            if(state.consentError) Text("השינוי לא אושר בשרת. סגור את החלונית ובדוק שוב את המצב.") } },
        confirmButton={ TextButton(enabled=value!=null && !state.consentBusy,onClick={decide(if(value?.allowed==true) "revoked" else "granted")}) {
            Text(if(value?.allowed==true) "ביטול הסכמה" else "אני מסכים/ה") } },
        dismissButton={ if(value?.allowed != true) { TextButton(enabled=value!=null && !state.consentBusy,onClick={decide("declined")}) { Text("לא עכשיו") } } })
    LaunchedEffect(value?.revision) { if(value!=null && value.state!="undecided") { opened=false;dismissed=true } }
}
private const val AI_CONSENT_NOTICE = "הסוכן החכם נעזר בשירותי OpenAI כדי להבין את הבקשות שלך ולספק תשובות. לצורך כך מועברים תוכן השיחה ופרטי משפחה ורכבים הרלוונטיים לבקשה.\n\nהשימוש בסוכן הוא לבחירתך, וניתן לבטל את ההסכמה בכל עת בהגדרות. ללא הסכמה, ניתן להמשיך להשתמש בשאר האפליקציה."
