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
import java.time.Instant

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[36],application=Application::class)
class AIConsentTest {
    private class Gateway:ChatGateway {
        var value=AIConsent("undecided","openai-1",0,false)
        var consentFailure=false
        var blockSubmit=false
        val calls=mutableListOf<PendingChatRequest>()
        override suspend fun aiConsent(owner:String,decision:String?,previous:AIConsent?):AIConsent {
            if(consentFailure) throw ChatFailure.uncertain()
            if(decision!=null) value=AIConsent(decision,"openai-1",value.revision+1,decision=="granted")
            return value
        }
        override suspend fun history(owner:String)=emptyList<ChatMessage>()
        override suspend fun page(owner:String,before:String?)=ChatPage(emptyList(),emptyList(),null,Instant.now().toString())
        override suspend fun send(owner:String,requestId:String,message:String):ChatReply=error("legacy unused")
        override suspend fun submit(request:PendingChatRequest):ChatReply {
            calls+=request
            if(blockSubmit) throw ChatFailure.parse(409,"""{"detail":{"code":"AI_CONSENT_REQUIRED"}}""",null)
            return ChatReply(request.requestId,ChatMessage(request.requestId,"assistant","תשובה",Instant.now().toString(),"completed"))
        }
    }
    @Test fun accountConsentDefaultsDeniedAndFailedWriteNeverLooksSuccessful()=runBlocking {
        val api=Gateway();val vm=ChatViewModel(api,{"account"},testScope=this,timerScope=this)
        vm.enter();yield()
        assertTrue(vm.state.historyLoaded);assertFalse(vm.sendMessage("בדיקה"));assertNull(vm.state.pendingRequest);assertTrue(api.calls.isEmpty())
        vm.refreshConsent("declined");yield();assertEquals("declined",vm.state.aiConsent?.state)
        val other=ChatViewModel(api,{"account"},testScope=this,timerScope=this)
        other.enter();yield();assertEquals("declined",other.state.aiConsent?.state)
        vm.refreshConsent("granted");yield();assertTrue(vm.state.aiConsent!!.allowed)
        api.consentFailure=true;vm.refreshConsent("revoked");yield()
        assertTrue(vm.state.consentError);assertNull(vm.state.aiConsent);assertFalse(vm.sendMessage("בדיקה"))
        api.consentFailure=false;vm.refreshConsent();yield();vm.refreshConsent("revoked");yield()
        other.refreshConsent();yield();assertEquals("revoked",other.state.aiConsent?.state)
        vm.background();other.background()
    }
    @Test fun revokedOnOtherDevicePausesSameRequestAndDoesNotResetAttempts()=runBlocking {
        val api=Gateway();api.value=AIConsent("granted","openai-1",1,true)
        val vm=ChatViewModel(api,{"account"},testScope=this,timerScope=this)
        vm.enter();yield();api.blockSubmit=true;api.value=AIConsent("revoked","openai-1",2,false)
        assertTrue(vm.sendMessage("בדיקה"));yield();yield()
        val pending=vm.state.pendingRequest!!
        assertTrue(vm.state.error!!.retryable);assertEquals("AI_CONSENT_REQUIRED",vm.state.error!!.code)
        delay(2100);assertEquals(1,api.calls.size)
        api.blockSubmit=false // Completed result may be replayed without consent.
        assertTrue(vm.retryPendingRequest());yield()
        assertEquals(pending.requestId,api.calls.last().requestId)
        assertEquals(pending.startedAt,api.calls.last().startedAt)
        assertEquals(pending.automaticAttempts,api.calls.last().automaticAttempts)
        assertNull(vm.state.pendingRequest)
        assertEquals(1,vm.state.messages.count { it.message.role=="user" })
        vm.background()
    }
}
