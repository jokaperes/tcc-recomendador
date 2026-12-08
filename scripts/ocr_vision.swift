// OCR local com o Vision do macOS: imprime o texto da imagem, linha por linha, de cima para baixo.

import AppKit
import Foundation
import Vision

guard CommandLine.arguments.count > 1 else { exit(1) }
guard let image = NSImage(contentsOfFile: CommandLine.arguments[1]) else { exit(2) }
var rect = NSRect(origin: .zero, size: image.size)
guard let cgImage = image.cgImage(forProposedRect: &rect, context: nil, hints: nil) else { exit(3) }
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = true
do {
    try VNImageRequestHandler(cgImage: cgImage).perform([request])
} catch {
    exit(4)
}
let observations = (request.results ?? []).sorted {
    if abs($0.boundingBox.midY - $1.boundingBox.midY) > 0.01 {
        return $0.boundingBox.midY > $1.boundingBox.midY
    }
    return $0.boundingBox.minX < $1.boundingBox.minX
}
for observation in observations {
    if let candidate = observation.topCandidates(1).first {
        print(candidate.string)
    }
}
