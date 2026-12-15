import SwiftUI

struct VisitsView: View {
    @EnvironmentObject private var store: RoostStore
    @State private var search = ""
    private var filtered: [Visit] {
        store.visits.filter { search.isEmpty || $0.speciesName.localizedCaseInsensitiveContains(search) || $0.behaviorName.contains(search) }
    }

    var body: some View {
        HSplitView {
            VStack(spacing: 0) {
                TextField("搜索鸟种或行为", text: $search).textFieldStyle(.roundedBorder).padding(12)
                List(filtered, selection: $store.selectedVisitID) { visit in
                    VStack(alignment: .leading, spacing: 5) {
                        HStack { Text(visit.speciesName).font(.headline); Spacer(); Text(visit.behaviorName).font(.caption) }
                        Text(visit.date.map { RoostDates.time.string(from: $0) } ?? visit.endedAt).font(.caption).foregroundStyle(.secondary)
                        Text("停留 \(durationText(visit.duration))").font(.caption)
                    }.padding(.vertical, 4).tag(visit.id)
                }
                .overlay { if filtered.isEmpty { EmptyState(title: "还没有行为记录", detail: "MiniCPM-V 确认到访后，这里会列出鸟种、行为与证据。") } }
            }.frame(minWidth: 280, idealWidth: 340, maxWidth: 400)
            ScrollView {
                if let visit = store.selectedVisit {
                    VStack(alignment: .leading, spacing: 20) {
                        HStack(alignment: .top) {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(visit.speciesName).font(.largeTitle.bold())
                                if let latin = visit.latin, !latin.isEmpty { Text(latin).italic().foregroundStyle(.secondary) }
                            }
                            Spacer()
                            Text(visit.status == "needs_review" ? "待复核" : "已分析")
                                .padding(.horizontal, 10).padding(.vertical, 5)
                                .background(.orange.opacity(0.16), in: Capsule())
                        }
                        Button("播放这段录像") { store.play(visit) }.buttonStyle(.borderedProminent)
                        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 12) {
                            DetailCard(title: "行为", value: visit.behaviorName)
                            DetailCard(title: "停留时长", value: durationText(visit.duration))
                            DetailCard(title: "到达", value: RoostDates.date(visit.startedAt).map { RoostDates.time.string(from: $0) } ?? visit.startedAt)
                            DetailCard(title: "离开", value: visit.date.map { RoostDates.time.string(from: $0) } ?? visit.endedAt)
                        }
                        DetailSection(title: "食量", text: visit.foodGrams.map { "AI 估计 \($0) 克，非称重结果" } ?? "未测量；没有可靠的克数。")
                        if let basis = visit.estimateBasis, !basis.isEmpty { DetailSection(title: "估计依据", text: basis) }
                        DetailSection(title: "模型证据", text: readableEvidence(visit.evidence))
                        DetailSection(title: "不确定性", text: visit.uncertainty?.isEmpty == false ? visit.uncertainty! : "模型未额外说明；仍建议结合录像复核鸟种。")
                        DetailSection(title: "分析模型", text: "\(visit.model ?? "未记录")\(visit.modelLatency.map { " · \(String(format: "%.2f", $0)) 秒" } ?? "")")
                    }.padding(26)
                } else { EmptyState(title: "选择一次到访", detail: "查看行为证据、不确定性，并跳转到对应录像。") }
            }.frame(minWidth: 420)
        }
    }
}

struct DetailCard: View {
    let title: String
    let value: String
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.callout).textSelection(.enabled)
        }.frame(maxWidth: .infinity, alignment: .leading).padding(12).background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
    }
}

struct DetailSection: View {
    let title: String
    let text: String
    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(title).font(.headline)
            Text(text).font(.body).foregroundStyle(.secondary).textSelection(.enabled)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}

func readableEvidence(_ raw: String?) -> String {
    guard let raw, let data = raw.data(using: .utf8),
          let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return raw ?? "没有额外证据。" }
    if let structured = object["structured"] as? [String: Any], let evidence = structured["evidence"] as? String { return evidence }
    if let evidence = object["evidence"] as? String { return evidence }
    if let segments = object["segments"] as? [[String: Any]] {
        var seen = Set<String>()
        let evidence = segments.flatMap { segment -> [String] in
            var values = (segment["evidence"] as? String).map { [$0] } ?? []
            if let birds = segment["birds"] as? [[String: Any]] {
                values.append(contentsOf: birds.compactMap { $0["evidence"] as? String })
            }
            return values.filter { !$0.isEmpty && seen.insert($0).inserted }
        }
        if !evidence.isEmpty { return evidence.joined(separator: "\n") }
    }
    if let choices = object["choices"] as? [[String: Any]],
       let message = choices.first?["message"] as? [String: Any],
       let content = message["content"] as? String { return readableEvidence(content) }
    if let content = object["content"] as? String { return readableEvidence(content) }
    return raw
}
