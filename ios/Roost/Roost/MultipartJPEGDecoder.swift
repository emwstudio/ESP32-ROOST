import Foundation

struct MultipartJPEGDecoder {
    private var buffer = Data()
    private let boundary = Data("--frame".utf8)
    private let headerEnd = Data("\r\n\r\n".utf8)

    mutating func append(_ data: Data) -> [Data] {
        buffer.append(data)
        var frames: [Data] = []
        while let boundaryRange = buffer.range(of: boundary) {
            if boundaryRange.lowerBound > buffer.startIndex {
                buffer.removeSubrange(..<boundaryRange.lowerBound)
            }
            let headerStart = boundaryRange.upperBound
            guard headerStart < buffer.endIndex else { break }
            guard let headerRange = buffer.range(of: headerEnd, in: headerStart..<buffer.endIndex) else {
                break
            }
            let headers = String(decoding: buffer[headerStart..<headerRange.lowerBound], as: UTF8.self)
            guard let length = Self.contentLength(headers), length > 0 else {
                discardCurrentPart(after: headerRange.upperBound)
                continue
            }
            let frameStart = headerRange.upperBound
            let frameEnd = frameStart + length
            guard frameEnd <= buffer.count else {
                break
            }
            let jpeg = buffer.subdata(in: frameStart..<frameEnd)
            buffer.removeSubrange(..<frameEnd)
            if buffer.starts(with: Data("\r\n".utf8)) {
                buffer.removeFirst(2)
            }
            if jpeg.starts(with: [0xFF, 0xD8]), jpeg.suffix(2).elementsEqual([0xFF, 0xD9]) {
                frames.append(jpeg)
            }
        }
        return frames
    }

    private static func contentLength(_ headers: String) -> Int? {
        for line in headers.split(whereSeparator: \.isNewline) {
            let parts = line.split(separator: ":", maxSplits: 1)
            guard parts.count == 2,
                  parts[0].trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "content-length"
            else { continue }
            return Int(parts[1].trimmingCharacters(in: .whitespacesAndNewlines))
        }
        return nil
    }

    private mutating func discardCurrentPart(after headerEnd: Int) {
        guard let nextBoundary = buffer.range(of: boundary, in: headerEnd..<buffer.endIndex) else {
            buffer.removeAll(keepingCapacity: true)
            return
        }
        buffer.removeSubrange(..<nextBoundary.lowerBound)
    }
}
