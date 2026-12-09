
package il.fca.companion.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import il.fca.companion.R

internal enum class AppMode {
    CHAT,
    DASHBOARD
}

internal class AppShellState {
    private var companionHint = false

    fun openCompanionVehicles() {
        if (
            mode != AppMode.DASHBOARD ||
            category != DashboardCategory.SETTINGS
        ) return

        openCategory(DashboardCategory.VEHICLES)
        companionHint = true
    }

    fun takeCompanionHint(): Boolean =
        companionHint.also { companionHint = false }

    var mode by mutableStateOf(AppMode.CHAT)
        private set

    var category by mutableStateOf<DashboardCategory?>(null)
        private set

    fun select(value: AppMode) {
        companionHint = false
        category = null
        mode = value
    }

    fun openCategory(value: DashboardCategory) {
        companionHint = false
        if (mode == AppMode.DASHBOARD) {
            category = value
        }
    }
    fun openFirstVehicleSetup() {
        select(AppMode.DASHBOARD)
        openCategory(DashboardCategory.VEHICLES)
    }

    fun back() {
        companionHint = false

        if (category != null) {
            category = null
        } else {
            mode = AppMode.CHAT
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun AuthenticatedAppShell(
    chat: ChatViewModel,
    authenticatedName: String,
    logout: () -> Unit,
    logoutBusy: Boolean,
    logoutError: String?,
    history: HistoryViewModel,
    familyId: Long?,
    vehicles: VehiclesViewModel,
    family: FamilyViewModel,
    booking: BookingViewModel,
    account: AccountSettingsModel? = null,
    firstVehicleSetup: FirstVehicleSetupState? = null,
    setupIdentity: VehiclesIdentity? = null
) {
    val state = remember {
        AppShellState()
    }
    val context = androidx.compose.ui.platform.LocalContext.current
    val app = context.applicationContext as? il.fca.companion.FcaApplication
    val consent = il.fca.companion.ads.LocalAdConsent.current
    val scope = rememberCoroutineScope()
    val lifecycle = androidx.lifecycle.compose.LocalLifecycleOwner.current.lifecycle
    var resumed by remember(lifecycle) { mutableStateOf(lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)) }
    DisposableEffect(lifecycle) {
        val observer = androidx.lifecycle.LifecycleEventObserver { _, _ ->
            resumed = lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)
        }
        lifecycle.addObserver(observer)
        onDispose { lifecycle.removeObserver(observer) }
    }
    val ads = remember(app, consent, chat.ownerGeneration, familyId) {
        if (app == null || consent == null || familyId == null) null else
            il.fca.companion.ads.ChatAdsController(
                il.fca.companion.ads.ChatAdsApi(app.api), il.fca.companion.ads.GoogleNativeAds.source(app), scope,
                identity = { app.store.activeOwner()?.takeIf { it == app.auth.owner() } },
                consent = { consent.canRequestAds },
                units = { mode -> il.fca.companion.ads.AdIdentifiers.select(mode,
                    il.fca.companion.BuildConfig.FLAVOR, il.fca.companion.BuildConfig.ADS_COMMERCIAL_ENABLED,
                    il.fca.companion.BuildConfig.ADMOB_APP_ID, il.fca.companion.BuildConfig.ADMOB_NATIVE_UNIT_ID) })
    }
    // Chat stays composed behind the dashboard; ads must not stay active there.
    DisposableEffect(ads, state.mode, resumed, logoutBusy, consent?.revision) {
        if (state.mode == AppMode.CHAT && resumed && !logoutBusy) {
            ads?.enter()
            chat.adEvents = ads
        }
        onDispose {
            if (chat.adEvents === ads) chat.adEvents = null
            ads?.leave()
        }
    }
    LaunchedEffect(state.mode, state.category, chat.ownerGeneration) { if(state.category==null) { chat.refreshQuota(); if(state.mode != AppMode.DASHBOARD) chat.refreshConsent() } }
    LaunchedEffect(firstVehicleSetup, setupIdentity) {
        if (firstVehicleSetup != null && setupIdentity != null) {
            firstVehicleSetup.activate(setupIdentity)
            if (firstVehicleSetup.needsCheck(setupIdentity)) vehicles.start()
        }
    }
    SideEffect {
        if (firstVehicleSetup != null && setupIdentity != null)
            firstVehicleSetup.observe(setupIdentity, vehicles.state)
    }
    if (firstVehicleSetup?.visible(setupIdentity, vehicles.state) == true && !logoutBusy &&
        account?.state?.dialog != true && account?.state?.protected != true) {
        FirstVehicleSetupDialog(
            dismiss = { setupIdentity?.let { firstVehicleSetup.dismiss(it) } },
            setup = {
                setupIdentity?.let {
                    if (firstVehicleSetup.dismiss(it)) state.openFirstVehicleSetup()
                }
            })
    }

    /*
     * Used to hide the bottom Chat/Dashboard slider
     * while the software keyboard is visible.
     *
     * IME layout spacing for the authenticated shell
     * is handled by imePadding() on the outer Column.
     */
    val imeVisible = WindowInsets.isImeVisible

    val headerFadeHeight = with(LocalDensity.current) {
        WindowInsets.statusBars.getTop(this).toFloat() +
                89.dp.toPx()
    }

    BackHandler(
        enabled = state.mode == AppMode.DASHBOARD
    ) {
        state.back()
    }

    Box(Modifier.fillMaxSize()) {

        Column(
            modifier = Modifier
                .fillMaxSize()
                .background(fcaColor(Color(0xFFF6F7F7), FcaColorRole.BACKGROUND))
                .windowInsetsPadding(
                    WindowInsets.safeDrawing.only(
                        WindowInsetsSides.Horizontal
                    )
                )
                .imePadding()
        ) {

            /*
             * Main application content.
             */
            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
            ) {

                ChatScreen(
                    state = chat.state,
                    consentControls = { if(state.mode != AppMode.DASHBOARD) AIConsentControls(chat.state,{chat.refreshConsent()},{chat.refreshConsent(it)},true) },
                    ads = ads,
                    send = chat::sendMessage,
                    retry = chat::retryPendingRequest,
                    retryMessage = chat::retryMessage,
                    canRetryMessage = chat::canRetryMessage,
                    reloadHistory = chat::loadHistory,
                    userName = authenticatedName,
                    decide = chat::decide,
                    loadOlder = chat::loadOlder, onConnected = chat::connected, onNetworkChanged = chat::networkChanged, onBackground = chat::background
                )

                androidx.compose.animation.AnimatedVisibility(
                    visible = state.mode == AppMode.DASHBOARD,
                    modifier = Modifier
                        .fillMaxSize()
                        .windowInsetsPadding(
                            WindowInsets.safeDrawing.only(
                                WindowInsetsSides.Top
                            )
                        ),
                    enter = fadeIn() +
                            slideInVertically {
                                it / 30
                            },
                    exit = fadeOut() +
                            slideOutVertically {
                                it / 30
                            }
                ) {

                    Box(
                        modifier = Modifier
                            .fillMaxSize()
                            .background(
                                fcaColor(Color(0xFFF6F7F7), FcaColorRole.BACKGROUND).copy(
                                    alpha = 0.98f
                                )
                            ),
                        contentAlignment = Alignment.Center
                    ) {

                        val category = state.category

                        if (category == null) {
                            DashboardScreen(
                                authenticatedName,
                                state::openCategory,
                                logout,
                                logoutBusy,
                                logoutError, chat.state.quota, chat.state.quotaStale, chat.state.quotaLoading
                            )
                        } else if (
                            category == DashboardCategory.HISTORY
                        ) {
                            HistoryScreen(
                                history,
                                familyId,
                                state::back
                            )
                        } else if (
                            category == DashboardCategory.VEHICLES
                        ) {
                            val showHint = remember {
                                state.takeCompanionHint()
                            }

                            val snackbar = remember {
                                androidx.compose.material3.SnackbarHostState()
                            }

                            LaunchedEffect(Unit) {
                                if (showHint) {
                                    snackbar.showSnackbar(
                                        COMPANION_VEHICLES_HINT,
                                        duration =
                                            androidx.compose.material3.SnackbarDuration.Short
                                    )
                                }
                            }

                            VehiclesScreen(
                                vehicles,
                                familyId,
                                state::back
                            )

                            CompositionLocalProvider(
                                androidx.compose.ui.platform.LocalLayoutDirection
                                        provides androidx.compose.ui.unit.LayoutDirection.Rtl
                            ) {
                                androidx.compose.material3.SnackbarHost(
                                    snackbar,
                                    Modifier
                                        .align(Alignment.BottomCenter)
                                        .navigationBarsPadding()
                                )
                            }
                        } else if (
                            category == DashboardCategory.FAMILY
                        ) {
                            FamilyScreen(
                                family,
                                familyId,
                                state::back
                            )
                        } else if (
                            category == DashboardCategory.BOOKING_CENTER
                        ) {
                            BookingScreen(
                                booking,
                                state::back
                            )
                        } else if (
                            category == DashboardCategory.SETTINGS
                        ) {
                            SettingsScreen(
                                consentControls = { LaunchedEffect(Unit) { chat.refreshConsent() };AIConsentControls(chat.state,{chat.refreshConsent()},{chat.refreshConsent(it)}) },
                                authenticatedName = authenticatedName,
                                logout = logout,
                                logoutBusy = logoutBusy,
                                account = account,
                                openFamily = {
                                    state.openCategory(
                                        DashboardCategory.FAMILY
                                    )
                                },
                                openCompanion =
                                    state::openCompanionVehicles,
                                back = state::back
                            )
                        } else {
                            DashboardCategoryPlaceholder(
                                category,
                                state::back
                            )
                        }
                    }
                }
            }

            /*
             * Bottom Chat / Dashboard slider.
             *
             * Completely removed from the layout
             * while the IME is open.
             */
            if (
                !imeVisible &&
                state.category != DashboardCategory.HISTORY &&
                state.category != DashboardCategory.VEHICLES &&
                state.category != DashboardCategory.FAMILY &&
                state.category != DashboardCategory.BOOKING_CENTER &&
                state.category != DashboardCategory.SETTINGS
            ) {

                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .navigationBarsPadding()
                        .padding(bottom = 2.dp)
                        .height(57.6.dp),
                    contentAlignment = Alignment.Center
                ) {

                    BoxWithConstraints(
                        modifier = Modifier
                            .padding(horizontal = 12.dp)
                            .scale(0.8f)
                            .widthIn(max = 340.dp)
                            .fillMaxWidth()
                            .requiredHeight(72.dp)
                            .background(
                                color = fcaColor(Color.White, FcaColorRole.SURFACE).copy(
                                    alpha = 0.8f
                                ),
                                shape = RoundedCornerShape(50)
                            )
                            .border(
                                width = 1.dp,
                                color = fcaColor(Color(0xFFE0E5E7), FcaColorRole.BORDER),
                                shape = RoundedCornerShape(50)
                            )
                    ) {

                        val position by animateFloatAsState(
                            targetValue =
                                if (state.mode == AppMode.CHAT) {
                                    0f
                                } else {
                                    1f
                                },
                            label = "mode"
                        )

                        /*
                         * Selected half of the slider.
                         */
                        Box(
                            modifier = Modifier
                                .padding(4.dp)
                                .offset(
                                    x = (maxWidth / 2) * position
                                )
                                .width(
                                    maxWidth / 2 - 8.dp
                                )
                                .fillMaxHeight()
                                .background(
                                    color = fcaColor(Color(0xFFE4EBEF), FcaColorRole.ELEVATED),
                                    shape = RoundedCornerShape(50)
                                )
                        )

                        /*
                         * Chat and Dashboard controls.
                         */
                        Row(
                            modifier = Modifier.fillMaxSize()
                        ) {

                            AppMode.entries.forEach { mode ->

                                Row(
                                    modifier = Modifier
                                        .weight(1f)
                                        .fillMaxHeight()
                                        .selectable(
                                            selected = state.mode == mode,
                                            onClick = {
                                                state.select(mode)
                                            }
                                        ),
                                    horizontalArrangement =
                                        Arrangement.Center,
                                    verticalAlignment =
                                        Alignment.CenterVertically
                                ) {

                                    Image(
                                        painter = painterResource(
                                            if (mode == AppMode.CHAT) {
                                                R.drawable.chat_icon
                                            } else {
                                                R.drawable.dashboard_icon
                                            }
                                        ),
                                        contentDescription =
                                            if (mode == AppMode.CHAT) {
                                                "צ׳אט"
                                            } else {
                                                "דשבורד"
                                            },
                                        modifier =
                                            Modifier.requiredSize(
                                                67.2.dp
                                            )
                                    , colorFilter = fcaControlIconFilter())
                                }
                            }
                        }
                    }
                }
            }
        }

        /*
         * Sibling of inset content:
         * window-origin drawing without consuming insets.
         */
        if (state.mode == AppMode.CHAT) {
            val palette = fcaPalette()
            Canvas(Modifier.matchParentSize()) {
                drawRect(
                    brush = Brush.verticalGradient(
                        0f to palette.resolve(Color(0xFFE4EBEF), FcaColorRole.ELEVATED).copy(
                            alpha = .8f
                        ),
                        .4f to palette.resolve(Color(0xFFE4EBEF), FcaColorRole.ELEVATED).copy(
                            alpha = .5f
                        ),
                        .75f to palette.resolve(Color(0xFFE4EBEF), FcaColorRole.ELEVATED).copy(
                            alpha = .18f
                        ),
                        1f to palette.resolve(Color(0xFFE4EBEF), FcaColorRole.ELEVATED).copy(
                            alpha = 0f
                        ),
                        endY = headerFadeHeight
                    ),
                    size = Size(
                        size.width,
                        headerFadeHeight
                    ),
                    blendMode = BlendMode.Multiply
                )
            }
        }


    }
}

@Composable
private fun GaugeIcon() {
    val ink = fcaColor(Color(0xFF243341), FcaColorRole.TEXT)
    Canvas(
        modifier = Modifier.size(24.dp)
    ) {

        drawArc(
            color = ink,
            startAngle = 150f,
            sweepAngle = 240f,
            useCenter = false,
            style = Stroke(
                width = 1.6.dp.toPx()
            )
        )

        drawLine(
            color = ink,
            start = center,
            end = Offset(
                x = size.width * 0.75f,
                y = size.height * 0.28f
            ),
            strokeWidth = 1.6.dp.toPx()
        )

        drawCircle(
            color = ink,
            radius = 1.8.dp.toPx(),
            center = center
        )
    }
}
