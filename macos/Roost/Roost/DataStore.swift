import Foundation
import SQLite3
import AVFoundation
import AppKit

struct RoostDataLoader {
    func load(directory: URL) async throws -> Snapshot {
        let visits = try loadVisits(directory: directory)
        let summaries = try loadSummaries(directory: directory)
        return Snapshot(recordings: try await loadRecordings(directory: directory, visits: visits), visits: visits, summaries: summaries, hamsterAnalysis: loadHamsterAnalysis(directory: directory, visits: visits))
    }

    private func database(directory: URL) throws -> OpaquePointer? {
        let url = directory.appendingPathComponent("roost.db")
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        var db: OpaquePointer?
        let status = sqlite3_open_v2("file:\(url.path)?mode=ro", &db, SQLITE_OPEN_READONLY | SQLITE_OPEN_URI | SQLITE_OPEN_FULLMUTEX, nil)
        guard status == SQLITE_OK else {
            let message = db.map { String(cString: sqlite3_errmsg($0)) } ?? "未知错误"
            if let db { sqlite3_close_v2(db) }
            throw NSError(domain: "Roost.Database", code: Int(status), userInfo: [NSLocalizedDescriptionKey: message])
        }
        return db
    }

    private func rows(_ sql: String, db: OpaquePointer?) throws -> [[String: Any?]] {
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &statement, nil) == SQLITE_OK else {
            throw NSError(domain: "Roost.Database", code: 1, userInfo: [NSLocalizedDescriptionKey: String(cString: sqlite3_errmsg(db))])
        }
        defer { sqlite3_finalize(statement) }
        var result: [[String: Any?]] = []
        while true {
            let status = sqlite3_step(statement)
            if status == SQLITE_DONE { break }
            guard status == SQLITE_ROW else {
                throw NSError(domain: "Roost.Database", code: Int(status), userInfo: [NSLocalizedDescriptionKey: String(cString: sqlite3_errmsg(db))])
            }
            var row: [String: Any?] = [:]
            for index in 0..<sqlite3_column_count(statement) {
                let name = String(cString: sqlite3_column_name(statement, index))
                switch sqlite3_column_type(statement, index) {
                case SQLITE_NULL: row[name] = nil
                case SQLITE_INTEGER: row[name] = sqlite3_column_int64(statement, index)
                case SQLITE_FLOAT: row[name] = sqlite3_column_double(statement, index)
                default: row[name] = sqlite3_column_text(statement, index).map { String(cString: $0) }
                }
            }
            result.append(row)
        }
        return result
    }

    private func hasTable(_ name: String, db: OpaquePointer) throws -> Bool {
        let escaped = name.replacingOccurrences(of: "'", with: "''")
        return try !rows("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '\(escaped)'", db: db).isEmpty
    }

    private func loadVisits(directory: URL) throws -> [Visit] {
        guard let db = try database(directory: directory) else { return [] }
        defer { sqlite3_close_v2(db) }
        guard try hasTable("visits", db: db) else { return [] }
        return try rows("""
            SELECT v.*, m.model, m.latency_seconds, m.raw_json FROM visits v
            LEFT JOIN model_calls m ON m.id = (SELECT MAX(mc.id) FROM model_calls mc WHERE mc.visit_id = v.id)
            ORDER BY v.ended_at DESC
            """, db: db).map { row in
            Visit(id: row["id"] as? String ?? UUID().uuidString,
                  clipPath: row["clip_path"] as? String ?? "",
                  startedAt: row["started_at"] as? String ?? "",
                  endedAt: row["ended_at"] as? String ?? "",
                  duration: row["duration_seconds"] as? Double ?? 0,
                  species: row["species_zh"] as? String,
                  latin: row["species_latin"] as? String,
                  behavior: row["behavior"] as? String ?? "unknown",
                  uncertainty: row["uncertainty"] as? String,
                  foodGrams: row["estimated_food_g"] as? Double,
                  foodLevel: row["food_amount_level"] as? String ?? "unknown",
                  estimateBasis: row["estimate_basis"] as? String,
                  evidence: row["raw_json"] as? String,
                  status: row["status"] as? String ?? "unknown",
                  model: row["model"] as? String,
                  modelLatency: row["latency_seconds"] as? Double,
                  scene: row["scene"] as? String)
        }
    }

    private func loadSummaries(directory: URL) throws -> [DailySummary] {
        guard let db = try database(directory: directory) else { return [] }
        defer { sqlite3_close_v2(db) }
        guard try hasTable("daily_summaries", db: db) else { return [] }
        return try rows("SELECT id, summary_date, content, model FROM daily_summaries ORDER BY id DESC", db: db).map {
            DailySummary(id: Int($0["id"] as? Int64 ?? 0), date: $0["summary_date"] as? String ?? "", content: $0["content"] as? String ?? "", model: $0["model"] as? String ?? "")
        }
    }

    private func loadHamsterAnalysis(directory: URL, visits: [Visit]) -> HamsterAnalysis? {
        let url = directory.appendingPathComponent("analysis.json")
        if let data = try? Data(contentsOf: url) {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            if let demo = try? decoder.decode(HamsterAnalysis.self, from: data), demo.isValidDemo {
                return demo
            }
        }
        return .observed(visits: visits)
    }

    static func recordingURL(for clipPath: String, directory: URL) -> URL {
        if clipPath.hasPrefix("/") { return URL(fileURLWithPath: clipPath) }
        let local = directory.appendingPathComponent(clipPath)
        if FileManager.default.fileExists(atPath: local.path) { return local }
        return directory.deletingLastPathComponent().appendingPathComponent(clipPath)
    }

    private func loadRecordings(directory: URL, visits: [Visit]) async throws -> [Recording] {
        let live = directory.appendingPathComponent("live", isDirectory: true)
        let root = FileManager.default.fileExists(atPath: live.path) ? live : directory
        guard let enumerator = FileManager.default.enumerator(at: root, includingPropertiesForKeys: [.contentModificationDateKey, .fileSizeKey], options: [.skipsHiddenFiles]) else { return [] }
        var candidates: [(URL, Date, Int64)] = []
        let urls = enumerator.allObjects.compactMap { $0 as? URL }
        for url in urls where url.pathExtension.lowercased() == "mp4" {
            let attributes = try? url.resourceValues(forKeys: [.contentModificationDateKey, .fileSizeKey])
            let modified = attributes?.contentModificationDate ?? .distantPast
            candidates.append((url, RoostDates.recordingDate(url.lastPathComponent, fallback: modified), Int64(attributes?.fileSize ?? 0)))
        }
        for visit in visits {
            let url = Self.recordingURL(for: visit.clipPath, directory: directory)
            guard !candidates.contains(where: { $0.0.path == url.path }),
                  FileManager.default.fileExists(atPath: url.path) else { continue }
            let attributes = try? url.resourceValues(forKeys: [.contentModificationDateKey, .fileSizeKey])
            let modified = attributes?.contentModificationDate ?? .distantPast
            candidates.append((url, RoostDates.recordingDate(url.lastPathComponent, fallback: modified), Int64(attributes?.fileSize ?? 0)))
        }
        let visitPaths = Set(visits.map { Self.recordingURL(for: $0.clipPath, directory: directory).path })
        var recordings: [Recording] = []
        for (url, date, bytes) in candidates.sorted(by: { $0.1 > $1.1 }) {
            guard visitPaths.contains(url.path) else { continue }
            let asset = AVURLAsset(url: url)
            do {
                let duration = try await asset.load(.duration).seconds
                let tracks = try await asset.load(.tracks)
                recordings.append(Recording(url: url, date: date, bytes: bytes, duration: duration.isFinite ? duration : nil,
                                            hasAudio: tracks.contains { $0.mediaType == .audio }, isPlayable: !tracks.isEmpty, error: nil,
                                            isVisit: visitPaths.contains(url.path)))
            } catch {
                recordings.append(Recording(url: url, date: date, bytes: bytes, duration: nil, hasAudio: false, isPlayable: false,
                                            error: "录像可能仍在写入：\(error.localizedDescription)",
                                            isVisit: visitPaths.contains(url.path)))
            }
        }
        return recordings
    }
}

@MainActor
final class RoostStore: ObservableObject {
    @Published var section = RoostSection.recordings
    @Published var dataDirectory: URL
    @Published var recordings: [Recording] = []
    @Published var visits: [Visit] = []
    @Published var summaries: [DailySummary] = []
    @Published var hamsterAnalysis: HamsterAnalysis?
    @Published var selectedRecordingID: String?
    @Published var selectedVisitID: String?
    @Published var pendingSeekTime: Double?
    @Published var pendingPlaybackID: UUID?
    @Published var loading = false
    @Published var error: String?
    private let loader = RoostDataLoader()
    private var loadGeneration = 0

    var selectedRecording: Recording? { recordings.first { $0.id == selectedRecordingID } }
    var selectedVisit: Visit? { visits.first { $0.id == selectedVisitID } }

    init(dataDirectory: URL? = nil) {
        if let dataDirectory {
            self.dataDirectory = dataDirectory
        } else if let saved = UserDefaults.standard.string(forKey: "RoostDataDirectory") {
            self.dataDirectory = URL(fileURLWithPath: saved, isDirectory: true)
        } else {
            self.dataDirectory = URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
                .deletingLastPathComponent().appendingPathComponent("data", isDirectory: true)
        }
    }

    func chooseDirectory() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "使用此目录"
        panel.directoryURL = dataDirectory
        guard panel.runModal() == .OK, let url = panel.url else { return }
        dataDirectory = url
        selectedRecordingID = nil
        selectedVisitID = nil
        UserDefaults.standard.set(url.path, forKey: "RoostDataDirectory")
        Task { await refresh() }
    }

    func refresh() async {
        loadGeneration += 1
        let generation = loadGeneration
        let directory = dataDirectory
        loading = true
        error = nil
        do {
            let snapshot = try await loader.load(directory: directory)
            guard generation == loadGeneration else { return }
            recordings = snapshot.recordings
            visits = snapshot.visits
            summaries = snapshot.summaries
            hamsterAnalysis = snapshot.hamsterAnalysis
            if !recordings.contains(where: { $0.id == selectedRecordingID }) { selectedRecordingID = recordings.first?.id }
            if !visits.contains(where: { $0.id == selectedVisitID }) { selectedVisitID = visits.first?.id }
        } catch {
            guard generation == loadGeneration else { return }
            self.error = error.localizedDescription
        }
        loading = false
    }

    func play(_ visit: Visit) {
        selectedVisitID = visit.id
        guard let recording = recordings.first(where: { $0.url.path == recordingURL(for: visit).path }) else {
            error = "这条行为对应的录像不存在或尚未写完：\(visit.clipPath)"
            return
        }
        selectedRecordingID = recording.id
        pendingSeekTime = recording.isEvent ? 0 : max(0, (visit.date?.timeIntervalSince(recording.date) ?? 0))
        pendingPlaybackID = UUID()
        section = .recordings
    }

    func recordingURL(for visit: Visit) -> URL {
        RoostDataLoader.recordingURL(for: visit.clipPath, directory: dataDirectory)
    }
}

enum RoostSelfCheck {
    static func run(_ directory: URL) async -> Int32 {
        do {
            let snapshot = try await RoostDataLoader().load(directory: directory)
            let species = Set(snapshot.visits.compactMap(\.confirmedSpecies))
            print("Roost self-check: \(snapshot.recordings.count) recordings, \(snapshot.visits.count) visits, \(snapshot.summaries.count) daily summaries")
            print("Confirmed species: \(species.sorted().joined(separator: ", "))")
            let reviewCandidates = Set(snapshot.visits.filter { $0.status == "needs_review" }.map(\.speciesName))
            print("Review candidates: \(reviewCandidates.sorted().joined(separator: ", "))")
            let store = await MainActor.run { RoostStore(dataDirectory: directory) }
            print("Data directory: \(directory.path)")
            if let analysis = snapshot.hamsterAnalysis {
                print("Hamster analysis: \(analysis.source), appearances=\(analysis.totalAppearances), insufficient_data=\(analysis.insufficientData)")
            }
            for visit in snapshot.visits {
                let url = await MainActor.run { store.recordingURL(for: visit) }
                let exists = FileManager.default.fileExists(atPath: url.path)
                let indexed = snapshot.recordings.contains { $0.url.path == url.path }
                print("Visit link: \(url.path), exists=\(exists), indexed=\(indexed)")
            }
            for recording in snapshot.recordings {
                print("\(recording.url.lastPathComponent): \(recording.isPlayable ? "playable" : "not final"), audio=\(recording.hasAudio)")
            }
            return 0
        } catch {
            FileHandle.standardError.write("Roost self-check failed: \(error.localizedDescription)\n".data(using: .utf8)!)
            return 1
        }
    }
}
