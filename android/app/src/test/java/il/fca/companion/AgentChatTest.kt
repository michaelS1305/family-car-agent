package il.fca.companion

import android.app.Application
import org.robolectric.RuntimeEnvironment
import il.fca.companion.net.*
import il.fca.companion.ui.*
import javax.crypto.KeyGenerator
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], application = Application::class)
class AgentChatTest {
    @Test fun inlineDecisionUpdatesCardWithoutSyntheticMessagesOrExtraFetch() = runBlocking {
        val origin="123e4567-e89b-42d3-a456-426614174010"
        val card=ChatProposal("123e4567-e89b-42d3-a456-426614174011",1,"pending","ביטול הזמנה",listOf("17:00–19:00"),origin,"2031-01-01T10:00:00Z","ההזמנה בוטלה בהצלחה")
        var reads=0
        val rows=listOf(ChatMessage(origin,"assistant","בדקו את הכרטיס","2031-01-01T10:00:00Z","completed"),
            ChatMessage("123e4567-e89b-42d3-a456-426614174012","user","שאלה חדשה","2031-01-01T10:01:00Z","completed"))
        val gateway=object:ChatGateway {
        override suspend fun aiConsent(owner:String,decision:String?,previous:il.fca.companion.net.AIConsent?)=il.fca.companion.net.AIConsent("granted","openai-1",1,true)
            override suspend fun agentEnabled(owner:String)=true
            override suspend fun proposals(owner:String):List<ChatProposal> { reads++;return listOf(card) }
            override suspend fun history(owner:String)=rows
            override suspend fun send(owner:String,requestId:String,message:String):ChatReply=error("no legacy path")
            override suspend fun submit(request:PendingChatRequest)=ChatReply(request.requestId,
                ChatMessage(request.requestId,"assistant","completed","2031-01-01T10:02:00Z","completed"),listOf(card.copy(state="completed")))
        }
        val model=ChatViewModel(gateway,{"synthetic"},testScope=this,activeFamily={5L})
        model.enter();yield()
        val before=model.state.messages;val beforeReads=reads
        assertTrue(model.decide(card,true));yield();yield()
        assertEquals(before,model.state.messages)
        assertEquals(beforeReads+1,reads)
        assertEquals("completed",model.state.proposals.single().state)
        assertEquals(before,chatTimeline(before,model.state.proposals))
        val restored=chatTimeline(before.takeLast(1),model.state.proposals)
        assertEquals(before.takeLast(1),restored)
        assertEquals(restored,chatTimeline(restored,model.state.proposals))
    }
    @Test fun supportLinksAreReadableAndRestricted() {
        val approved=safeChatAnswer("**מרכז התמיכה** [מדריך](https://familycaragent.com/support)")
        assertEquals("מרכז התמיכה מדריך",approved.text)
        assertEquals(1,approved.getLinkAnnotations(0,approved.length).size)
        for(url in listOf("https://evil.example/support","https://familycaragent.com@evil.example/support")) {
            val denied=safeChatAnswer("[מדריך]($url)")
            assertEquals("מדריך",denied.text)
            assertTrue(denied.getLinkAnnotations(0,denied.length).isEmpty())
        }
    }
    private val app get() = RuntimeEnvironment.getApplication()
    private val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    private fun disk() = ChatPendingDisk(app) { key }
    private val pending = PendingChatRequest("synthetic-owner", "123e4567-e89b-42d3-a456-426614174000", "synthetic", 5, true,
        "{\"proposal_id\":\"123e4567-e89b-42d3-a456-426614174001\",\"revision\":2,\"decision\":\"approve\"}", startedAt=java.time.Instant.now().toString())
    @Test fun sqliteRestartPreservesExactPayloadAndIsolation() {
        app.deleteDatabase("agent_pending.db")
        disk().use { it.save(pending); it.save(pending); assertNull(it.read(pending.owner, 6)); assertNull(it.read("other", 5)) }
        disk().use { assertEquals(pending, it.read(pending.owner, 5)); it.complete(pending) }
        disk().use { assertNull(it.read(pending.owner, 5)) }
    }
    @Test fun explicitRetryCommandSurvivesEncryptedStoreRestart() {
        app.deleteDatabase("agent_pending.db")
        val request=pending.copy(decision=null,retryFailedAttempt=1)
        disk().use { it.save(request) }
        disk().use {
            assertEquals(request,it.read(request.owner,request.family))
            assertThrows(IllegalStateException::class.java) { it.save(request.copy(retryFailedAttempt=2)) }
            it.complete(request)
        }
        disk().use { assertNull(it.read(request.owner,request.family)) }
    }
    @Test fun deletionFenceBlocksLateWritersAndPreservesOtherOwner() {
        app.deleteDatabase("agent_pending.db")
        val other = pending.copy(owner = "other")
        disk().use { it.save(pending); it.save(other); it.eraseConfirmed(pending.owner) }
        disk().use {
            assertEquals(other, it.read("other", 5))
            assertThrows(IllegalStateException::class.java) { it.save(pending) }
            assertThrows(IllegalStateException::class.java) { it.read(pending.owner, 5) }
        }
    }
    @Test fun differentPendingCannotOverwriteOrAcknowledge() {
        app.deleteDatabase("agent_pending.db")
        disk().use {
            it.save(pending)
            assertThrows(IllegalStateException::class.java) { it.save(pending.copy(message="changed")) }
            assertThrows(IllegalStateException::class.java) { it.complete(pending.copy(message="changed")) }
            assertEquals(pending, it.read(pending.owner, 5))
        }
    }
    @Test fun actualViewModelRecoversLostDecisionAfterRestart() = runBlocking {
        app.deleteDatabase("agent_pending.db")
        val store=disk();store.save(pending)
        val received=mutableListOf<PendingChatRequest>()
        val gateway=object: ChatGateway {
        override suspend fun aiConsent(owner:String,decision:String?,previous:il.fca.companion.net.AIConsent?)=il.fca.companion.net.AIConsent("granted","openai-1",1,true)
            override suspend fun history(owner:String)=emptyList<ChatMessage>()
            override suspend fun send(owner:String,requestId:String,message:String):ChatReply=error("Legacy path forbidden")
            override suspend fun submit(request:PendingChatRequest):ChatReply {
                received+=request
                if(received.size==1) throw ChatFailure.uncertain()
                return ChatReply(request.requestId,ChatMessage(request.requestId,"assistant","completed","2026-11-29T10:00:00Z","completed"))
            }
        }
        val first=ChatViewModel(gateway,{pending.owner},testScope=this,activeFamily={5L},pendingStore=store)
        first.enter();assertTrue(first.retryPendingRequest());yield()
        assertEquals(pending.copy(retryAt=store.read(pending.owner,5)!!.retryAt),store.read(pending.owner,5))
        val restarted=ChatViewModel(gateway,{pending.owner},testScope=this,activeFamily={5L},pendingStore=store)
        restarted.enter();assertTrue(restarted.retryPendingRequest());yield()
        assertTrue(received.size==2 && received.all { it.copy(retryAt=0)==pending });assertNull(store.read(pending.owner,5));assertNull(restarted.state.pendingRequest)
        store.close()
    }
    @Test fun corruptedCiphertextIsNotAnEmptyStore() {
        app.deleteDatabase("agent_pending.db")
        disk().use {
            it.save(pending)
            it.writableDatabase.execSQL("UPDATE pending SET payload=randomblob(32)")
            assertThrows(Exception::class.java) { it.read(pending.owner,5) }
            it.readableDatabase.rawQuery("SELECT count(*) FROM pending",null).use { rows ->
                assertTrue(rows.moveToFirst());assertEquals(1,rows.getInt(0))
            }
        }
    }
    @Test fun concurrentWritersCannotReplaceAnUnresolvedRequest() {
        app.deleteDatabase("agent_pending.db")
        disk().use { it.read(pending.owner,5) }
        val pool=java.util.concurrent.Executors.newFixedThreadPool(2)
        try {
            val results=listOf(pending,pending.copy(message="different")).map { request ->
                pool.submit<Boolean> { disk().use { store -> runCatching { store.save(request) }.isSuccess } }
            }.map { it.get(10,java.util.concurrent.TimeUnit.SECONDS) }
            assertEquals(1,results.count { it })
            disk().use { assertNotNull(it.read(pending.owner,5)) }
        } finally { pool.shutdownNow() }
    }
    @Test fun unreadablePendingStorePreventsNewSubmission() = runBlocking {
        var calls=0
        val gateway=object:ChatGateway {
        override suspend fun aiConsent(owner:String,decision:String?,previous:il.fca.companion.net.AIConsent?)=il.fca.companion.net.AIConsent("granted","openai-1",1,true)
            override suspend fun history(owner:String)=emptyList<ChatMessage>()
            override suspend fun send(owner:String,requestId:String,message:String):ChatReply { calls++;error("must not send") }
        }
        val failed=object:ChatPendingStore {
            override fun read(owner:String,family:Long):PendingChatRequest?=throw java.io.IOException("synthetic")
            override fun save(request:PendingChatRequest)=error("must not overwrite")
            override fun complete(request:PendingChatRequest)=error("must not clear")
        }
        val model=ChatViewModel(gateway,{pending.owner},testScope=this,activeFamily={5L},pendingStore=failed)
        model.enter();assertFalse(model.sendMessage("new request"));yield();assertEquals(0,calls)
    }

}
