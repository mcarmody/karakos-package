import CoreGraphics
import CoreImage
import Foundation

enum QRCode {
    /// The modules of the code with error correction M, true for dark, the top
    /// row first, without a margin.
    static func modules(for text: String) -> [[Bool]]? {
        guard let filter = CIFilter(name: "CIQRCodeGenerator") else { return nil }
        filter.setValue(Data(text.utf8), forKey: "inputMessage")
        filter.setValue("M", forKey: "inputCorrectionLevel")
        guard let output = filter.outputImage else { return nil }
        let size = Int(output.extent.width)
        guard size > 0, let image = CIContext().createCGImage(output, from: output.extent) else { return nil }
        var pixels = [UInt8](repeating: 255, count: size * size)
        let drawn: Bool = pixels.withUnsafeMutableBytes { buffer in
            guard let context = CGContext(data: buffer.baseAddress, width: size, height: size, bitsPerComponent: 8,
                                          bytesPerRow: size, space: CGColorSpaceCreateDeviceGray(),
                                          bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return false }
            context.interpolationQuality = .none
            context.draw(image, in: CGRect(x: 0, y: 0, width: size, height: size))
            return true
        }
        guard drawn else { return nil }
        let dark = (0..<size).map { row in (0..<size).map { pixels[row * size + $0] < 128 } }
        // The generator adds a margin of its own; the view draws the one it needs.
        let rows = (0..<size).filter { dark[$0].contains(true) }
        let columns = (0..<size).filter { column in dark.contains { $0[column] } }
        guard let top = rows.first, let bottom = rows.last,
              let left = columns.first, let right = columns.last else { return nil }
        return dark[top...bottom].map { Array($0[left...right]) }
    }
}
