package il.fca.companion

import android.app.Application
import il.fca.companion.net.*
import il.fca.companion.ui.*
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.time.Instant
import java.util.UUID
import javax.crypto.KeyGenerator

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[36], application=Application::class)
class ChatRecoveryTest {
    private open class Gateway:ChatGateway {
        override suspend fun aiConsent(owner:String,decision:String?,previous:il.fca.companion.net.AIConsent?)=il.fca.companion.net.AIConsent("granted","openai-1",1,true)
        val calls=mutableListOf<PendingChatRequest>()
        var queries=0
        var offline=true
        val completed=mutableMapOf<String,ChatReply>()
        var pageCalls=0
        var rows=emptyList<ChatMessage>()
        override suspend fun history(owner:String)=rows
        override suspend fun page(owner:String,before:String?):ChatPage {
            pageCalls++;return ChatPage(rows,emptyList(),null,Instant.now().toString())
        }
        override suspend fun send(owner:String,requestId:String,message:String):ChatReply=error("unexpected legacy send")
        override suspend fun submit(request:PendingChatRequest):ChatReply {
            calls+=request
            if(offline) throw ChatFailure.uncertain()
            return completed.getOrPut(request.requestId) {
                ChatReply(request.requestId,ChatMessage(request.requestId,"assistant","תשובה",Instant.now().toString(),"completed"))
            }
        }
        override suspend fun resolve(request:PendingChatRequest):ChatReply {
            queries++
            // The real status endpoint closes an absent ID, even after exhausted retries.
            completed[request.requestId]?.let { return it }
            return ChatReply(request.requestId,ChatMessage(request.requestId,"assistant","",Instant.now().toString(),"completed"))
        }
    }
    private class Store(var value:PendingChatRequest?=null):ChatPendingStore {
        override fun read(owner:String,family:Long)=value
        override fun save(request:PendingChatRequest) { value=request }
        override fun complete(request:PendingChatRequest) { assertEquals(value,request);value=null }
    }
    @Test fun exactlyThreeAutomaticRetriesWithDurableStartAndNoBackgroundRetry()=runBlocking {
        val api=Gateway();val disk=Store()
        val model=ChatViewModel(api,{"synthetic"},testScope=this,timerScope=this,pendingStore=disk)
        model.enter();yield();assertTrue(model.sendMessage("בדיקה"));yield()
        delay(6800)
        assertEquals(4,api.calls.size)
        assertEquals(listOf(0,1,2,3),api.calls.map { it.automaticAttempts })
        assertEquals(1,api.calls.map { it.requestId }.distinct().size)
        assertEquals(1,api.calls.map { it.startedAt }.distinct().size)
        assertEquals(3,disk.value!!.automaticAttempts)
        model.background()
        val restarted=ChatViewModel(api,{"synthetic"},testScope=this,timerScope=this,pendingStore=disk)
        restarted.enter();yield();delay(2100);assertEquals(4,api.calls.size)
        assertTrue(restarted.state.historyLoaded);assertFalse(restarted.sendMessage("new"))
        assertEquals(0,api.queries)
        api.offline=false
        restarted.connected();delay(2100)
        assertEquals(4,api.calls.size);assertEquals(0,api.queries)
        assertNotNull(disk.value)
        val original=disk.value!!
        assertTrue(restarted.retryPendingRequest());yield();yield()
        assertEquals(original,api.calls.last())
        assertEquals(3,api.calls.last().automaticAttempts)
        assertNull(restarted.state.pendingRequest);assertNull(disk.value)
        assertEquals(1,restarted.state.messages.count { it.message.role=="user" })
        assertEquals(1,restarted.state.messages.count { it.message.role=="assistant" })
        assertEquals(1,api.completed.size)
        assertFalse(restarted.retryPendingRequest())
        restarted.background()
    }
    @Test fun knownOfflineBlocksNewMessagePreservesDraftButAllowsPendingRetry()=runBlocking {
        val api=Gateway();val disk=Store()
        val model=ChatViewModel(api,{"synthetic"},testScope=this,pendingStore=disk)
        model.enter();yield();model.networkChanged(false)
        val draft="טיוטה נשמרת"
        assertFalse(model.state.canSend(draft))
        assertEquals(draft,draftAfterChatSend(draft,model::sendMessage))
        assertTrue(api.calls.isEmpty());assertNull(disk.value)
        model.networkChanged(true);assertTrue(model.sendMessage(draft));yield()
        model.networkChanged(false)
        assertTrue(model.retryPendingRequest());yield()
        assertEquals(2,api.calls.size)
        assertEquals(1,api.calls.map { it.requestId }.distinct().size)
        model.background()
    }

    @Test fun lostReplyReplaysCompletedResultWithoutSecondLogicalExecution()=runBlocking {
        val api=Gateway();val disk=Store()
        val model=ChatViewModel(api,{"synthetic"},testScope=this,pendingStore=disk)
        model.enter();yield();assertTrue(model.sendMessage("בדיקה"));yield()
        val pending=disk.value!!
        // Server committed, but transport lost the reply.
        api.completed[pending.requestId]=ChatReply(pending.requestId,
            ChatMessage(pending.requestId,"assistant","תשובה",Instant.now().toString(),"completed"))
        api.offline=false
        assertTrue(model.retryPendingRequest());assertFalse(model.retryPendingRequest());yield();yield()
        assertEquals(1,api.completed.size);assertEquals(0,api.queries)
        assertEquals(1,model.state.messages.count { it.message.role=="assistant" })
        assertNull(disk.value);model.background()
    }

    @Test fun historicalMissingStartAndOldPendingOnlyResolveAndStillLoadHistory()=runBlocking {
        for(start in listOf(null,Instant.now().minusSeconds(3601).toString(),Instant.now().plusSeconds(3601).toString())) {
            val api=Gateway();val disk=Store(PendingChatRequest("synthetic",UUID.randomUUID().toString(),"synthetic",startedAt=start,automaticAttempts=3))
            val model=ChatViewModel(api,{"synthetic"},testScope=this,pendingStore=disk)
            model.enter();yield();assertTrue(model.state.historyLoaded)
            assertTrue(model.retryPendingRequest());yield();yield()
            assertEquals(1,api.queries);assertTrue(api.calls.isEmpty());assertNull(model.state.pendingRequest)
            assertTrue(model.state.messages.none { it.message.role=="assistant" })
            model.background()
        }
    }
    @Test fun pendingDiskRedactsThirtyDayContentWithoutChangingIdentityOrAttemptCount() {
        val app=RuntimeEnvironment.getApplication();app.deleteDatabase("agent_pending.db")
        val key=KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
        val original=PendingChatRequest("synthetic",UUID.randomUUID().toString(),"private synthetic",startedAt=Instant.now().minusSeconds(31*86400).toString(),automaticAttempts=2)
        ChatPendingDisk(app){key}.use { it.save(original) }
        ChatPendingDisk(app){key}.use {
            val loaded=it.read("synthetic",0)!!
            assertEquals(original.copy(message="",lookupOnly=true),loaded)
            assertThrows(IllegalStateException::class.java) { it.save(loaded.copy(startedAt=Instant.now().toString())) }
            assertThrows(IllegalStateException::class.java) { it.save(loaded.copy(automaticAttempts=0)) }
            it.complete(loaded);assertNull(it.read("synthetic",0))
        }
    }
    @Test fun weeklyWindowExpiresDuringSessionAndNoArtificialCards()=runBlocking {
        var clock=System.currentTimeMillis()
        val origin=UUID.randomUUID().toString()
        val api=object:Gateway() {
            override suspend fun page(owner:String,before:String?)=ChatPage(listOf(ChatMessage(origin,"assistant","שלום",Instant.ofEpochMilli(clock-168L*3600000+1000).toString(),"completed",1)),
                listOf(ChatProposal(UUID.randomUUID().toString(),1,"completed","פעולה",emptyList(),origin)),null,Instant.ofEpochMilli(clock).toString())
        }
        val model=ChatViewModel(api,{"synthetic"},now={clock},testScope=this)
        model.enter();yield();assertEquals(1,model.state.messages.size);assertEquals(1,model.state.proposals.size)
        clock+=1001;model.expireVisible();assertTrue(model.state.messages.isEmpty());assertTrue(model.state.proposals.isEmpty())
        model.background()
    }
}
