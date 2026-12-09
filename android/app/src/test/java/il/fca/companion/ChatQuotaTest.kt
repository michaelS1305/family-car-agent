package il.fca.companion
import android.app.Application
import il.fca.companion.net.*
import il.fca.companion.ui.*
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
@RunWith(RobolectricTestRunner::class)
@Config(sdk=[36],application=Application::class)
class ChatQuotaTest {
    private fun quota(day:Boolean=false,month:Boolean=false)=ChatQuota(
        ChatQuotaPeriod(if(day) 0 else 75,day,"2027-01-02T00:00:00Z"),
        ChatQuotaPeriod(if(month) 0 else 92,month,"2027-02-01T00:00:00Z"),"2027-01-01T12:00:00Z")
    @Test fun availabilityAndDraft() {
        for(day in listOf(false,true)) for(month in listOf(false,true)) {
            val q=quota(day,month);val state=ChatState(aiConsent=AIConsent("granted","openai-1",1,true),historyLoaded=true,quota=q)
            assertEquals(!day && !month,state.canSend("שלום"))
            assertEquals(if(month) "המכסה החודשית מוצתה" else if(day) "המכסה היומית מוצתה" else null,q.hint)
            if(q.blocked) assertEquals("שלום",draftAfterChatSend("שלום") {state.canSend(it)})
        }
        assertTrue(ChatState(aiConsent=AIConsent("granted","openai-1",1,true),historyLoaded=true).canSend("שלום"))
    }
    @Test fun sharedRefreshStaleAndOwnerIsolation()=runBlocking {
        var owner="A";var value=quota(true);var fail=false;var reads=0;var sends=0
        val gateway=object:ChatGateway {
            override suspend fun aiConsent(owner:String,decision:String?,previous:AIConsent?)=AIConsent("granted","openai-1",1,true)
            override suspend fun quota(owner:String):ChatQuota {reads++;if(fail) error("offline");return value}
            override suspend fun history(owner:String)=emptyList<ChatMessage>()
            override suspend fun send(owner:String,requestId:String,message:String):ChatReply {sends++;error("unexpected")}
        }
        val vm=ChatViewModel(gateway,{owner},testScope=this)
        vm.refreshConsent();yield()
        vm.refreshQuota();vm.refreshQuota();yield();assertEquals(1,reads)
        assertFalse(vm.sendMessage("draft"));assertEquals(0,sends)
        fail=true;vm.refreshQuota();yield();assertTrue(vm.state.quotaStale);assertTrue(vm.state.quota!!.blocked)
        fail=false;value=quota();vm.refreshQuota();yield();assertFalse(vm.state.quota!!.blocked)
        owner="B";vm.activateOwner();assertNull(vm.state.quota)
    }
    @Test fun quotaRejectionRefreshesButDoesNotBlockRecovery()=runBlocking {
        var value=quota();var calls=0
        val gateway=object:ChatGateway {
            override suspend fun aiConsent(owner:String,decision:String?,previous:AIConsent?)=AIConsent("granted","openai-1",1,true)
            override suspend fun quota(owner:String)=value
            override suspend fun history(owner:String)=emptyList<ChatMessage>()
            override suspend fun send(owner:String,requestId:String,message:String):ChatReply {
                calls++;value=quota(true)
                if(calls==1) throw ChatFailure(ChatFailure.Kind.RATE_LIMITED,code="AI_USER_QUOTA_EXCEEDED",retryable=true)
                return ChatReply(requestId,ChatMessage(requestId,"assistant","receipt",java.time.Instant.now().toString(),"completed"))
            }
        }
        val vm=ChatViewModel(gateway,{"A"},testScope=this)
        vm.refreshConsent();yield()
        assertTrue(vm.sendMessage("original"));repeat(5){yield()}
        assertEquals("המכסה היומית מוצתה",vm.state.quota?.hint)
        assertFalse(vm.sendMessage("new"));assertTrue(vm.retryPendingRequest());repeat(5){yield()}
        assertEquals(2,calls);assertNull(vm.state.pendingRequest)
    }
    @Test fun oneShotResetFetchesAuthoritativeState()=runBlocking {
        var reads=0
        val gateway=object:ChatGateway {
            override suspend fun aiConsent(owner:String,decision:String?,previous:AIConsent?)=AIConsent("granted","openai-1",1,true)
            override suspend fun quota(owner:String):ChatQuota {
                reads++
                return if(reads==1) quota(true).copy(daily=ChatQuotaPeriod(0,true,"2027-01-01T12:00:00.050Z")) else quota()
            }
            override suspend fun history(owner:String)=emptyList<ChatMessage>()
            override suspend fun send(owner:String,requestId:String,message:String):ChatReply=error("no inference")
        }
        val vm=ChatViewModel(gateway,{"A"},testScope=this,timerScope=this)
        vm.refreshConsent();yield()
        vm.enter();yield();assertTrue(vm.state.quota!!.blocked)
        withTimeout(2000) { while(reads<2) delay(10) }
        yield();assertFalse(vm.state.quota!!.blocked);assertEquals(2,reads);vm.background()
    }
    @Test fun exhaustedQuotaStillAllowsStructuredDecisions()=runBlocking {
        for(approve in listOf(true,false)) {
            val origin=java.util.UUID.randomUUID().toString();var decision:String?=null
            val card=ChatProposal(java.util.UUID.randomUUID().toString(),1,"pending","action",emptyList(),origin)
            val gateway=object:ChatGateway {
            override suspend fun aiConsent(owner:String,decision:String?,previous:AIConsent?)=AIConsent("granted","openai-1",1,true)
                override suspend fun quota(owner:String)=quota(true,true)
                override suspend fun agentEnabled(owner:String)=true
                override suspend fun history(owner:String)=listOf(ChatMessage(origin,"assistant","source",java.time.Instant.now().toString(),"completed"))
                override suspend fun proposals(owner:String)=listOf(card)
                override suspend fun send(owner:String,requestId:String,message:String):ChatReply=error("no inference")
                override suspend fun submit(request:PendingChatRequest):ChatReply {
                    decision=request.decision
                    return ChatReply(request.requestId,ChatMessage(request.requestId,"assistant","",java.time.Instant.now().toString(),"completed"))
                }
            }
            val vm=ChatViewModel(gateway,{"A"},testScope=this)
        vm.refreshConsent();yield()
            vm.loadHistory();vm.refreshQuota();repeat(5){yield()}
            assertFalse(vm.sendMessage("new"));assertTrue(vm.decide(card,approve));repeat(5){yield()}
            assertEquals(if(approve) "approve" else "cancel",org.json.JSONObject(decision!!).getString("decision"))
        }
    }
}
