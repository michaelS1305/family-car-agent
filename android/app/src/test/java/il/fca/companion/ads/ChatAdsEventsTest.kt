package il.fca.companion.ads

import android.app.Application
import il.fca.companion.net.*
import il.fca.companion.ui.*
import java.time.Instant
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[36],application=Application::class)
class ChatAdsEventsTest {
    private val id="123e4567-e89b-42d3-a456-426614174000"
    @Test fun liveMessageEventsDoNotDelayChatAndHistoryDoesNotEmitEvents()=runBlocking {
        val calls=mutableListOf<String>()
        var fail=true
        val api=object:ChatGateway {
            override suspend fun aiConsent(owner:String,decision:String?,previous:AIConsent?)=AIConsent("granted","openai-1",1,true)
            override suspend fun history(owner:String)=listOf(ChatMessage("historical","assistant","old",Instant.now().toString(),"completed"))
            override suspend fun send(owner:String,requestId:String,message:String):ChatReply {
                if(fail) throw ChatFailure.uncertain()
                return ChatReply(id,ChatMessage(id,"assistant","answer",Instant.now().toString(),"completed"))
            }
        }
        val vm=ChatViewModel(api,{"synthetic"},{id},testScope=this)
        vm.refreshConsent();yield()
        vm.adEvents=object:ChatAdEvents {
            override fun requestStarted(requestId:String) { calls+="started:$requestId" }
            override fun answerReady(requestId:String) { calls+="ready:$requestId" }
        }
        vm.loadHistory();yield();assertTrue(calls.isEmpty())
        assertTrue(vm.sendMessage("synthetic"));yield();assertEquals(listOf("started:$id"),calls)
        fail=false;assertTrue(vm.retryPendingRequest());yield();yield()
        assertEquals(listOf("started:$id","ready:$id"),calls)
        vm.loadHistory();yield();assertEquals(2,calls.size)
    }
    @Test fun approveAndCancelDoNotEmitAdvertisingEvents()=runBlocking {
        for(approve in listOf(true,false)) {
            val now=Instant.now().toString()
            val card=ChatProposal("123e4567-e89b-42d3-a456-426614174001",1,"pending","synthetic",listOf("synthetic"),id,Instant.now().plusSeconds(600).toString(),"done")
            val api=object:ChatGateway {
            override suspend fun aiConsent(owner:String,decision:String?,previous:AIConsent?)=AIConsent("granted","openai-1",1,true)
                override suspend fun agentEnabled(owner:String)=true
                override suspend fun proposals(owner:String)=listOf(card)
                override suspend fun history(owner:String)=listOf(ChatMessage(id,"assistant","synthetic",now,"completed"))
                override suspend fun send(owner:String,requestId:String,message:String):ChatReply=error("unexpected inference")
                override suspend fun submit(request:PendingChatRequest)=ChatReply(request.requestId,
                    ChatMessage(request.requestId,"assistant","done",now,"completed"),listOf(card.copy(state=if(approve) "completed" else "cancelled")))
            }
            var events=0
            val vm=ChatViewModel(api,{"synthetic"},testScope=this)
            vm.adEvents=object:ChatAdEvents {
                override fun requestStarted(requestId:String) {events++}
                override fun answerReady(requestId:String) {events++}
            }
            vm.enter();yield();assertTrue(vm.decide(card,approve));yield();yield()
            assertEquals(0,events);assertNull(vm.state.pendingRequest);vm.background()
        }
    }
    @Test fun brokenAdListenerCannotBreakSuccessfulChat()=runBlocking {
        val api=object:ChatGateway {
            override suspend fun aiConsent(owner:String,decision:String?,previous:AIConsent?)=AIConsent("granted","openai-1",1,true)
            override suspend fun history(owner:String)=emptyList<ChatMessage>()
            override suspend fun send(owner:String,requestId:String,message:String)=ChatReply(id,ChatMessage(id,"assistant","answer",Instant.now().toString(),"completed"))
        }
        val vm=ChatViewModel(api,{"synthetic"},{id},testScope=this)
        vm.refreshConsent();yield()
        vm.adEvents=object:ChatAdEvents {
            override fun requestStarted(requestId:String) { error("ad failed") }
            override fun answerReady(requestId:String) { error("ad failed") }
        }
        assertTrue(vm.sendMessage("synthetic"));yield();yield()
        assertNull(vm.state.pendingRequest);assertNull(vm.state.error);assertFalse(vm.state.sending)
        assertTrue(vm.state.messages.any {it.message.content=="answer"})
    }
}
