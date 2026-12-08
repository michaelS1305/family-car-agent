package il.fca.companion.ads

import android.app.Application
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], application = Application::class)
class ChatAdsControllerTest {
    private val now = Instant.parse("2026-12-06T12:00:00Z")
    private class Handle : NativeAdHandle { var destroyed = 0; override fun destroy() { destroyed++ } }
    private inner class Fixture(scope: CoroutineScope) {
        var owner: String? = "synthetic"
        var consent = true
        var clock = 1000L
        var policy: AdPolicy? = AdPolicy("test", 1, 300, now)
        var error = false
        var claimError = false
        var grant: AdPermit? = null
        var status = "granted"
        val claims = mutableListOf<String>()
        var policyGate: CompletableDeferred<Unit>? = null
        var policies = 0
        var loads = 0
        var pending: ((NativeAdHandle?) -> Unit)? = null
        var allowed: (() -> Boolean)? = null
        var gate: CompletableDeferred<Unit>? = null
        val controller = ChatAdsController(object : ChatAdsGateway {
            override suspend fun policy(owner: String): AdPolicy? { policies++; policyGate?.await(); if(error) error("offline"); return policy }
            override suspend fun claim(owner: String, requestId: String, sessionStart: Instant): AdClaim {
                assertEquals(now, sessionStart); claims += requestId; gate?.await()
                if(claimError) error("lost claim response")
                return AdClaim(status, if(status == "granted") grant ?: AdPermit("test", 1, UUID.randomUUID().toString(), requestId, now, now.plusSeconds(300)) else null)
            }
        }, object : NativeAdSource {
            override fun load(units: AdUnits, valid: () -> Boolean, completed: (NativeAdHandle?) -> Unit) {
                loads++; allowed=valid; pending=completed
            }
        }, scope, { owner }, { consent }, { AdIdentifiers.select(it,"dev",false,"unused","unused") }, {clock})
        suspend fun enter() { controller.enter(); yield() }
        suspend fun answer(id: String = UUID.randomUUID().toString()): String {
            controller.requestStarted(id); controller.answerReady(id); controller.answerDisplayed(id); yield(); return id
        }
        fun complete(handle: Handle? = Handle()): Handle? {
            val callback = pending!!; pending = null
            callback(handle) // Completion may synchronously start the next load.
            return handle
        }
    }
    @Test fun offConsentAndCommercialCannotLoad() = runBlocking {
        for(mode in listOf("off", "commercial", "test")) {
            val f=Fixture(this); f.policy=if(mode=="off") null else AdPolicy(mode,1,300,now)
            if(mode=="test") f.consent=false
            f.enter(); f.answer(); assertTrue(f.claims.isEmpty()); assertEquals(0,f.loads); f.controller.leave()
        }
    }
    @Test fun displayAfterAnswerOnlyAndDuplicateEventsDoNotClaimAgain() = runBlocking {
        val f=Fixture(this); f.enter(); val id=UUID.randomUUID().toString()
        f.controller.answerReady(id); f.controller.answerDisplayed(id); yield(); assertTrue(f.claims.isEmpty())
        f.controller.requestStarted(id); f.controller.answerReady(id); yield(); assertTrue(f.claims.isEmpty())
        f.controller.answerDisplayed(id); yield(); val h=f.complete()!!
        assertEquals(id,f.controller.visible!!.anchor)
        repeat(3) { f.controller.answerReady(id); f.controller.answerDisplayed(id) }; yield()
        assertEquals(1,f.claims.size); assertEquals(1,f.loads)
        f.controller.leave(); assertEquals(1,h.destroyed)
    }
    @Test fun noFillRetainsPreviousAndSuccessfulReplacementDestroysIt() = runBlocking {
        val f=Fixture(this); f.enter(); val first=f.answer(); val old=f.complete()!!
        f.answer(); f.complete(null); assertEquals(first,f.controller.visible!!.anchor); assertEquals(0,old.destroyed)
        val next=f.answer(); val fresh=f.complete()!!
        assertEquals(next,f.controller.visible!!.anchor); assertEquals(1,old.destroyed)
        f.controller.leave(); assertEquals(1,fresh.destroyed)
    }
    @Test fun exitReentryAndOldHistoryNeverReplay() = runBlocking {
        val f=Fixture(this); f.enter(); val id=f.answer(); val callback=f.pending!!
        f.controller.leave(); f.enter(); val late=Handle(); callback(late)
        assertEquals(1,late.destroyed); assertNull(f.controller.visible)
        f.controller.answerReady(id); f.controller.answerDisplayed(id); yield()
        assertEquals(1,f.claims.size); f.controller.leave()
    }
    @Test fun ownerConsentAndPolicyInvalidationFenceLateLoads() = runBlocking {
        for(reason in listOf("owner","consent","off","version","error")) {
            val f=Fixture(this); f.enter(); f.answer()
            when(reason) {
                "owner" -> f.owner="another"
                "consent" -> { f.consent=false; f.controller.consentChanged() }
                "off" -> { f.policy=null; f.controller.refresh() }
                "version" -> { f.policy=f.policy!!.copy(version=2); f.controller.refresh() }
                else -> { f.error=true; f.controller.refresh() }
            }
            yield(); val h=f.complete()!!; assertNull(reason,f.controller.visible); assertEquals(reason,1,h.destroyed)
            f.controller.leave()
        }
    }
    @Test fun expiredAndOversizedPermitsNeverLoad() = runBlocking {
        for(seconds in listOf(0L,301L)) {
            val f=Fixture(this); f.enter(); val id=UUID.randomUUID().toString()
            f.grant=AdPermit("test",1,UUID.randomUUID().toString(),id,now,now.plusSeconds(seconds))
            f.answer(id); assertEquals(0,f.loads); f.controller.leave()
        }
    }
    @Test fun roundTripAndLateCallbackCannotExtendPermit() = runBlocking {
        val f=Fixture(this); f.enter(); f.gate=CompletableDeferred(); f.answer()
        f.clock+=300_000; f.gate!!.complete(Unit); yield(); assertEquals(0,f.loads); f.controller.leave()
        val g=Fixture(this); g.enter(); g.answer(); g.clock+=300_001
        val h=g.complete()!!; assertEquals(1,h.destroyed); assertNull(g.controller.visible); g.controller.leave()
    }
    @Test fun timerRemovesAdAndNoPeriodicNetwork() = runBlocking {
        val f=Fixture(this); f.enter(); val id=UUID.randomUUID().toString()
        f.grant=AdPermit("test",1,UUID.randomUUID().toString(),id,now,now.plusMillis(20))
        f.answer(id); val h=f.complete()!!; val reads=f.policies
        delay(60); assertNull(f.controller.visible); assertEquals(1,h.destroyed); assertEquals(reads,f.policies)
        f.controller.leave()
    }
    @Test fun noConcurrentLoadOrRetryAfterClaimResponseLost() = runBlocking {
        val f=Fixture(this); f.enter(); f.answer(); f.answer(); assertEquals(1,f.loads); assertEquals(1,f.claims.size)
        f.claimError=true; f.complete(null); yield(); val id=f.claims.last()
        repeat(3) { f.controller.requestStarted(id); f.controller.answerReady(id); f.controller.answerDisplayed(id) }; yield()
        assertEquals(2,f.claims.size); assertEquals(1,f.loads); f.controller.leave()
    }
    @Test fun missingAnchorRemovesAdAndServerNonGrantsCannotLoad() = runBlocking {
        val f=Fixture(this); f.enter(); f.answer(); val h=f.complete()!!
        f.controller.retainAnchors(emptySet()); assertNull(f.controller.visible); assertEquals(1,h.destroyed)
        for(status in listOf("not_due","expired","already_consumed","disabled","unavailable")) {
            f.status=status; f.answer()
        }
        assertEquals(1,f.loads); f.controller.leave()
    }
    @Test fun newAnswersRefreshAnInitiallyOffPolicyWithoutReentryOrPolling() = runBlocking {
        val f=Fixture(this);f.policy=null;f.enter();assertEquals(1,f.policies)
        f.answer();assertEquals(2,f.policies);assertEquals(0,f.loads)
        f.policy=AdPolicy("test",1,300,now);f.answer();assertEquals(3,f.policies);assertEquals(1,f.loads)
        f.complete();f.controller.leave()
    }
    @Test fun noConsentStillRefreshesPolicyButCannotClaim() = runBlocking {
        val f=Fixture(this);f.consent=false;f.enter();f.answer()
        assertEquals(2,f.policies);assertTrue(f.claims.isEmpty());assertEquals(0,f.loads);f.controller.leave()
    }
    @Test fun visibleAdIsRemovedWhenPolicyReadFails() = runBlocking {
        val f=Fixture(this); f.enter(); f.answer(); val h=f.complete()!!
        f.error=true; f.controller.refresh(); yield()
        assertNull(f.controller.visible); assertEquals(1,h.destroyed); f.controller.leave()
    }
    @Test fun answerWaitsForRefreshAndClaimsOnceWithoutAnotherDisplayEvent() = runBlocking {
        val f=Fixture(this); f.enter(); f.policyGate=CompletableDeferred()
        f.controller.refresh(); yield()
        val id=f.answer()
        repeat(3) { f.controller.answerReady(id); f.controller.answerDisplayed(id) }
        assertTrue(f.claims.isEmpty())
        f.policyGate!!.complete(Unit); repeat(4) { yield() }
        assertEquals(listOf(id),f.claims); assertEquals(1,f.loads)
        f.complete(); f.controller.leave()
    }
    @Test fun answerWaitsForNativeLoadAndClaimsOnceOnSuccessOrNoFill() = runBlocking {
        for(success in listOf(true,false)) {
            val f=Fixture(this); f.enter(); val first=f.answer(); val second=f.answer()
            repeat(3) { f.controller.answerDisplayed(second) }
            assertEquals(listOf(first),f.claims)
            f.complete(if(success) Handle() else null); repeat(3) { yield() }
            assertEquals(listOf(first,second),f.claims); assertEquals(2,f.loads)
            f.complete(); f.controller.leave()
        }
    }
    @Test fun queuedAnswersExpireWithoutClaimOrPolling() = runBlocking {
        val f=Fixture(this); f.enter(); f.answer(); f.answer()
        val reads=f.policies; f.clock+=300_001
        f.complete(null); repeat(3) { yield() }
        assertEquals(1,f.claims.size); assertEquals(reads,f.policies)
        f.controller.leave()
    }
    @Test fun exitClearsWaitingAnswersAndLateCallbackCannotDrainNewSession() = runBlocking {
        val f=Fixture(this); f.enter(); f.answer(); val old=f.pending!!; val waiting=f.answer()
        f.controller.leave(); f.enter(); old(Handle()); repeat(2) { yield() }
        f.controller.answerReady(waiting); f.controller.answerDisplayed(waiting); yield()
        assertEquals(1,f.claims.size)
        val fresh=f.answer(); assertEquals(fresh,f.claims.last()); assertEquals(2,f.claims.size)
        f.complete(); f.controller.leave()
    }
    @Test fun waitingAnswerIsDiscardedOnPolicyChangeOrConsentLoss() = runBlocking {
        for(reason in listOf("version","off","consent","error")) {
            val f=Fixture(this); f.enter(); f.answer(); f.answer()
            when(reason) {
                "version" -> f.policy=f.policy!!.copy(version=2)
                "off" -> f.policy=null
                "consent" -> f.consent=false
                else -> f.error=true
            }
            f.controller.refresh(); yield(); f.complete(null); repeat(3) { yield() }
            assertEquals(reason,1,f.claims.size); f.controller.leave()
        }
    }
    @Test fun answerWaitingOnClaimIsProcessedAfterClaimAndLoadFinish() = runBlocking {
        val f=Fixture(this); f.enter(); f.gate=CompletableDeferred()
        val first=f.answer(); val second=f.answer()
        assertEquals(listOf(first),f.claims)
        f.gate!!.complete(Unit); yield(); assertEquals(1,f.loads)
        f.complete(null); repeat(3) { yield() }
        assertEquals(listOf(first,second),f.claims)
        f.complete(); f.controller.leave()
    }

    @Test fun deadlineAlsoCheckedAfterSlowPolicyResponse() = runBlocking {
        val f=Fixture(this); f.enter(); f.policyGate=CompletableDeferred()
        f.answer(); f.clock+=300_001
        f.policyGate!!.complete(Unit); repeat(3) { yield() }
        assertTrue(f.claims.isEmpty()); assertEquals(0,f.loads); f.controller.leave()
    }
    @Test fun immediateCompletionCannotLeaveAStaleWorkReference() = runBlocking {
        val f=Fixture(CoroutineScope(coroutineContext + Dispatchers.Unconfined))
        f.enter(); f.answer(); val second=f.answer()
        f.complete(null); yield()
        assertEquals(2,f.claims.size); assertEquals(second,f.claims.last())
        f.complete(); f.controller.refresh(); yield(); f.answer()
        assertEquals(3,f.claims.size); f.complete(); f.controller.leave()
    }

}
