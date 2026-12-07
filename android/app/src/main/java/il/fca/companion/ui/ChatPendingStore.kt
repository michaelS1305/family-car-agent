package il.fca.companion.ui

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONObject

interface ChatPendingStore {
    fun read(owner: String, family: Long): PendingChatRequest?
    fun save(request: PendingChatRequest)
    fun complete(request: PendingChatRequest)
}

/** Private app database (backup disabled by manifest), encrypted message payloads.
 * SQLite serializes writers and account tombstones across process restarts.
 * Environment isolation is the application sandbox/package plus authenticated AAD.
 */
class ChatPendingDisk(context: Context, private val testEncryptionKey: (() -> SecretKey)? = null) : SQLiteOpenHelper(context.applicationContext, "agent_pending.db", null, 1), ChatPendingStore {
    private val application = context.packageName
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE pending(owner TEXT NOT NULL,family INTEGER NOT NULL,id TEXT NOT NULL,payload BLOB NOT NULL,PRIMARY KEY(owner,family))")
        db.execSQL("CREATE TABLE deleted(owner TEXT PRIMARY KEY NOT NULL)")
    }
    override fun onUpgrade(db: SQLiteDatabase, old: Int, new: Int) { error("Unsupported schema") }
    override fun onConfigure(db: SQLiteDatabase) {
        db.rawQuery("PRAGMA secure_delete=ON", null).use { check(it.moveToFirst() && it.getInt(0) == 1) }
        db.execSQL("PRAGMA synchronous=FULL")
    }
    private fun <T> transaction(block: (SQLiteDatabase) -> T): T {
        val db = writableDatabase
        db.beginTransaction()
        try { val result = block(db); db.setTransactionSuccessful(); return result }
        finally { db.endTransaction() }
    }
    private fun live(db: SQLiteDatabase, owner: String) {
        db.rawQuery("SELECT 1 FROM deleted WHERE owner=?", arrayOf(owner)).use { check(!it.moveToFirst()) }
    }
    private fun key(): SecretKey = testEncryptionKey?.invoke() ?: synchronized(keyLock) {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val alias = application + ".agent-pending.v1"
        (store.getKey(alias, null) as? SecretKey) ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
            generateKey()
        }
    }
    private fun aad(owner: String, family: Long) = "$application|$owner|$family".toByteArray(Charsets.UTF_8)
    private fun read(db: SQLiteDatabase, owner: String, family: Long): PendingChatRequest? {
        live(db, owner)
        return db.rawQuery("SELECT id,payload FROM pending WHERE owner=? AND family=?", arrayOf(owner, family.toString())).use {
            if (!it.moveToFirst()) null else {
                val bytes = it.getBlob(1); check(bytes.size in 29..65536)
                val cipher = Cipher.getInstance("AES/GCM/NoPadding")
                cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
                cipher.updateAAD(aad(owner, family))
                val body = JSONObject(String(cipher.doFinal(bytes.copyOfRange(12, bytes.size)), Charsets.UTF_8))
                PendingChatRequest(owner, it.getString(0), body.getString("message"), family,
                    body.getBoolean("upgraded"), if (body.isNull("decision")) null else body.getString("decision"),
                    body.optString("startedAt").takeIf { value -> value.isNotEmpty() },body.optInt("automaticAttempts"),body.optLong("retryAt"),body.optBoolean("lookupOnly"),if(body.has("retryFailedAttempt")) body.getInt("retryFailedAttempt") else null)
            }
        }
    }
    override fun read(owner: String, family: Long) = transaction { db ->
        read(db,owner,family)?.let { record ->
            val expired=record.startedAt?.let { java.time.Instant.parse(it).toEpochMilli()<System.currentTimeMillis()-30L*86400000 } ?: true
            if(expired && record.message.isNotEmpty()) record.copy(message="",lookupOnly=true).also { writePayload(db,it) } else record
        }
    }
    override fun save(request: PendingChatRequest) = transaction { db ->
        val old = read(db, request.owner, request.family)
        if (old != null) {
            check(old.copy(automaticAttempts=request.automaticAttempts,retryAt=request.retryAt)==request)
            check(request.automaticAttempts in old.automaticAttempts..3)
        }
        writePayload(db,request)
    }
    private fun writePayload(db:SQLiteDatabase,request:PendingChatRequest) {
        val body = JSONObject().put("message", request.message).put("upgraded", request.upgraded)
        request.decision?.let { body.put("decision", it) }
        request.retryFailedAttempt?.let { body.put("retryFailedAttempt",it) }
        request.startedAt?.let { body.put("startedAt",it) }
        body.put("automaticAttempts",request.automaticAttempts).put("retryAt",request.retryAt).put("lookupOnly",request.lookupOnly)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key()); cipher.updateAAD(aad(request.owner, request.family))
        val payload = cipher.iv + cipher.doFinal(body.toString().toByteArray(Charsets.UTF_8))
        db.execSQL("INSERT INTO pending(owner,family,id,payload) VALUES(?,?,?,?) ON CONFLICT(owner,family) DO UPDATE SET payload=excluded.payload", arrayOf(request.owner, request.family, request.requestId, payload))
    }
    override fun complete(request: PendingChatRequest) = transaction { db ->
        val old = read(db, request.owner, request.family)
        check(old == null || old == request)
        db.delete("pending", "owner=? AND family=? AND id=?", arrayOf(request.owner, request.family.toString(), request.requestId))
        Unit
    }
    /** Only a validated completed deletion response authorizes this call. */
    fun eraseConfirmed(owner: String) = transaction { db ->
        db.execSQL("INSERT OR IGNORE INTO deleted(owner) VALUES(?)", arrayOf(owner))
        db.delete("pending", "owner=?", arrayOf(owner)); Unit
    }
    companion object { private val keyLock = Any() }
}
