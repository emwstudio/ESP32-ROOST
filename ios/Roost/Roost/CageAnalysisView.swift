import SwiftUI

struct CageAnalysisView: View {
    @EnvironmentObject private var client: APIClient
    @ObservedObject var store: SnapshotStore

    var body: some View {
        NavigationStack {
            SnapshotStateView(store: store) { snapshot in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 22) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("小白和小黑的日常。")
                                .font(.title2.bold())
                            Text("只统计实际可见的饮水和进食事件，不估算摄入量，也不做健康诊断。")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        HStack(spacing: 12) {
                            MetricView(value: "\(snapshot.cageToday.reduce(0) { $0 + $1.drinking })", label: "今日饮水", symbol: "drop.fill")
                            MetricView(value: "\(snapshot.cageToday.reduce(0) { $0 + $1.eating })", label: "今日进食", symbol: "fork.knife")
                            MetricView(value: "\(snapshot.cageToday.reduce(0) { $0 + $1.total })", label: "今日动态", symbol: "film")
                        }
                        if snapshot.cageToday.allSatisfy({ $0.total == 0 }) {
                            RoostEmptyView(title: "等待第一条行为记录", message: "摄像头会继续观察。看清饮水或啄食小米后，真实次数和复核录像才会显示。", symbol: "chart.bar")
                        }
                        HStack(alignment: .top, spacing: 12) {
                            ForEach(snapshot.cageSubjects) { subject in
                                CageStatusCard(subject: subject)
                            }
                        }
                        ForEach(snapshot.cageToday) { day in
                            let name = snapshot.cageSubjects.first { $0.id == day.subjectId }?.displayName ?? day.subjectId
                            DetailSection(title: "\(name) · 今日行为时刻") {
                                HourlyActivityChart(hours: day.hours, name: name)
                            }
                        }
                        ForEach(snapshot.cageSubjects) { subject in
                            DetailSection(title: "\(subject.displayName) · 今日与累计") {
                                DistributionBars(counts: ["饮水": subject.todayCounts.drinking, "进食": subject.todayCounts.eating], color: RoostTheme.sage)
                                Text("累计饮水 \(subject.totalCounts.drinking) 次 · 累计进食 \(subject.totalCounts.eating) 次")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                        VStack(alignment: .leading, spacing: 14) {
                            Text("每日归纳")
                                .font(.title3.bold())
                            if snapshot.summaries.isEmpty {
                                Text("积累真实行为后，MiniCPM5 的每日归纳会显示在这里。没有数据时不会推断身体状况。")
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

private struct HourlyActivityChart: View {
    let hours: [HourlyCount]
    let name: String

    var body: some View {
        VStack(spacing: 8) {
            HStack(alignment: .bottom, spacing: 3) {
                ForEach(hours) { item in
                    RoundedRectangle(cornerRadius: 3)
                        .fill(item.count == 0 ? Color.secondary.opacity(0.13) : RoostTheme.sage)
                        .frame(maxWidth: .infinity)
                        .frame(height: max(3, CGFloat(item.count) / CGFloat(max(1, hours.map(\.count).max() ?? 1)) * 92))
                        .accessibilityLabel("\(item.hour) 时，\(item.count) 次")
                }
            }
            .frame(height: 96, alignment: .bottom)
            HStack {
                Text("0时")
                Spacer()
                Text("6时")
                Spacer()
                Text("12时")
                Spacer()
                Text("18时")
                Spacer()
                Text("24时")
            }
            .font(.caption2)
            .foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("\(name) 今日各小时饮水与进食事件")
    }
}
