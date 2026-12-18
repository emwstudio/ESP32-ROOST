import Foundation

struct Snapshot: Decodable {
    let scene: String
    let visits: [Visit]
    let summaries: [DailySummary]
    let stats: Statistics
    let cageSubjects: [CageSubject]
    let achievements: [Achievement]
    let cageToday: [CageToday]
    let hamsterAnalysis: HamsterAnalysis?

    enum CodingKeys: String, CodingKey {
        case scene, visits, summaries, stats, cageSubjects, achievements, cageToday, hamsterAnalysis
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        scene = try values.decodeIfPresent(String.self, forKey: .scene) ?? "balcony"
        visits = try values.decode([Visit].self, forKey: .visits)
        summaries = try values.decode([DailySummary].self, forKey: .summaries)
        stats = try values.decode(Statistics.self, forKey: .stats)
        cageSubjects = try values.decodeIfPresent([CageSubject].self, forKey: .cageSubjects) ?? []
        achievements = try values.decodeIfPresent([Achievement].self, forKey: .achievements) ?? []
        cageToday = try values.decodeIfPresent([CageToday].self, forKey: .cageToday) ?? []
        hamsterAnalysis = (try? values.decodeIfPresent(HamsterAnalysis.self, forKey: .hamsterAnalysis)) ?? nil
    }
}

struct BehaviorCounts: Decodable, Hashable {
    let drinking: Int
    let eating: Int
}

struct CageSubject: Decodable, Identifiable, Hashable {
    let id: String
    let displayName: String
    let color: String
    let speciesZh: String?
    let speciesLatin: String?
    let speciesConfidence: String?
    let speciesEvidence: String?
    let updatedAt: String?
    let lastSeenAt: String?
    let lastBehavior: String?
    let lastEvidence: String?
    let lastUncertainty: String?
    let todayCounts: BehaviorCounts
    let totalCounts: BehaviorCounts

    var speciesLabel: String {
        guard let speciesZh, !speciesZh.isEmpty else { return "品种待确认" }
        let confidence = ["low": "低置信度", "medium": "中置信度", "high": "高置信度"][speciesConfidence ?? ""] ?? "候选待复核"
        return "\(confidence)·\(speciesZh)"
    }
}

struct Achievement: Decodable, Identifiable, Hashable {
    let id: String
    let subjectId: String
    let behavior: String
    let threshold: Int
    let count: Int
    let unlockedAt: String?
    let sourceEventId: String?

    var isUnlocked: Bool { unlockedAt != nil }
    var progress: Double { min(1, max(0, Double(count) / Double(threshold))) }
    var symbol: String { behavior == "drinking" ? "drop.fill" : "fork.knife" }
}

struct CageToday: Decodable, Identifiable, Hashable {
    let subjectId: String
    let drinking: Int
    let eating: Int
    let hours: [HourlyCount]

    var id: String { subjectId }
    var total: Int { drinking + eating }
}

struct HourlyCount: Decodable, Identifiable, Hashable {
    let hour: Int
    let count: Int

    var id: Int { hour }
}

struct SubjectBehavior: Decodable, Hashable {
    let subjectId: String
    let displayName: String
    let behaviors: [String]

    var displayText: String {
        "\(displayName)·\(behaviors.map(behaviorName).joined(separator: "、"))"
    }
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
    let location: String?
    let activity: String?
    let recordingUrl: String?
    let subjectIds: [String]?
    let subjectNames: [String]?
    let subjectBehaviors: [SubjectBehavior]?

    var candidateSpecies: String? {
        guard let name = speciesZh?.trimmingCharacters(in: .whitespacesAndNewlines), !name.isEmpty else { return nil }
        return name
    }

    var hamsterLocationName: String {
        guard let location, !location.isEmpty, !["unknown", "null", "未知", "不确定"].contains(location.lowercased()) else {
            return "具体位置待确认"
        }
        return location
    }

    var hamsterActivityName: String {
        let names = [
            "running": "跑动", "climbing": "攀爬", "exploring": "探索",
            "eating": "进食", "drinking": "饮水", "grooming": "梳理",
            "resting": "休息", "other": "活动",
        ]
        guard let activity, !activity.isEmpty, activity != "unknown" else { return "具体动作待确认" }
        return activity.split(separator: ",").map { names[String($0)] ?? "具体动作待确认" }.joined(separator: "、")
    }

    var speciesName: String {
        if candidateSpecies == "仓鼠" { return "仓鼠" }
        if let subjectNames {
            return subjectNames.isEmpty ? "身份待确认的小鸟" : subjectNames.joined(separator: "、")
        }
        guard let candidateSpecies else { return "待确认鸟种" }
        return needsReview ? "待复核·\(candidateSpecies)" : candidateSpecies
    }

    var needsReview: Bool {
        status == "needs_review" || !(uncertainty ?? "").isEmpty
    }

    var behaviorName: String {
        if let subjectBehaviors, !subjectBehaviors.isEmpty {
            return subjectBehaviors.map(\.displayText).joined(separator: "，")
        }
        return RoostBehavior.name(behavior)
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

    static func relative(_ value: String?, now: Date = Date()) -> String {
        guard let value, let date = date(value) else { return "等待清晰画面" }
        let elapsed = now.timeIntervalSince(date)
        if elapsed < 0 { return display(value) }
        if elapsed < 60 { return "刚刚" }
        if elapsed < 3600 { return "\(Int(elapsed / 60)) 分钟前" }
        if elapsed < 86400 { return "\(Int(elapsed / 3600)) 小时前" }
        return display(value)
    }

    static func display(_ value: String) -> String {
        guard let date = date(value) else { return value }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.dateFormat = "M月d日 HH:mm:ss"
        return formatter.string(from: date)
    }
}

enum RoostBehavior {
    static func name(_ behavior: String) -> String {
        let names = [
            "drinking": "饮水", "eating": "进食", "preening": "梳毛",
            "perching": "停留", "alert": "警戒", "other": "活动", "unknown": "待确认",
        ]
        if behavior.isEmpty { return "尚无行为记录" }
        return behavior.split(separator: ",").map {
            names[String($0)] ?? String($0)
        }.joined(separator: "、")
    }
}

func behaviorName(_ behavior: String) -> String {
    RoostBehavior.name(behavior)
}

func distributionMaximum(_ counts: [String: Int]) -> Int {
    max(1, counts.values.max() ?? 0)
}

func durationText(_ seconds: Double) -> String {
    if seconds >= 3600 { return String(format: "%.1f 小时", seconds / 3600) }
    if seconds >= 60 { return String(format: "%.1f 分钟", seconds / 60) }
    return String(format: "%.1f 秒", seconds)
}
