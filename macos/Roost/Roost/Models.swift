import Foundation

struct Recording: Identifiable, Hashable {
    let url: URL
    let date: Date
    let bytes: Int64
    let duration: Double?
    let hasAudio: Bool
    let isPlayable: Bool
    let error: String?
    let isVisit: Bool
    var id: String { url.path }
    var title: String { url.lastPathComponent }
    var isEvent: Bool { isVisit || url.path.contains("/candidates/") }
    var formattedDuration: String {
        guard let duration, duration.isFinite else { return "时长读取中" }
        let seconds = Int(duration.rounded())
        return String(format: "%02d:%02d", seconds / 60, seconds % 60)
    }
    var status: String { isPlayable ? (hasAudio ? "现场声音" : "无音轨") : (error ?? "尚未写完") }
}

struct Visit: Identifiable, Hashable {
    let id: String
    let clipPath: String
    let startedAt: String
    let endedAt: String
    let duration: Double
    let species: String?
    let latin: String?
    let behavior: String
    let uncertainty: String?
    let foodGrams: Double?
    let foodLevel: String
    let estimateBasis: String?
    let evidence: String?
    let status: String
    let model: String?
    let modelLatency: Double?
    let scene: String?
    var confirmedSpecies: String? {
        guard status != "needs_review", let name = species?.trimmingCharacters(in: .whitespacesAndNewlines), !name.isEmpty else { return nil }
        return name
    }
    var speciesName: String {
        if let confirmedSpecies { return confirmedSpecies }
        guard let candidate = species?.trimmingCharacters(in: .whitespacesAndNewlines), !candidate.isEmpty else { return "待确认鸟种" }
        return "待复核·\(candidate)"
    }
    var date: Date? { RoostDates.date(endedAt) }
    var behaviorName: String {
        ["drinking": "饮水", "eating": "进食", "preening": "梳毛", "perching": "停留", "alert": "警戒", "other": "活动", "unknown": "待确认"][behavior] ?? behavior
    }
}

struct DailySummary: Identifiable, Hashable {
    let id: Int
    let date: String
    let content: String
    let model: String
}

struct Snapshot {
    let recordings: [Recording]
    let visits: [Visit]
    let summaries: [DailySummary]
    let hamsterAnalysis: HamsterAnalysis?

    init(recordings: [Recording], visits: [Visit], summaries: [DailySummary], hamsterAnalysis: HamsterAnalysis? = nil) {
        self.recordings = recordings
        self.visits = visits
        self.summaries = summaries
        self.hamsterAnalysis = hamsterAnalysis
    }
}

enum RoostDates {
    static func date(_ value: String) -> Date? {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.date(from: value) ?? ISO8601DateFormatter().date(from: value)
    }
    static func recordingDate(_ name: String, fallback: Date) -> Date {
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyyMMdd_HHmmss"
        return formatter.date(from: String(name.prefix(15))) ?? fallback
    }
    static let day: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy年M月d日"
        return formatter
    }()
    static let time: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "M月d日 HH:mm:ss"
        return formatter
    }()
}

func durationText(_ seconds: Double) -> String {
    if seconds >= 3600 { return String(format: "%.1f 小时", seconds / 3600) }
    if seconds >= 60 { return String(format: "%.1f 分钟", seconds / 60) }
    return String(format: "%.1f 秒", seconds)
}
