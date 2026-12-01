import Foundation
import PDFKit

let arguments = CommandLine.arguments.dropFirst()
if arguments.isEmpty {
    exit(2)
}

if arguments.first == "--batch" {
    let paths = Array(arguments.dropFirst())
    let texts = paths.map { path in
        PDFDocument(url: URL(fileURLWithPath: path))?.string
    }
    do {
        let encoded = try JSONEncoder().encode(texts)
        FileHandle.standardOutput.write(encoded)
    } catch {
        exit(3)
    }
} else {
    let url = URL(fileURLWithPath: arguments.first!)
    guard let document = PDFDocument(url: url) else {
        exit(3)
    }
    print(document.string ?? "")
}
