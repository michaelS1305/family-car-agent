package il.fca.companion.net

object LicensePlate {
    const val invalidMessage = "יש להזין מספר רישוי ישראלי בן 7 או 8 ספרות"
    const val takenMessage = "מספר הרישוי כבר משויך לרכב פעיל. בדקו את המספר או פנו לתמיכה במרכז התמיכה."
    // Invalid input remains visible and blocks submission; never silently truncate/repair it.
    fun input(value: String): String = if (value.all { it in '0'..'9' || it == ' ' || it == '-' })
        value.replace(" ", "").replace("-", "") else value
    fun valid(value: String) = input(value).matches(Regex("[0-9]{7,8}"))
    fun display(value: String?): String? {
        if (value == null) return null
        val raw = input(value)
        if (raw.any { it !in '0'..'9' } || raw.length > 8) return value
        val cuts = if (raw.length == 8) setOf(3, 5) else setOf(2, 5)
        return buildString { raw.forEachIndexed { i, c -> if (i in cuts) append('-'); append(c) } }
    }
    fun error(status: Int, code: String?): String? = when {
        status == 409 && code == "VEHICLE_LICENSE_PLATE_IN_USE" -> takenMessage
        status == 422 && code == "INVALID_VEHICLE_LICENSE_PLATE" -> invalidMessage
        else -> null
    }
}
