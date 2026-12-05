package il.fca.companion

import il.fca.companion.net.LicensePlate
import il.fca.companion.ui.PlateTransformation
import androidx.compose.ui.text.AnnotatedString
import org.junit.Assert.*
import org.junit.Test

class LicensePlateTest {
    @Test fun syntaxAndNoSilentRepair() {
        assertEquals("0012345", LicensePlate.input(" 00-123-45 "))
        assertEquals("00-123-45", LicensePlate.display("0012345"))
        assertEquals("001-23-456", LicensePlate.display("00123456"))
        for (bad in listOf("", "123456", "123456789", "１２３４５６７", "١٢٣٤٥٦٧", "123\t4567", "a1234567", "12–34567")) {
            assertFalse(bad, LicensePlate.valid(bad))
            assertEquals(bad, LicensePlate.input(bad))
        }
    }
    @Test fun everyCursorBoundaryRoundTripsAndPartialInputIsEditable() {
        for (length in 0..8) {
            val raw = "00123456".take(length)
            val transformed = PlateTransformation.filter(AnnotatedString(raw))
            for (i in 0..length) {
                val shown = transformed.offsetMapping.originalToTransformed(i)
                assertTrue(shown in 0..transformed.text.length)
                assertEquals(i, transformed.offsetMapping.transformedToOriginal(shown))
            }
            for (i in 0..transformed.text.length)
                assertTrue(transformed.offsetMapping.transformedToOriginal(i) in 0..length)
        }
    }
}
