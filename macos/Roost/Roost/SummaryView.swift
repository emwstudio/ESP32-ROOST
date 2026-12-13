import SwiftUI

struct SummaryView: View {
    @EnvironmentObject private var store: RoostStore
    private var species: [(String, Int)] {
        Dictionary(grouping: store.visits, by: \.speciesName).map { ($0.key, $0.value.count) }.sorted { $0.1 > $1.1 }
    }
    private var behaviors: [(String, Int)] {
        Dictionary(grouping: store.visits, by: \.behaviorName).map { ($0.key, $0.value.count) }.sorted { $0.1 > $1.1 }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 26) {
                VStack(alignment: .leading, spacing: 5) {
                    Text("阳台鸟类观察").font(.largeTitle.bold())
                    Text("来自 MiniCPM-V 的到访分析；鸟种与食量请结合录像复核。").foregroundStyle(.secondary)
                }
                if let error = store.error { ErrorBanner(message: error) }
                LazyVGrid(columns: Array(repeating: GridItem(.flexible()), count: 3), spacing: 14) {
                    MetricCard(title: "到访记录", value: "\(store.visits.count)", detail: "已完成分析的事件")
                    MetricCard(title: "已确认鸟种", value: "\(Set(store.visits.compactMap(\.confirmedSpecies)).count)", detail: "不含待确认鸟种")
                    MetricCard(title: "累计停留", value: durationText(store.visits.reduce(0) { $0 + $1.duration }), detail: "按事件起止时间统计")
                }
                HStack(alignment: .top, spacing: 28) {
                    DistributionView(title: "鸟种分布", values: species)
                    DistributionView(title: "行为统计", values: behaviors)
                }
                VStack(alignment: .leading, spacing: 14) {
                    Text("每日归纳").font(.title2.bold())
                    if store.summaries.isEmpty {
                        Text("还没有日报。服务会在每天晚间整理已有记录；当前页统计均直接来自本地数据库。").foregroundStyle(.secondary)
                    }
                    ForEach(store.summaries) { summary in
                        VStack(alignment: .leading, spacing: 9) {
                            HStack { Text(summary.date).font(.headline); Spacer(); Text(summary.model).font(.caption).foregroundStyle(.secondary) }
                            Text(.init(summary.content)).textSelection(.enabled)
                        }.padding(18).frame(maxWidth: .infinity, alignment: .leading).background(.quaternary.opacity(0.35), in: RoundedRectangle(cornerRadius: 10))
                    }
                }
            }.padding(30)
        }
    }
}

struct MetricCard: View {
    let title: String
    let value: String
    let detail: String
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.callout).foregroundStyle(.secondary)
            Text(value).font(.system(size: 28, weight: .bold))
            Text(detail).font(.caption).foregroundStyle(.secondary)
        }.frame(maxWidth: .infinity, alignment: .leading).padding(18).background(.green.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
    }
}

struct DistributionView: View {
    let title: String
    let values: [(String, Int)]
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(title).font(.title2.bold())
            if values.isEmpty { Text("暂无数据").foregroundStyle(.secondary) }
            ForEach(values, id: \.0) { name, count in
                VStack(alignment: .leading, spacing: 5) {
                    HStack { Text(name); Spacer(); Text("\(count) 次").foregroundStyle(.secondary) }
                    GeometryReader { geometry in
                        RoundedRectangle(cornerRadius: 3).fill(.green)
                            .frame(width: geometry.size.width * CGFloat(count) / CGFloat(max(values.first?.1 ?? 1, 1)), height: 7)
                    }.frame(height: 7)
                }
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}
