import SwiftUI
import UIKit

struct LicensePlateField: View {
    @Binding var value: String
    var focus: Binding<Bool>? = nil
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("מספר רכב")
            PlateInput(value: $value, focus: focus).frame(minHeight: 56).padding(.horizontal, 12)
                .overlay(RoundedRectangle(cornerRadius: 20).stroke(ChatStyle.border))
            if !value.isEmpty && !LicensePlate.valid(value) {
                Text(LicensePlate.invalidMessage).font(.footnote).foregroundStyle(FCAColors.color(.error))
            }
        }
    }
}

private struct PlateInput: UIViewRepresentable {
    @Binding var value: String
    var focus: Binding<Bool>?
    @Environment(\.isEnabled) private var enabled
    func makeCoordinator() -> Coordinator { Coordinator(self) }
    func makeUIView(context: Context) -> UITextField {
        let field = UITextField()
        field.keyboardType = .numberPad
        field.textAlignment = .left
        field.semanticContentAttribute = .forceLeftToRight
        field.autocorrectionType = .no
        field.placeholder = "123-45-678"
        field.accessibilityLabel = "מספר רכב"
        field.font = .preferredFont(forTextStyle: .body)
        field.adjustsFontForContentSizeCategory = true
        field.delegate = context.coordinator
        return field
    }
    func updateUIView(_ field: UITextField, context: Context) {
        context.coordinator.parent = self
        field.isEnabled = enabled
        let text = LicensePlate.display(value)!
        if field.text != text { field.text = text }
        if let focus {
            if focus.wrappedValue && !field.isFirstResponder { field.becomeFirstResponder() }
            if !focus.wrappedValue && field.isFirstResponder { field.resignFirstResponder() }
        }
    }
    final class Coordinator: NSObject, UITextFieldDelegate {
        var parent: PlateInput
        init(_ parent: PlateInput) { self.parent = parent }
        func textFieldDidBeginEditing(_ textField: UITextField) { parent.focus?.wrappedValue = true }
        func textFieldDidEndEditing(_ textField: UITextField) { parent.focus?.wrappedValue = false }
        func textField(_ field: UITextField, shouldChangeCharactersIn range: NSRange, replacementString string: String) -> Bool {
            let result = LicensePlate.edit(displayed: field.text ?? "", range: range, replacement: string)
            parent.value = result.raw
            field.text = LicensePlate.display(result.raw)
            if let position = field.position(from: field.beginningOfDocument, offset: result.cursor) {
                field.selectedTextRange = field.textRange(from: position, to: position)
            }
            return false
        }
    }
}

struct PlateSupportLink: View {
    let message: String?
    var body: some View {
        if message == LicensePlate.takenMessage {
            Link("פנייה לתמיכה", destination: URL(string: "https://familycaragent.com/contact")!)
        }
    }
}
