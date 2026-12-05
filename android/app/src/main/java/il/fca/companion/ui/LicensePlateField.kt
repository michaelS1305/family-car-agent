package il.fca.companion.ui

import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.SideEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.OffsetMapping
import androidx.compose.ui.text.input.TransformedText
import androidx.compose.ui.text.input.VisualTransformation
import il.fca.companion.net.LicensePlate

internal object PlateTransformation : VisualTransformation {
    override fun filter(text: AnnotatedString): TransformedText {
        val raw = text.text
        if (raw.any { it !in '0'..'9' } || raw.length > 8)
            return TransformedText(text, OffsetMapping.Identity)
        val formatted = LicensePlate.display(raw)!!
        return TransformedText(AnnotatedString(formatted), object : OffsetMapping {
            override fun originalToTransformed(offset: Int): Int {
                if (offset == 0) return 0
                var digits = 0
                return formatted.indexOfFirst { it != '-' && ++digits == offset } + 1
            }
            override fun transformedToOriginal(offset: Int) = formatted.take(offset).count { it != '-' }
        })
    }
}

@Composable
internal fun LicensePlateField(value: String, enabled: Boolean, change: (String) -> Unit) {
    var editing by remember { mutableStateOf(TextFieldValue(value)) }
    SideEffect {
        if (editing.text != value) editing = TextFieldValue(value,
            TextRange(editing.selection.start.coerceAtMost(value.length), editing.selection.end.coerceAtMost(value.length)))
    }
    OutlinedTextField(editing, { proposed ->
        val raw = LicensePlate.input(proposed.text)
        editing = if (raw == proposed.text) proposed else TextFieldValue(raw,
            TextRange(LicensePlate.input(proposed.text.take(proposed.selection.start)).length,
                LicensePlate.input(proposed.text.take(proposed.selection.end)).length))
        change(raw)
    },
        label = { Text("מספר רכב") }, placeholder = { Text("123-45-678") },
        enabled = enabled, singleLine = true, modifier = Modifier.fillMaxWidth(),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
        visualTransformation = PlateTransformation,
        isError = value.isNotEmpty() && !LicensePlate.valid(value),
        supportingText = { if (value.isNotEmpty() && !LicensePlate.valid(value)) Text(LicensePlate.invalidMessage) })
}

@Composable
internal fun PlateSupportLink(message: String?) {
    if (message == LicensePlate.takenMessage) {
        val uri = LocalUriHandler.current
        TextButton(onClick = { uri.openUri("https://familycaragent.com/contact") }) { Text("פנייה לתמיכה") }
    }
}
