import SwiftUI

struct AnalysisView: View {
    @EnvironmentObject private var client: APIClient
    @ObservedObject var store: SnapshotStore

    var body: some View {
        NavigationStack {
            SnapshotStateView(store: store) { snapshot in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 22, pinnedViews: []) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("每一次到访，都算数。")
                                .font(.title2.bold())
                            Text("数据来自 Mac 中的真实记录；鸟种统计包含待复核候选。")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }

                        HStack(spacing: 12) {
                            MetricView(value: "\(snapshot.stats.visitCount)", label: "到访次数", symbol: "bird")
                            MetricView(value: "\(snapshot.stats.candidateSpeciesCount)", label: "候选鸟种", symbol: "sparkles")
                            MetricView(value: durationText(snapshot.stats.totalDurationSeconds), label: "累计停留", symbol: "clock", smallValue: true)
                        }

                        if snapshot.stats.visitCount == 0 {
                            RoostEmptyView(title: "等待第一次到访", message: "还没有可统计的真实到访。先让摄像头继续观察，不用模拟数据填充图表。", symbol: "chart.bar")
                        } else {
                            DetailSection(title: "候选鸟种分布") {
                                DistributionBars(counts: snapshot.stats.speciesCounts, color: RoostTheme.sage)
                                Text("统计用于观察规律，不等同于人工确认鸟种。")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            DetailSection(title: "行为分布") {
                                DistributionBars(counts: snapshot.stats.behaviorCounts.mapKeys(behaviorName), color: RoostTheme.orange)
                            }
                        }

                        VStack(alignment: .leading, spacing: 14) {
                            Text("每日归纳")
                                .font(.title3.bold())
                            if snapshot.summaries.isEmpty {
                                Text("积累足够的真实到访后，每日归纳会显示在这里。")
                                    .font(.subheadline)
                                    .foregroundStyle(.secondary)
                                    .padding(18)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(RoostTheme.card, in: RoundedRectangle(cornerRadius: 18))
                            } else {
                                ForEach(snapshot.summaries) { summary in
                                    SummaryCard(summary: summary)
                                }
                            }
                        }
                    }
                    .padding(20)
                }
                .refreshable { await store.load(client) }
            }
            .background(RoostTheme.background)
            .navigationTitle("观察报告")
        }
    }
}

private struct MetricView: View {
    let value: String
    let label: String
    let symbol: String
    var smallValue = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Image(systemName: symbol)
                .font(.subheadline)
                .foregroundStyle(RoostTheme.sage)
            Text(value)
                .font(smallValue ? .headline : .title.bold())
                .minimumScaleFactor(0.75)
                .lineLimit(1)
            Text(label)
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(RoostTheme.card, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }
}

private struct DistributionBars: View {
    let counts: [String: Int]
    let color: Color

    var body: some View {
        let entries = counts.sorted { lhs, rhs in
            lhs.value == rhs.value ? lhs.key < rhs.key : lhs.value > rhs.value
        }
        let maximum = counts.values.max() ?? 1
        VStack(spacing: 14) {
            ForEach(entries, id: \.key) { name, count in
                VStack(alignment: .leading, spacing: 6) {
                    HStack {
                        Text(name).font(.subheadline)
                        Spacer()
                        Text("\(count) 次")
                            .font(.caption.weight(.medium))
                            .foregroundStyle(.secondary)
                    }
                    GeometryReader { geometry in
                        ZStack(alignment: .leading) {
                            Capsule().fill(color.opacity(0.13))
                            Capsule()
                                .fill(color)
                                .frame(width: geometry.size.width * CGFloat(count) / CGFloat(maximum))
                        }
                    }
                    .frame(height: 7)
                    .accessibilityLabel("\(name)，\(count) 次")
                }
            }
        }
    }
}

private struct SummaryCard: View {
    let summary: DailySummary

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(summary.summaryDate, systemImage: "calendar")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(RoostTheme.sage)
            Text(summary.content)
                .font(.body)
                .lineSpacing(4)
                .fixedSize(horizontal: false, vertical: true)
            Text(summary.model)
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(18)
        .background(RoostTheme.card, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}

private extension Dictionary where Value: Numeric {
    func mapKeys<T>(_ transform: (Key) -> T) -> [T: Value] {
        reduce(into: [:]) { result, pair in
            result[transform(pair.key), default: 0] += pair.value
        }
    }
}
