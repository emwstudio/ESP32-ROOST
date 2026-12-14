import Foundation

struct LiveFrameAssembler {
    private var multipart = MultipartJPEGDecoder()
    private var isJPEGPart = false
    private var part = Data()

    mutating func beginPart(mimeType: String?) -> [Data] {
        let completed = finishPart()
        isJPEGPart = mimeType?.lowercased().hasPrefix("image/jpeg") == true
        part.removeAll(keepingCapacity: true)
        return completed
    }

    mutating func append(_ data: Data) -> [Data] {
        guard isJPEGPart else { return multipart.append(data) }
        part.append(data)
        return finishPart()
    }

    private mutating func finishPart() -> [Data] {
        guard part.count >= 4,
              part.starts(with: [0xFF, 0xD8]),
              part.suffix(2).elementsEqual([0xFF, 0xD9])
        else { return [] }
        let frame = part
        part.removeAll(keepingCapacity: true)
        return [frame]
    }
}
