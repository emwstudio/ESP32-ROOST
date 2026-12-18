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

private func makeDatabase(_ directory: URL, raw: String, species: String = "仓鼠") throws {
    let url = directory.appendingPathComponent("roost.db")
    var db: OpaquePointer?
    guard sqlite3_open(url.path, &db) == SQLITE_OK else { fatalError("cannot create fixture") }
    defer { sqlite3_close(db) }
    execute(db, """
        CREATE TABLE visits (id TEXT PRIMARY KEY, clip_path TEXT NOT NULL, started_at TEXT NOT NULL,
          ended_at TEXT NOT NULL, duration_seconds REAL NOT NULL, species_zh TEXT, species_latin TEXT,
          behavior TEXT NOT NULL, uncertainty TEXT, estimated_food_g REAL, food_amount_level TEXT NOT NULL,
          estimate_basis TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL, scene TEXT NOT NULL);
        CREATE TABLE model_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, visit_id TEXT NOT NULL,
          model TEXT NOT NULL, latency_seconds REAL NOT NULL, usage_json TEXT NOT NULL, raw_json TEXT NOT NULL);
        CREATE TABLE daily_summaries (id INTEGER PRIMARY KEY, summary_date TEXT, content TEXT, model TEXT);
    """)
    execute(db, "INSERT INTO visits VALUES ('visit-1', 'live/visit-1.mp4', '2026-12-17T17:47:53+00:00', '2026-12-17T17:48:04+00:00', 10.366667, '\(species)', NULL, 'other', '局部遮挡', NULL, 'unknown', '仅描述可见行为', 'needs_review', '2026-12-17T17:48:05+00:00', '\(species == "仓鼠" ? "hamster" : "balcony")');")
    var statement: OpaquePointer?
    guard sqlite3_prepare_v2(db, "INSERT INTO model_calls (visit_id, model, latency_seconds, usage_json, raw_json) VALUES ('visit-1', 'MiniCPM-V-4.7-35B-A3B', 1.2, '{}', ?)", -1, &statement, nil) == SQLITE_OK else { fatalError("cannot prepare fixture") }
    sqlite3_bind_text(statement, 1, raw, -1, transient)
    guard sqlite3_step(statement) == SQLITE_DONE else { fatalError("cannot insert fixture") }
    sqlite3_finalize(statement)
}

@main
struct MacHamsterAnalysisChecks {
    static func main() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("roost-mac-analysis-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let real = root.appendingPathComponent("real", isDirectory: true)
        try FileManager.default.createDirectory(at: real, withIntermediateDirectories: true)
        try makeDatabase(real, raw: rawHamsterResponse(location: "绿色容器边缘"))

        let loader = RoostDataLoader()
        let observed = try await loader.load(directory: real).hamsterAnalysis
        require(observed?.source == "real", "missing demo file must fall back to real visits")
        require(observed?.totalAppearances == 1, "one confirmed hamster visit must count once")
        require(observed?.insufficientData == true, "one real visit cannot establish a pattern")
        require(observed?.zones.map(\.name) == ["绿色容器边缘"], "only the observed location may be aggregated")
        require(observed?.paths.isEmpty == true, "one raw observation cannot invent a complete path")
        require(observed?.recommendations.map(\.title) == ["继续观察"], "insufficient evidence cannot recommend a trap position")
        require(observed?.lastSeenAt == "2026-12-17T17:48:04+00:00", "the actual visit timestamp must be retained")

        let analysisURL = real.appendingPathComponent("analysis.json")
        try Data(#"{"source":"real","data_note":"真实数据"}"#.utf8).write(to: analysisURL)
        let invalidOverride = try await loader.load(directory: real).hamsterAnalysis
        require(invalidOverride?.source == "real" && invalidOverride?.totalAppearances == 1, "an invalid override must not replace real observations")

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
        try makeDatabase(bird, raw: #"{"bird_present":true,"behavior":"drinking","evidence":"喙接触水"}"#, species: "麻雀")
        let oldBird = try await loader.load(directory: bird).hamsterAnalysis
        require(oldBird == nil, "an old bird observation must not become hamster evidence")
        print("Mac hamster analysis real fallback, override validation, and legacy isolation: all checks passed")
    }
}
