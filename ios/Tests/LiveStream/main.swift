import Foundation

private func require(_ condition: @autoclosure () -> Bool, _ message: String) {
    guard condition() else {
        FileHandle.standardError.write(Data("FAIL: \(message)\n".utf8))
        exit(1)
    }
}

@main
struct LiveStreamChecks {
    static func main() {
        require(LiveStreamResponse.allows(mimeType: "multipart/x-mixed-replace", statusCode: 200), "the stream envelope must be accepted")
        require(LiveStreamResponse.allows(mimeType: "image/jpeg", statusCode: 200), "URLSession per-part JPEG responses must be accepted")
        require(!LiveStreamResponse.allows(mimeType: "text/html", statusCode: 200), "an HTML error page must not be treated as video")
        require(!LiveStreamResponse.allows(mimeType: "image/jpeg", statusCode: 404), "HTTP errors must be rejected")
        require(!LiveStreamResponse.allows(mimeType: nil, statusCode: 200), "missing content type must be rejected")
        let first = Data([0xFF, 0xD8, 0x01, 0x02, 0xFF, 0xD9])
        let second = Data([0xFF, 0xD8, 0x03, 0xFF, 0xD9])
        var assembler = LiveFrameAssembler()
        require(assembler.beginPart(mimeType: "multipart/x-mixed-replace").isEmpty, "the envelope must not create an image")
        require(assembler.beginPart(mimeType: "image/jpeg").isEmpty, "a new JPEG part starts empty")
        require(assembler.append(first.prefix(3)).isEmpty, "half a JPEG part must wait")
        require(assembler.append(first.suffix(3)) == [first], "the completed JPEG part must be delivered")
        require(assembler.beginPart(mimeType: "image/jpeg").isEmpty, "the delivered frame must not repeat")
        require(assembler.append(second) == [second], "a complete second JPEG must be delivered directly")

        var truncated = LiveFrameAssembler()
        _ = truncated.beginPart(mimeType: "image/jpeg")
        require(truncated.append(first.prefix(3)).isEmpty, "truncated part must not decode")
        require(truncated.beginPart(mimeType: "image/jpeg").isEmpty, "truncated bytes must not carry into the next part")
        require(truncated.append(second) == [second], "the next valid part must recover")

        var raw = LiveFrameAssembler()
        _ = raw.beginPart(mimeType: "multipart/x-mixed-replace")
        var packet = Data("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: \(first.count)\r\n\r\n".utf8)
        packet.append(first)
        packet.append(Data("\r\n".utf8))
        require(raw.append(packet) == [first], "raw multipart bytes must retain Content-Length parsing")

        print("Live stream response validation: all checks passed")
    }
}
