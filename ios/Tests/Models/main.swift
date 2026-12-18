import Foundation

private func require(_ condition: @autoclosure () -> Bool, _ message: String) {
    guard condition() else {
        FileHandle.standardError.write(Data("FAIL: \(message)\n".utf8))
        exit(1)
    }
}

@main
struct ModelChecks {
    static func main() throws {
        let cage = #"""
        {
          "scene": "cage",
          "visits": [{
            "id": "event-1", "clip_path": "live/event-1.mp4",
            "started_at": "2026-12-15T08:00:00+00:00", "ended_at": "2026-12-15T08:00:08+00:00",
            "duration_seconds": 8.0, "species_zh": "白文鸟（或白色珍珠鸟）", "species_latin": null,
            "behavior": "drinking", "uncertainty": "细节不足", "estimated_food_g": null,
            "food_amount_level": "unknown", "estimate_basis": "不估算摄入量", "status": "needs_review",
            "created_at": "2026-12-15T08:00:10+00:00", "model": "MiniCPM-V", "latency_seconds": 1.2,
            "evidence": "喙接触水", "recording_url": null,
            "subject_ids": ["xiaobai"], "subject_names": ["小白"],
            "subject_behaviors": [{"subject_id":"xiaobai","display_name":"小白","behaviors":["drinking","eating"]}]
          }],
          "summaries": [],
          "stats": {"visit_count": 1, "candidate_species_count": 1, "total_duration_seconds": 8.0, "behavior_counts": {}, "species_counts": {}},
          "cage_subjects": [
            {"id":"xiaobai","display_name":"小白","color":"white","species_zh":"白文鸟（或白色珍珠鸟）","species_latin":null,"species_confidence":"low","species_evidence":"模糊白鸟","updated_at":"2026-12-15T08:00:00+00:00","last_seen_at":"2026-12-15T08:00:00+00:00","last_behavior":"drinking,eating","last_evidence":"饮水和啄食","last_uncertainty":"遮挡","today_counts":{"drinking":1,"eating":1},"total_counts":{"drinking":500,"eating":1}},
            {"id":"xiaohei","display_name":"小黑","color":"black","species_zh":null,"species_latin":null,"species_confidence":"unknown","species_evidence":null,"updated_at":null,"last_seen_at":null,"last_behavior":null,"last_evidence":null,"last_uncertainty":null,"today_counts":{"drinking":0,"eating":0},"total_counts":{"drinking":499,"eating":0}}
          ],
          "achievements": [
            {"id":"xiaobai-drinking-500","subject_id":"xiaobai","behavior":"drinking","threshold":500,"count":500,"unlocked_at":"2026-12-15T08:00:08+00:00","source_event_id":"event-1"},
            {"id":"xiaohei-drinking-500","subject_id":"xiaohei","behavior":"drinking","threshold":500,"count":499,"unlocked_at":null,"source_event_id":null}
          ],
          "cage_today": [{"subject_id":"xiaobai","drinking":1,"eating":1,"hours":[{"hour":16,"count":2}]}]
        }
        """#
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let snapshot = try decoder.decode(Snapshot.self, from: Data(cage.utf8))
        require(snapshot.scene == "cage", "cage scene must decode")
        require(snapshot.cageSubjects.map(\.displayName) == ["小白", "小黑"], "both named birds must decode")
        require(snapshot.cageSubjects[0].speciesConfidence == "low", "species confidence must not be upgraded")
        require(snapshot.cageSubjects[0].totalCounts.drinking == 500, "real cumulative counts must decode")
        require(snapshot.cageSubjects[1].lastSeenAt == nil, "an unconfirmed bird must not gain a seen timestamp")
        require(snapshot.achievements[0].isUnlocked, "500 real events must unlock the milestone")
        require(!snapshot.achievements[1].isUnlocked, "499 events cannot unlock the 500 milestone")
        require(snapshot.achievements[1].progress == 0.998, "locked progress must use real counts")
        require(snapshot.visits[0].recordingUrl == nil, "a missing video cannot become a playable URL")
        require(snapshot.visits[0].behaviorName == "小白·饮水、进食", "each subject's complete behavior set must be shown")
        require(behaviorName("drinking,eating") == "饮水、进食", "simultaneous behaviors must not be discarded")
        require(snapshot.cageToday[0].hours[0].count == 2, "hourly behavior data must decode")
        require(distributionMaximum(["饮水": 0, "进食": 0]) == 1, "empty bars must not divide by zero")
        require(distributionMaximum(["饮水": 3, "进食": 1]) == 3, "nonempty bars must retain their maximum")

        let legacy = #"""
        {"visits":[],"summaries":[],"stats":{"visit_count":0,"candidate_species_count":0,"total_duration_seconds":0,"behavior_counts":{},"species_counts":{}}}
        """#
        let oldSnapshot = try decoder.decode(Snapshot.self, from: Data(legacy.utf8))
        require(oldSnapshot.scene == "balcony", "an old Hub must retain its balcony default")
        require(oldSnapshot.cageSubjects.isEmpty && oldSnapshot.achievements.isEmpty && oldSnapshot.cageToday.isEmpty, "missing cage fields must be safe empty values")
        require(RoostDates.relative(nil) == "等待清晰画面", "an unseen bird cannot be presented as healthy or absent")
        let now = RoostDates.date("2026-12-15T13:00:00Z")!
        require(RoostDates.relative("2026-12-15T12:55:00Z", now: now) == "5 分钟前", "recent visibility must be derived from its timestamp")

        let hamster = #"""
        {"scene":"hamster","visits":[{
          "id":"hamster-1","clip_path":"live/hamster-1.mp4",
          "started_at":"2026-12-15T08:00:00+00:00","ended_at":"2026-12-15T08:00:08+00:00",
          "duration_seconds":8.0,"species_zh":"仓鼠","species_latin":null,
          "behavior":"other","uncertainty":null,"estimated_food_g":null,
          "food_amount_level":"unknown","estimate_basis":"不估计摄入量","status":"analyzed",
          "created_at":"2026-12-15T08:00:10+00:00","model":"MiniCPM-V","latency_seconds":1.2,
          "evidence":"仓鼠前爪攀在绿色容器边缘","location":"绿色容器边缘","activity":"climbing",
          "recording_url":null,"subject_ids":null,"subject_names":null,"subject_behaviors":null
        }],"summaries":[],"stats":{"visit_count":1,"candidate_species_count":1,"total_duration_seconds":8.0,"behavior_counts":{},"species_counts":{}}}
        """#
        let hamsterSnapshot = try decoder.decode(Snapshot.self, from: Data(hamster.utf8))
        let hamsterVisit = hamsterSnapshot.visits[0]
        require(hamsterVisit.speciesName == "仓鼠", "a hamster must not become an unknown bird")
        require(hamsterVisit.subjectNames == nil, "hamster must not have bird subjects")
        require(hamsterVisit.hamsterLocationName == "绿色容器边缘", "hamster location must survive decoding")
        require(hamsterVisit.hamsterActivityName == "攀爬", "hamster activity must use activity semantics")
        let analysisJSON = #"""
        {"source":"demo","model":"MiniCPM5-15B-A2.5B","summary":"演示归纳","data_note":"演示数据，不用于真实抓捕决策",
          "total_appearances":18,"last_seen_at":"2026-12-17T23:48:00+08:00",
          "active_hours":[{"hour":22,"count":12}],
          "zones":[{"name":"绿色容器边缘","visits":14,"seconds":82.0,"role":"活动通道"}],
          "paths":[{"zones":["红色包装袋旁","绿色容器边缘","绿色容器内部"],"count":12,"last_seen_at":"2026-12-17T23:48:00+08:00"}],
          "recommendations":[{"title":"沿主要通道布置活捉笼","detail":"演示建议","zone":"红色包装袋旁 → 绿色容器边缘"}],
          "insufficient_data":false}
        """#
        let demo = try decoder.decode(HamsterAnalysis.self, from: Data(analysisJSON.utf8))
        require(demo.source == "demo", "demo source must remain explicit")
        require(demo.totalAppearances == 18, "demo appearance count must decode")
        require(demo.primaryPath?.count == 12, "primary path count must decode")
        require(demo.zones[0].name == "绿色容器边缘", "activity zone must decode")
        require(demo.sourceLabel == "演示数据", "demo must be labeled in the UI")
        require(oldSnapshot.hamsterAnalysis == nil, "old Hub without analysis must be nil")
        for invalid in ["null", "{}", "[]", "\"unexpected\"", "{\"source\":\"demo\",\"zones\":[]}"] {
            let fragment = #"{"visits":[],"summaries":[],"stats":{"visit_count":0,"candidate_species_count":0,"total_duration_seconds":0,"behavior_counts":{},"species_counts":{}},"hamster_analysis":"VALUE"}"#
                .replacingOccurrences(of: "\"VALUE\"", with: invalid)
            let decoded = try decoder.decode(Snapshot.self, from: Data(fragment.utf8))
            require(decoded.hamsterAnalysis == nil, "invalid optional analysis must not invalidate the rest of the snapshot: \(invalid)")
            require(decoded.visits.isEmpty && decoded.stats.visitCount == 0, "valid snapshot content must survive invalid optional analysis")
        }
        print("Cage and legacy snapshot models: all checks passed")
    }
}
