import Foundation

struct Snapshot: Decodable {
    let visits: [Visit]
    let summaries: [DailySummary]
    let stats: Statistics
}

struct Visit: Decodable, Identifiable, Hashable {
    let id: String
    let clipPath: String
    let startedAt: String
    let endedAt: String
    let durationSeconds: Double
    let speciesZh: String?
    let speciesLatin: String?
    let behavior: String
    let uncertainty: String?
    let estimatedFoodG: Double?
    let foodAmountLevel: String?
    let estimateBasis: String?
    let status: String
    let createdAt: String
    let model: String?
    let latencySeconds: Double?
    let evidence: String
    let recordingUrl: String

    var candidateSpecies: String? {
        guard let name = speciesZh?.trimmingCharacters(in: .whitespacesAndNewlines), !name.isEmpty else { return nil }
        return name
    }

    var speciesName: String {
        guard let candidateSpecies else { return "待确认鸟种" }
        return needsReview ? "待复核·\(candidateSpecies)" : candidateSpecies
    }

    var needsReview: Bool {
        status == "needs_review" || !(uncertainty ?? "").isEmpty
    }

    var behaviorName: String {
        ["eating": "进食", "preening": "梳毛", "perching": "停留", "alert": "警戒", "other": "活动", "unknown": "待确认"][behavior] ?? behavior
    }

    var arrivalText: String { RoostDates.display(startedAt) }
    var departureText: String { RoostDates.display(endedAt) }
}

struct DailySummary: Decodable, Identifiable, Hashable {
    let id: Int
    let summaryDate: String
    let content: String
    let model: String
    let createdAt: String
}

struct Statistics: Decodable {
    let visitCount: Int
    let candidateSpeciesCount: Int
    let totalDurationSeconds: Double
    let behaviorCounts: [String: Int]
    let speciesCounts: [String: Int]
}

enum RoostDates {
    static func date(_ value: String) -> Date? {
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return fractional.date(from: value) ?? ISO8601DateFormatter().date(from: value)
    }

    static func display(_ value: String) -> String {
        guard let date = date(value) else { return value }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.dateFormat = "M月d日 HH:mm:ss"
        return formatter.string(from: date)
    }
}

func behaviorName(_ behavior: String) -> String {
    ["eating": "进食", "preening": "梳毛", "perching": "停留", "alert": "警戒", "other": "活动", "unknown": "待确认"][behavior] ?? behavior
}

func durationText(_ seconds: Double) -> String {
    if seconds >= 3600 { return String(format: "%.1f 小时", seconds / 3600) }
    if seconds >= 60 { return String(format: "%.1f 分钟", seconds / 60) }
    return String(format: "%.1f 秒", seconds)
}
