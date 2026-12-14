import Foundation

private let jpegOne = Data([0xFF, 0xD8, 0x01, 0x2D, 0x2D, 0x66, 0x72, 0x61, 0x6D, 0x65, 0x02, 0xFF, 0xD9])
private let jpegTwo = Data([0xFF, 0xD8, 0x03, 0x04, 0x05, 0xFF, 0xD9])

private func packet(_ jpeg: Data, sourceUS: Int) -> Data {
    var data = Data("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: \(jpeg.count)\r\nX-Frame-Source-Us: \(sourceUS)\r\n\r\n".utf8)
    data.append(jpeg)
    data.append(Data("\r\n".utf8))
    return data
}

private func require(_ condition: @autoclosure () -> Bool, _ message: String) {
    guard condition() else {
        FileHandle.standardError.write(Data("FAIL: \(message)\n".utf8))
        exit(1)
    }
}

@main
struct MultipartDecoderChecks {
    static func main() {
        let first = packet(jpegOne, sourceUS: 1000)
let second = packet(jpegTwo, sourceUS: 2000)
let stream = first + second

for split in 0...stream.count {
    var decoder = MultipartJPEGDecoder()
    let output = decoder.append(stream.prefix(split)) + decoder.append(stream.suffix(stream.count - split))
    require(output == [jpegOne, jpegTwo], "two frames must survive split at byte \(split)")
}

var byteDecoder = MultipartJPEGDecoder()
var byteOutput: [Data] = []
for byte in stream {
    byteOutput.append(contentsOf: byteDecoder.append(Data([byte])))
}
require(byteOutput == [jpegOne, jpegTwo], "one-byte chunks must not lose frame bytes")

var interrupted = MultipartJPEGDecoder()
require(interrupted.append(stream.prefix(first.count + 3)) == [jpegOne], "a truncated second frame must not delay the complete first frame")
require(interrupted.append(stream.suffix(stream.count - first.count - 3)) == [jpegTwo], "completion after a truncated packet must return the remaining intact frame")

var noisy = MultipartJPEGDecoder()
let noise = Data("unrelated data\r\n".utf8)
require(noisy.append(noise + stream) == [jpegOne, jpegTwo], "a preamble must not shift the multipart boundary")
        print("Multipart decoder: all checks passed")
    }
}
