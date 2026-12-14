import Foundation

enum LiveStreamResponse {
    static func allows(mimeType: String?, statusCode: Int) -> Bool {
        guard statusCode == 200, let mimeType else { return false }
        let mediaType = mimeType.split(separator: ";", maxSplits: 1).first?
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return mediaType == "multipart/x-mixed-replace" || mediaType == "image/jpeg"
    }
}
