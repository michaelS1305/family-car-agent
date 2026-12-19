package com.familycaragent.billingprobe

import java.util.UUID

internal val plans = listOf("plus_personal", "plus_family_s", "plus_family_m")
internal const val planId = "monthly"
internal fun sku(plan: String) = "fca_dev_$plan"
internal fun fullId(plan: String) = sku(plan) + ":" + planId

internal fun identity(run: String, account: String): String? {
    val uuid = runCatching { UUID.fromString(run) }.getOrNull() ?: return null
    if (!uuid.toString().equals(run, true) || account !in listOf("A", "B", "C")) return null
    return "probe-$uuid-$account"
}

internal data class Source(
    val store: String, val product: String, val base: String?, val sandbox: Boolean
) {
    val plan get() = plans.singleOrNull {
        when (store) {
            "PLAY_STORE" -> (product == sku(it) || product == fullId(it)) &&
                (base == planId || (base == null && product == fullId(it)))
            "APP_STORE" -> product == sku(it) + "_monthly"
            else -> false
        }
    }
}

internal enum class Mode { NEW, UPGRADE, DOWNGRADE, PARALLEL, BLOCK }

internal fun eligible(active: List<Source>, subscriptions: Int, entitlements: Set<String>,
                      matches: Boolean, pending: Boolean): Boolean =
    matches && !pending && subscriptions == active.size &&
        active.all { it.plan != null && it.sandbox } && entitlements == active.map { it.plan }.toSet()

internal fun decide(active: List<Source>, target: String, parallel: Boolean): Mode {
    if (target !in plans || active.size > 1) return Mode.BLOCK
    val old = active.singleOrNull() ?: return if (parallel) Mode.BLOCK else Mode.NEW
    val current = old.plan ?: return Mode.BLOCK
    if (!old.sandbox) return Mode.BLOCK
    if (parallel) return if (old.store == "APP_STORE" && current == target) Mode.PARALLEL else Mode.BLOCK
    if (old.store != "PLAY_STORE" || current == target) return Mode.BLOCK
    return if (plans.indexOf(target) > plans.indexOf(current)) Mode.UPGRADE else Mode.DOWNGRADE
}

internal fun <T> monthly(items: List<T>, id: (T) -> String, base: (T) -> Boolean) =
    items.singleOrNull { id(it) == planId && base(it) }

internal fun diagnostic(stage: String, code: Int, name: String) =
    "$stage • SDK $code " + (name.takeIf { it.matches(Regex("[A-Za-z]{1,64}")) } ?: "Unknown") +
        " • Refresh before retry"
