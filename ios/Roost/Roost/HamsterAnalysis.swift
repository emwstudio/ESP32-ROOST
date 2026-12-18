import Foundation

struct HamsterAnalysis: Decodable {
    let source: String
    let model: String
    let summary: String
    let dataNote: String
    let totalAppearances: Int
    let lastSeenAt: String?
    let activeHours: [ActivityHour]
    let zones: [ActivityZone]
    let paths: [ActivityPath]
    let recommendations: [PlacementAdvice]
    let insufficientData: Bool

    var sourceLabel: String { source == "demo" ? "演示数据" : "真实观察" }
    var primaryPath: ActivityPath? { paths.max { $0.count < $1.count } }
}

struct ActivityHour: Decodable, Identifiable {
    let hour: Int
    let count: Int
    var id: Int { hour }
}

struct ActivityZone: Decodable, Identifiable {
    let name: String
    let visits: Int
    let seconds: Double
    let role: String
    var id: String { name }
}

struct ActivityPath: Decodable, Identifiable {
    let zones: [String]
    let count: Int
    let lastSeenAt: String?
    var id: String { zones.joined(separator: " → ") }
}

struct PlacementAdvice: Decodable, Identifiable {
    let title: String
    let detail: String
    let zone: String
    var id: String { title + zone }
}
