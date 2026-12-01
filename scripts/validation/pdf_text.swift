import Foundation
import PDFKit

let arguments = CommandLine.arguments
if arguments.count < 2 {
    exit(2)
}
let url = URL(fileURLWithPath: arguments[1])
guard let document = PDFDocument(url: url) else {
    exit(3)
}
print(document.string ?? "")
