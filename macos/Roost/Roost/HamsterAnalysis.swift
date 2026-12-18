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
    var isValidDemo: Bool {
        source == "demo" && dataNote.contains("演示") && totalAppearances >= 0
            && activeHours.allSatisfy { (0...23).contains($0.hour) && $0.count >= 0 }
            && zones.allSatisfy { !$0.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && $0.visits >= 0 && $0.seconds.isFinite && $0.seconds >= 0 }
            && paths.allSatisfy { !$0.zones.isEmpty && $0.zones.allSatisfy { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty } && $0.count >= 0 }
    }
}

private let unknownHamsterLocation = "视野内（位置待确认）"
private let unknownHamsterLocations: Set<String> = ["unknown", "null", "未知", "不确定", "无法判断", "位置待确认", "视野内", unknownHamsterLocation]

private func knownHamsterLocation(_ value: String?) -> String? {
    guard let value = value?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty,
          !unknownHamsterLocations.contains(value.lowercased()) else { return nil }
    return value
}

private struct ObservedHamster {
    let location: String
    let activity: String
    let evidence: String
}

private enum RawHamsterObservation {
    static let activities: Set<String> = ["running", "climbing", "exploring", "eating", "drinking", "grooming", "resting", "other", "unknown"]

    static func visits(_ visit: Visit) -> [ObservedHamster] {
        guard visit.scene == "hamster", let evidence = visit.evidence,
              let root = try? JSONSerialization.jsonObject(with: Data(evidence.utf8)) as? [String: Any] else { return [] }
        if let segments = root["segments"] as? [[String: Any]] {
            return segments.flatMap(observation)
        }
        if let choices = root["choices"] as? [[String: Any]],
           let message = choices.first?["message"] as? [String: Any] {
            if let content = message["content"] as? String,
               let object = try? JSONSerialization.jsonObject(with: Data(content.utf8)) as? [String: Any] {
                return observation(object)
            }
            if let content = message["content"] as? [String: Any] {
                return observation(content)
            }
            return []
        }
        return observation(root)
    }

    private static func observation(_ value: [String: Any]) -> [ObservedHamster] {
        let present = (value["present"] ?? value["bird_present"]) as? Bool
        guard present == true,
              let activity = value["activity"] as? String, activities.contains(activity),
              let evidence = (value["evidence"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines), !evidence.isEmpty else { return [] }
        let location = (value["location"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let locations = location.split(separator: "；").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
        if locations.isEmpty {
            return [ObservedHamster(location: unknownHamsterLocation, activity: activity, evidence: evidence)]
        }
        return locations.map { ObservedHamster(location: $0, activity: locations.count == 1 ? activity : "", evidence: evidence) }
    }
}

extension HamsterAnalysis {
    static func observed(visits: [Visit]) -> HamsterAnalysis? {
        let observations = visits.compactMap { visit -> (Visit, [ObservedHamster])? in
            let values = RawHamsterObservation.visits(visit)
            return values.isEmpty ? nil : (visit, values)
        }
        guard !observations.isEmpty else { return nil }
        let insufficient = observations.count < 3
        var hours: [Int: Int] = [:]
        var directCounts: [String: Int] = [:]
        var zoneActivities: [String: Set<String>] = [:]
        var hidingEvidence: Set<String> = []
        var zones: [String: ActivityZone] = [:]
        var paths: [String: ActivityPath] = [:]
        for (visit, values) in observations {
            if let date = visit.date {
                let hour = Calendar.current.component(.hour, from: date)
                hours[hour, default: 0] += 1
            }
            let pairs = values.compactMap { value -> (String, String)? in
                knownHamsterLocation(value.location).map { ($0, value.activity) }
            }
            let locations = unique(pairs.map(\.0))
            for (location, activity) in pairs {
                zoneActivities[location, default: []].insert(activity)
            }
            let evidence = values.map(\.evidence).joined(separator: "\n")
            let route = insufficient ? [] : visibleRoute(evidence: evidence, locations: locations)
            for name in unique(locations + route) {
                let attributableSeconds = locations.count == 1 && locations[0] == name ? finiteDuration(visit.duration) : 0
                zones[name] = ActivityZone(name: name, visits: (zones[name]?.visits ?? 0) + 1,
                                           seconds: (zones[name]?.seconds ?? 0) + attributableSeconds, role: "观察位置")
                if locations.contains(name) { directCounts[name, default: 0] += 1 }
                if name.hasSuffix("内部"), evidence.contains("进入") || evidence.contains("藏") || evidence.contains("躲") {
                    hidingEvidence.insert(name)
                }
            }
            if locations.isEmpty {
                zones[unknownHamsterLocation] = ActivityZone(name: unknownHamsterLocation, visits: (zones[unknownHamsterLocation]?.visits ?? 0) + 1,
                                                             seconds: zones[unknownHamsterLocation]?.seconds ?? 0, role: "位置待确认")
            }
            if !route.isEmpty {
                let id = route.joined(separator: " → ")
                paths[id] = ActivityPath(zones: route, count: (paths[id]?.count ?? 0) + 1,
                                         lastSeenAt: latestTimestamp(paths[id]?.lastSeenAt, visit.endedAt))
            }
        }
        for (name, zone) in zones where name != unknownHamsterLocation {
            let role: String
            if insufficient {
                role = "观察位置"
            } else if hidingEvidence.contains(name) && zone.visits >= 2 {
                role = "藏匿候选"
            } else if let activities = zoneActivities[name] {
                role = activities.count == 1 ? ["eating": "进食点", "drinking": "饮水点", "resting": "休息点"][activities.first ?? ""] ?? "活动区域" : "活动区域"
            } else {
                role = "路径节点"
            }
            zones[name] = ActivityZone(name: name, visits: zone.visits, seconds: zone.seconds, role: role)
        }
        let sortedPaths = paths.values.sorted { lhs, rhs in
            lhs.count == rhs.count ? lhs.id < rhs.id : lhs.count > rhs.count
        }
        return HamsterAnalysis(source: "real",
                               model: observations.compactMap(\.0.model).first ?? "MiniCPM-V-4.7-35B-A3B",
                               summary: summary(count: observations.count, directCounts: directCounts),
                               dataNote: insufficient ? "真实观察；样本不足，继续积累后再判断常用路径。" : "真实观察；位置与可见路径依据模型证据，不代表稳定习性或确定藏匿点。",
                               totalAppearances: observations.count,
                               lastSeenAt: observations.map(\.0.endedAt).filter { RoostDates.date($0) != nil }.max { RoostDates.date($0)! < RoostDates.date($1)! },
                               activeHours: hours.sorted { $0.key < $1.key }.map { ActivityHour(hour: $0.key, count: $0.value) },
                               zones: zones.values.sorted { $0.visits == $1.visits ? $0.name < $1.name : $0.visits > $1.visits },
                               paths: sortedPaths,
                               recommendations: recommendations(count: observations.count, path: sortedPaths.first),
                               insufficientData: insufficient)
    }

    private static func unique(_ values: [String]) -> [String] {
        var seen: Set<String> = []
        return values.filter { seen.insert($0).inserted }
    }

    private static func finiteDuration(_ value: Double) -> Double {
        value.isFinite ? max(0, value) : 0
    }

    private static func latestTimestamp(_ current: String?, _ candidate: String) -> String {
        guard let current, let currentDate = RoostDates.date(current), let candidateDate = RoostDates.date(candidate) else { return current ?? candidate }
        return candidateDate >= currentDate ? candidate : current
    }

    private static func summary(count: Int, directCounts: [String: Int]) -> String {
        if let maximum = directCounts.values.max() {
            let leaders = directCounts.filter { $0.value == maximum }.map(\.key)
            if leaders.count == 1 {
                return "共记录 \(count) 次有效仓鼠活动；记录最多的已知位置是\(leaders[0])（\(maximum)次）。"
            }
        }
        return "共记录 \(count) 次有效仓鼠活动；已汇总实际可见位置，不判断主要区域。"
    }

    private static func visibleRoute(evidence: String, locations: [String]) -> [String] {
        let source = capture(#"从([^，。\n]+?)(?:出现|爬向|钻入|进入)"#, in: evidence).flatMap(knownHamsterLocation)
        let destination = capture(#"进入([^，。\n]+?)(?:内部|内)"#, in: evidence).flatMap(knownHamsterLocation).map { $0 + "内部" }
        let route = unique((source.map { [$0] } ?? []) + locations + (destination.map { [$0] } ?? []))
        return route.count >= 2 ? route : []
    }

    private static func capture(_ pattern: String, in value: String) -> String? {
        guard let expression = try? NSRegularExpression(pattern: pattern) else { return nil }
        let range = NSRange(value.startIndex..., in: value)
        guard let match = expression.firstMatch(in: value, range: range), let capture = Range(match.range(at: 1), in: value) else { return nil }
        return String(value[capture]).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private static func recommendations(count: Int, path: ActivityPath?) -> [PlacementAdvice] {
        guard count >= 3 else {
            return [PlacementAdvice(title: "继续观察", detail: "当前只有 \(count) 次有效记录，暂不判断常用路径或活捉笼位置。", zone: "")]
        }
        guard let path, path.count >= 2 else {
            return [PlacementAdvice(title: "继续观察", detail: "现有可见路径较为分散或仅有原地停留，暂不判断常用通道或活捉笼位置。", zone: "")]
        }
        let route = path.zones.last?.hasSuffix("内部") == true ? path.zones.dropLast() : ArraySlice(path.zones)
        let zone = route.joined(separator: " → ")
        guard !zone.isEmpty else {
            return [PlacementAdvice(title: "继续观察", detail: "可见位置仍不足，请结合原录像继续观察。", zone: "")]
        }
        return [PlacementAdvice(title: "沿主要通道布置活捉笼", detail: "可在\(zone)沿线放置活捉笼；依据\(path.count)次同一路径记录，仍需结合现场复核调整。", zone: zone)]
    }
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
