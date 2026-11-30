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
    private val app get() = RuntimeEnvironment.getApplication()
    private val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    private fun disk() = ChatPendingDisk(app) { key }
    private val pending = PendingChatRequest("synthetic-owner", "123e4567-e89b-42d3-a456-426614174000", "synthetic", 5, true,
        "{\"proposal_id\":\"123e4567-e89b-42d3-a456-426614174001\",\"revision\":2,\"decision\":\"approve\"}")
    @Test fun sqliteRestartPreservesExactPayloadAndIsolation() {
        app.deleteDatabase("agent_pending.db")
        disk().use { it.save(pending); it.save(pending); assertNull(it.read(pending.owner, 6)); assertNull(it.read("other", 5)) }
        disk().use { assertEquals(pending, it.read(pending.owner, 5)); it.complete(pending) }
        disk().use { assertNull(it.read(pending.owner, 5)) }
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
        assertEquals(pending,store.read(pending.owner,5))
        val restarted=ChatViewModel(gateway,{pending.owner},testScope=this,activeFamily={5L},pendingStore=store)
        restarted.enter();assertTrue(restarted.retryPendingRequest());yield()
        assertEquals(listOf(pending,pending),received);assertNull(store.read(pending.owner,5));assertNull(restarted.state.pendingRequest)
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
