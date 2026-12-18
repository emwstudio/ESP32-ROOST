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

private struct ObservedHamster {
    let location: String
    let activity: String
    let evidence: String
}

private enum RawHamsterObservation {
    static let activities: Set<String> = ["running", "climbing", "exploring", "eating", "drinking", "grooming", "resting", "other", "unknown"]
    static let unknownLocations: Set<String> = ["unknown", "null", "未知", "不确定"]

    static func visits(_ visit: Visit) -> [ObservedHamster] {
        guard let evidence = visit.evidence,
              let root = try? JSONSerialization.jsonObject(with: Data(evidence.utf8)) as? [String: Any] else { return [] }
        if let segments = root["segments"] as? [[String: Any]] {
            return segments.compactMap(observation)
        }
        if let choices = root["choices"] as? [[String: Any]],
           let message = choices.first?["message"] as? [String: Any] {
            if let content = message["content"] as? String,
               let object = try? JSONSerialization.jsonObject(with: Data(content.utf8)) as? [String: Any] {
                return observation(object).map { [$0] } ?? []
            }
            if let content = message["content"] as? [String: Any] {
                return observation(content).map { [$0] } ?? []
            }
            return []
        }
        return observation(root).map { [$0] } ?? []
    }

    private static func observation(_ value: [String: Any]) -> ObservedHamster? {
        let present = (value["present"] ?? value["bird_present"]) as? Bool
        guard present == true,
              let activity = value["activity"] as? String, activities.contains(activity),
              let evidence = (value["evidence"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines), !evidence.isEmpty else { return nil }
        let location = (value["location"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return ObservedHamster(location: location.isEmpty || unknownLocations.contains(location.lowercased()) ? "视野内（位置待确认）" : location,
                               activity: activity, evidence: evidence)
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
        var zones: [String: ActivityZone] = [:]
        var paths: [String: ActivityPath] = [:]
        for (visit, values) in observations {
            if let date = visit.date {
                let hour = Calendar.current.component(.hour, from: date)
                hours[hour, default: 0] += 1
            }
            let evidence = values.map(\.evidence).joined(separator: "\n")
            let locations = values.map(\.location).filter { $0 != "视野内（位置待确认）" }
            let route = visibleRoute(evidence: evidence, locations: insufficient ? [] : locations)
            for name in insufficient ? locations : route.isEmpty ? locations : route {
                let role = zoneRole(name, activity: values[0].activity, evidence: evidence)
                let seconds = locations.contains(name) ? max(0, visit.duration) / Double(max(1, locations.count)) : 0
                if var zone = zones[name] {
                    zone = ActivityZone(name: name, visits: zone.visits + 1, seconds: zone.seconds + seconds, role: zone.role)
                    zones[name] = zone
                } else {
                    zones[name] = ActivityZone(name: name, visits: 1, seconds: seconds, role: role)
                }
            }
            if locations.isEmpty {
                let name = "视野内（位置待确认）"
                zones[name] = ActivityZone(name: name, visits: (zones[name]?.visits ?? 0) + 1, seconds: zones[name]?.seconds ?? 0, role: "位置待确认")
            }
            if !insufficient, !route.isEmpty {
                let id = route.joined(separator: " → ")
                paths[id] = ActivityPath(zones: route, count: (paths[id]?.count ?? 0) + 1, lastSeenAt: paths[id]?.lastSeenAt ?? visit.endedAt)
            }
        }
        let latest = observations.compactMap { $0.0.date }.max()
        let lastSeenAt = observations.first { $0.0.date == latest }?.0.endedAt
        let sortedPaths = paths.values.sorted { lhs, rhs in
            lhs.count == rhs.count ? lhs.id < rhs.id : lhs.count > rhs.count
        }
        return HamsterAnalysis(source: "real",
                               model: observations.compactMap(\.0.model).first ?? "MiniCPM-V-4.7-35B-A3B",
                               summary: "共记录 \(observations.count) 次有效仓鼠活动；只汇总可见位置和动作，请结合原录像复核。",
                               dataNote: insufficient ? "真实观察；样本不足，继续积累后再判断常用路径。" : "真实观察；位置与可见路径依据模型证据，不代表稳定习性或确定藏匿点。",
                               totalAppearances: observations.count,
                               lastSeenAt: lastSeenAt,
                               activeHours: hours.sorted { $0.key < $1.key }.map(ActivityHour.init),
                               zones: zones.values.sorted { $0.name < $1.name },
                               paths: sortedPaths,
                               recommendations: recommendations(count: observations.count, path: sortedPaths.first),
                               insufficientData: insufficient)
    }

    private static func visibleRoute(evidence: String, locations: [String]) -> [String] {
        guard !locations.isEmpty else { return [] }
        let source = capture(#"从([^，。\n]+?)(?:出现|爬向|钻入|进入)"#, in: evidence)
        let destination = capture(#"进入([^，。\n]+?)(?:内部|内)"#, in: evidence).map { $0 + "内部" }
        return ((source.map { [$0] } ?? []) + locations + (destination.map { [$0] } ?? [])).reduce(into: [String]()) { result, name in
            if !result.contains(name) { result.append(name) }
        }
    }

    private static func capture(_ pattern: String, in value: String) -> String? {
        guard let expression = try? NSRegularExpression(pattern: pattern) else { return nil }
        let range = NSRange(value.startIndex..., in: value)
        guard let match = expression.firstMatch(in: value, range: range), let capture = Range(match.range(at: 1), in: value) else { return nil }
        return String(value[capture]).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private static func zoneRole(_ name: String, activity: String, evidence: String) -> String {
        if name.hasSuffix("内部"), evidence.contains("进入") || evidence.contains("藏") || evidence.contains("躲") { return "藏匿候选" }
        return ["eating": "进食点", "drinking": "饮水点", "resting": "休息点"][activity] ?? "活动通道"
    }

    private static func recommendations(count: Int, path: ActivityPath?) -> [PlacementAdvice] {
        guard count >= 3 else {
            return [PlacementAdvice(title: "继续观察", detail: "当前只有 \(count) 次有效记录，暂不判断常用路径或活捉笼位置。", zone: "")]
        }
        guard let path, path.count >= 2 else {
            return [PlacementAdvice(title: "继续观察", detail: "现有可见路径较为分散，暂不判断常用通道或活捉笼位置。", zone: "")]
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
