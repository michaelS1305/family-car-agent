package com.familycaragent.billingprobe

import org.junit.Assert.*
import org.junit.Test

class CatalogTest {
    private val uuid = "12345678-ABCD-4321-BEEF-0123456789AB"
    private val personal = plans.first()
    private val apple = Source("APP_STORE", "fca_dev_plus_personal_monthly", null, true)
    private val play = Source("PLAY_STORE", "fca_dev_plus_personal", "monthly", true)

    @Test fun swiftIdentity() {
        for (account in listOf("A", "B", "C")) {
            assertEquals("probe-12345678-abcd-4321-beef-0123456789ab-$account",identity(uuid,account))
        }
    }
    @Test fun rejectMalformed() {
        for (bad in listOf("", "1-1-1-1-1", uuid+"x", " "+uuid)) assertNull(identity(bad,"B"))
        for (bad in listOf("", "a", "D", "A-B")) assertNull(identity(uuid,bad))
    }
    @Test fun isolateRuns() {
        assertNotEquals(identity(uuid,"A"),identity(uuid.replace("ABCD","FFFF"),"A"))
    }
    @Test fun productNames() {
        assertEquals(listOf("fca_dev_plus_personal:monthly","fca_dev_plus_family_s:monthly",
            "fca_dev_plus_family_m:monthly"), plans.map(::fullId))
        for (p in plans) {
            assertEquals(p,play.copy(product=fullId(p),base=null).plan)
            assertEquals(p,play.copy(product=sku(p)).plan)
            assertEquals(p,apple.copy(product=sku(p)+"_monthly").plan)
        }
    }
    @Test fun neverDefaultToOffer() {
        fun pick(vararg items: String) = monthly(items.toList(), { it }, { true })
        assertNull(pick("annual","monthly:offer"))
        assertEquals("monthly",pick("annual","monthly"))
        assertNull(pick("monthly","monthly"))
        assertNull(monthly(listOf("monthly"), { it }, { false }))
    }
    @Test fun rejectUnmapped() {
        for (s in listOf(play.copy(base=null),play.copy(base="annual"),
            play.copy(product=apple.product),apple.copy(store="OTHER"))) {
            assertNull(s.plan)
            assertEquals(Mode.BLOCK,decide(listOf(s),personal,true))
        }
    }
    @Test fun firstPurchase() {
        assertEquals(Mode.NEW,decide(emptyList(),personal,false))
        assertEquals(Mode.BLOCK,decide(emptyList(),personal,true))
        assertEquals(Mode.BLOCK,decide(emptyList(),"unknown",false))
    }
    @Test fun preventDuplicate() {
        for (p in listOf(true,false)) {
            assertEquals(Mode.BLOCK,decide(listOf(play),personal,p))
            assertEquals(Mode.BLOCK,decide(listOf(play,apple),personal,p))
        }
    }
    @Test fun requireExplicitParallel() {
        assertEquals(Mode.BLOCK,decide(listOf(apple),personal,false))
        assertEquals(Mode.PARALLEL,decide(listOf(apple),personal,true))
        assertEquals(Mode.BLOCK,decide(listOf(apple),plans.last(),true))
    }
    @Test fun refuseProduction() {
        assertEquals(Mode.BLOCK,decide(listOf(apple.copy(sandbox=false)),personal,true))
        assertEquals(Mode.BLOCK,decide(listOf(play.copy(sandbox=false)),plans.last(),false))
    }
    @Test fun changePlan() {
        assertEquals(Mode.UPGRADE,decide(listOf(play),plans.last(),false))
        assertEquals(Mode.DOWNGRADE,decide(listOf(play.copy(product=sku(plans.last()))),personal,false))
    }
    @Test fun filteredDiagnostic() {
        assertFalse(diagnostic("Purchase",7,"bad @ data").contains("bad"))
        assertTrue(diagnostic("Refresh",7,"ReceiptAlreadyInUseError").contains("SDK 7"))
    }
    @Test fun requireCurrentIdentity() {
        assertFalse(eligible(emptyList(),0,emptySet(),false,false))
        assertTrue(eligible(emptyList(),0,emptySet(),true,false))
    }
    @Test fun pendingBlocksCheckout() {
        assertFalse(eligible(emptyList(),0,emptySet(),true,true))
    }
    @Test fun missingSourceBlocksCheckout() {
        assertFalse(eligible(emptyList(),1,setOf(personal),true,false))
        assertFalse(eligible(listOf(play),1,emptySet(),true,false))
        assertFalse(eligible(listOf(play),1,setOf(plans.last()),true,false))
        assertTrue(eligible(listOf(apple),1,setOf(personal),true,false))
    }
}
