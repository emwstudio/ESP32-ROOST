import Foundation
import SQLite3

enum RoostSection: String { case recordings, analysis, speech }

private let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

private func require(_ condition: @autoclosure () -> Bool, _ message: String) {
    guard condition() else {
        FileHandle.standardError.write(Data("FAIL: \(message)\n".utf8))
        exit(1)
    }
}

private func execute(_ db: OpaquePointer?, _ sql: String) {
    guard sqlite3_exec(db, sql, nil, nil, nil) == SQLITE_OK else {
        fatalError(String(cString: sqlite3_errmsg(db)))
    }
}

private func rawHamsterResponse(location: String, activity: String = "climbing", evidence: String = "仓鼠前爪攀在容器边缘") -> String {
    let observation = ["present": true, "location": location, "activity": activity, "evidence": evidence, "uncertainty": "局部遮挡"] as [String: Any]
    let content = String(data: try! JSONSerialization.data(withJSONObject: observation), encoding: .utf8)!
    let response = ["id": "chatcmpl-test", "model": "MiniCPM-V-4.7-35B-A3B", "choices": [["index": 0, "message": ["role": "assistant", "content": content]]]] as [String: Any]
    return String(data: try! JSONSerialization.data(withJSONObject: response), encoding: .utf8)!
}

private struct FixtureRecord {
    let id: String
    let raw: String
    let endedAt: String
    let duration: Double
    let scene: String
}

private func makeDatabase(_ directory: URL, records: [FixtureRecord], includeScene: Bool = true) throws {
    var db: OpaquePointer?
    guard sqlite3_open(directory.appendingPathComponent("roost.db").path, &db) == SQLITE_OK else { fatalError("cannot create fixture") }
    defer { sqlite3_close(db) }
    execute(db, """
        CREATE TABLE visits (id TEXT PRIMARY KEY, clip_path TEXT NOT NULL, started_at TEXT NOT NULL,
          ended_at TEXT NOT NULL, duration_seconds REAL NOT NULL, species_zh TEXT, species_latin TEXT,
          behavior TEXT NOT NULL, uncertainty TEXT, estimated_food_g REAL, food_amount_level TEXT NOT NULL,
          estimate_basis TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL, scene TEXT NOT NULL DEFAULT 'balcony');
        CREATE TABLE model_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, visit_id TEXT NOT NULL,
          model TEXT NOT NULL, latency_seconds REAL NOT NULL, usage_json TEXT NOT NULL, raw_json TEXT NOT NULL);
        CREATE TABLE daily_summaries (id INTEGER PRIMARY KEY, summary_date TEXT, content TEXT, model TEXT);
    """)
    if !includeScene { execute(db, "ALTER TABLE visits DROP COLUMN scene") }
    for record in records {
        let sceneColumns = includeScene ? ", scene" : ""
        let sceneValue = includeScene ? ", '\(record.scene)'" : ""
        execute(db, "INSERT INTO visits (id, clip_path, started_at, ended_at, duration_seconds, species_zh, species_latin, behavior, uncertainty, estimated_food_g, food_amount_level, estimate_basis, status, created_at\(sceneColumns)) VALUES ('\(record.id)', 'live/\(record.id).mp4', '\(record.endedAt)', '\(record.endedAt)', \(record.duration), '仓鼠', NULL, 'other', '局部遮挡', NULL, 'unknown', '仅描述可见行为', 'needs_review', '\(record.endedAt)'\(sceneValue));")
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(db, "INSERT INTO model_calls (visit_id, model, latency_seconds, usage_json, raw_json) VALUES (?, 'MiniCPM-V-4.7-35B-A3B', 1.2, '{}', ?)", -1, &statement, nil) == SQLITE_OK else { fatalError("cannot prepare fixture") }
        sqlite3_bind_text(statement, 1, record.id, -1, transient)
        sqlite3_bind_text(statement, 2, record.raw, -1, transient)
        guard sqlite3_step(statement) == SQLITE_DONE else { fatalError("cannot insert fixture") }
        sqlite3_finalize(statement)
    }
}

private func makeDatabase(_ directory: URL, raw: String, species: String = "仓鼠") throws {
    try makeDatabase(directory, records: [FixtureRecord(id: "visit-1", raw: raw, endedAt: "2026-12-17T17:48:04+00:00", duration: 10.366667, scene: species == "仓鼠" ? "hamster" : "balcony")])
}

private struct GoldenCase: Decodable {
    let name: String
    let visits: [GoldenVisit]
    let expected: GoldenExpected
}
private struct GoldenVisit: Decodable {
    let id: String
    let endedAt: String
    let durationSeconds: Double
    let observations: [GoldenObservation]
}
private struct GoldenObservation: Decodable {
    let location: String
    let activity: String
    let evidence: String
}
private struct GoldenExpected: Decodable {
    let totalAppearances: Int
    let insufficientData: Bool
    let lastSeenAt: String?
    let zones: [ActivityZone]
    let paths: [ActivityPath]
    let recommendationTitles: [String]
    let summaryZone: String?
}
private struct ZoneSnapshot: Equatable {
    let name: String
    let visits: Int
    let seconds: Double
    let role: String
}
private struct PathSnapshot: Equatable {
    let zones: [String]
    let count: Int
    let lastSeenAt: String?
}

private func rawSegments(_ observations: [GoldenObservation]) -> String {
    let segments = observations.map { observation -> [String: Any] in
        ["behavior": ["eating": "eating", "drinking": "drinking", "grooming": "preening", "resting": "perching"][observation.activity] ?? "other",
         "bird_present": true, "bird_count": 1, "species_zh": "仓鼠", "species_latin": NSNull(),
         "evidence": observation.evidence, "uncertainty": "", "food_change": "unknown",
         "estimated_food_g": NSNull(), "food_amount_level": "unknown",
         "estimate_basis": "仅描述可见位置和动作，不估计摄入量。", "model": "MiniCPM-V-4.7-35B-A3B",
         "latency_seconds": 0.1, "usage": NSNull(), "gram_estimation_enabled": false,
         "location": observation.location, "activity": observation.activity]
    }
    return String(data: try! JSONSerialization.data(withJSONObject: ["segments": segments]), encoding: .utf8)!
}

@main
struct MacHamsterAnalysisChecks {
    static func main() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("roost-mac-analysis-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let loader = RoostDataLoader()
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let fixture = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("hub/tests/fixtures/hamster_analysis_golden.json")
        let cases = try decoder.decode([GoldenCase].self, from: Data(contentsOf: fixture))
        require(cases.count == 3, "the shared golden fixtures must be loaded")
        for testCase in cases {
            let directory = root.appendingPathComponent(testCase.name, isDirectory: true)
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            let records = testCase.visits.map { FixtureRecord(id: $0.id, raw: rawSegments($0.observations), endedAt: $0.endedAt, duration: $0.durationSeconds, scene: "hamster") }
            try makeDatabase(directory, records: records)
            let analysis = try await loader.load(directory: directory).hamsterAnalysis
            let expected = testCase.expected
            require(analysis?.source == "real", "\(testCase.name): real source must be retained")
            require(analysis?.totalAppearances == expected.totalAppearances, "\(testCase.name): event count must not multiply with segments")
            require(analysis?.insufficientData == expected.insufficientData, "\(testCase.name): sample threshold must match")
            require(analysis?.lastSeenAt == expected.lastSeenAt, "\(testCase.name): latest timestamp must match")
            let actualZones = (analysis?.zones ?? []).map { ZoneSnapshot(name: $0.name, visits: $0.visits, seconds: $0.seconds, role: $0.role) }.sorted { $0.name < $1.name }
            let expectedZones = expected.zones.map { ZoneSnapshot(name: $0.name, visits: $0.visits, seconds: $0.seconds, role: $0.role) }.sorted { $0.name < $1.name }
            require(actualZones == expectedZones, "\(testCase.name): zone counts, attributable duration and roles must match the Hub")
            let actualPaths = (analysis?.paths ?? []).map { PathSnapshot(zones: $0.zones, count: $0.count, lastSeenAt: $0.lastSeenAt) }
            let expectedPaths = expected.paths.map { PathSnapshot(zones: $0.zones, count: $0.count, lastSeenAt: $0.lastSeenAt) }
            require(actualPaths == expectedPaths, "\(testCase.name): visible paths must match the Hub")
            require(analysis?.recommendations.map(\.title) == expected.recommendationTitles, "\(testCase.name): placement advice must match")
            if let zone = expected.summaryZone { require(analysis?.summary.contains(zone) == true, "\(testCase.name): majority location must drive the summary") }
        }

        let real = root.appendingPathComponent("real", isDirectory: true)
        try FileManager.default.createDirectory(at: real, withIntermediateDirectories: true)
        try makeDatabase(real, raw: rawHamsterResponse(location: "绿色容器内部", evidence: "仓鼠进入容器内部"))
        let observed = try await loader.load(directory: real).hamsterAnalysis
        require(observed?.source == "real", "missing demo file must fall back to real visits")
        require(observed?.totalAppearances == 1 && observed?.insufficientData == true, "one visit cannot establish a pattern")
        require(observed?.zones.map(\.role) == ["观察位置"], "one internal observation cannot become a hiding candidate")
        require(observed?.paths.isEmpty == true, "one observation cannot invent a complete path")
        require(observed?.recommendations.map(\.title) == ["继续观察"], "insufficient evidence cannot recommend a trap position")

        let unknown = root.appendingPathComponent("unknown", isDirectory: true)
        try FileManager.default.createDirectory(at: unknown, withIntermediateDirectories: true)
        try makeDatabase(unknown, raw: rawHamsterResponse(location: "", evidence: "看见仓鼠但位置不确定"))
        let unknownAnalysis = try await loader.load(directory: unknown).hamsterAnalysis
        require(unknownAnalysis?.totalAppearances == 1, "a missing location must retain the confirmed appearance")
        require(unknownAnalysis?.zones.map(\.name) == ["视野内（位置待确认）"], "missing locations must use the unknown placeholder")
        require(unknownAnalysis?.paths.isEmpty == true, "an unknown location cannot become a path")

        let analysisURL = real.appendingPathComponent("analysis.json")
        for invalid in [
            #"{"source":"real","data_note":"真实数据"}"#,
            #"{"source":"demo","data_note":"演示数据","total_appearances":18,"last_seen_at":null,"active_hours":[],"zones":[],"paths":[],"recommendations":[],"insufficient_data":false}"#,
        ] {
            try Data(invalid.utf8).write(to: analysisURL)
            let fallback = try await loader.load(directory: real).hamsterAnalysis
            require(fallback?.source == "real" && fallback?.totalAppearances == 1, "an invalid override must not replace real observations")
        }

        let demo = """
        {"source":"demo","model":"MiniCPM5-15B-A2.5B","summary":"演示归纳","data_note":"演示数据，不用于真实抓捕决策",
          "total_appearances":18,"last_seen_at":"2026-12-17T23:48:00+08:00",
          "active_hours":[{"hour":22,"count":12}],
          "zones":[{"name":"绿色容器边缘","visits":14,"seconds":82.0,"role":"活动通道"}],
          "paths":[{"zones":["红色包装袋旁","绿色容器边缘","绿色容器内部"],"count":12,"last_seen_at":"2026-12-17T23:48:00+08:00"}],
          "recommendations":[{"title":"沿主要通道布置活捉笼","detail":"演示建议","zone":"红色包装袋旁 → 绿色容器边缘"}],
          "insufficient_data":false}
        """
        try Data(demo.utf8).write(to: analysisURL)
        let validOverride = try await loader.load(directory: real).hamsterAnalysis
        require(validOverride?.source == "demo" && validOverride?.totalAppearances == 18, "an explicit valid demo must remain unchanged")
        require(validOverride?.primaryPath?.count == 12, "demo primary path must remain unchanged")

        let bird = root.appendingPathComponent("bird", isDirectory: true)
        try FileManager.default.createDirectory(at: bird, withIntermediateDirectories: true)
        try makeDatabase(bird, raw: rawHamsterResponse(location: "绿色容器边缘"), species: "麻雀")
        let birdAnalysis = try await loader.load(directory: bird).hamsterAnalysis
        require(birdAnalysis == nil, "an activity-shaped response from another scene must not become hamster evidence")

        let mixed = root.appendingPathComponent("mixed", isDirectory: true)
        try FileManager.default.createDirectory(at: mixed, withIntermediateDirectories: true)
        try makeDatabase(mixed, records: [
            FixtureRecord(id: "hamster", raw: rawHamsterResponse(location: "绿色容器边缘"), endedAt: "2026-12-17T17:48:04+00:00", duration: 5, scene: "hamster"),
            FixtureRecord(id: "other", raw: rawHamsterResponse(location: "鸟笼食盆"), endedAt: "2026-12-17T17:50:04+00:00", duration: 5, scene: "cage"),
        ])
        let isolated = try await loader.load(directory: mixed).hamsterAnalysis
        require(isolated?.totalAppearances == 1 && isolated?.zones.map(\.name) == ["绿色容器边缘"], "mixed-scene databases must filter by scene, not raw JSON shape")

        let legacy = root.appendingPathComponent("legacy", isDirectory: true)
        try FileManager.default.createDirectory(at: legacy, withIntermediateDirectories: true)
        try makeDatabase(legacy, raw: rawHamsterResponse(location: "绿色容器边缘"), species: "麻雀")
        let legacyURL = legacy.appendingPathComponent("roost.db")
        var db: OpaquePointer?
        guard sqlite3_open(legacyURL.path, &db) == SQLITE_OK else { fatalError("cannot open legacy fixture") }
        execute(db, "ALTER TABLE visits DROP COLUMN scene")
        sqlite3_close(db)
        let legacyAnalysis = try await loader.load(directory: legacy).hamsterAnalysis
        require(legacyAnalysis == nil, "a legacy database without a scene column must remain readable without inventing hamster visits")
        print("Mac hamster analysis shared golden cases, scene isolation, real fallback, and demo validation: all checks passed")
    }
}
