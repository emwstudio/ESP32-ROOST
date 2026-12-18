import SwiftUI

struct HamsterAnalysisView: View {
    @ObservedObject var store: SnapshotStore

    var body: some View {
        NavigationStack {
            SnapshotStateView(store: store) { snapshot in
                if let analysis = snapshot.hamsterAnalysis {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 16) {
                            HStack(alignment: .top, spacing: 12) {
                                VStack(alignment: .leading, spacing: 6) {
                                    Text("仓鼠活动分析").font(.largeTitle.bold())
                                    Text(analysis.source == "demo" ? "拍摄用示例，不用于真实抓捕决策" : "只根据有证据的活动记录归纳")
                                        .font(.subheadline)
                                        .foregroundStyle(.secondary)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                Spacer(minLength: 0)
                                Text(analysis.sourceLabel)
                                    .font(.caption.weight(.semibold))
                                    .padding(.horizontal, 9).padding(.vertical, 6)
                                    .background(analysis.source == "demo" ? RoostTheme.orange.opacity(0.14) : RoostTheme.paleSage, in: Capsule())
                                    .foregroundStyle(analysis.source == "demo" ? RoostTheme.orange : RoostTheme.sage)
                            }

                            HStack(spacing: 10) {
                                Label("最近出现", systemImage: "clock")
                                Spacer()
                                Text(analysis.lastSeenAt.map(RoostDates.display) ?? "尚无记录")
                            }
                            .font(.caption.weight(.medium))
                            .foregroundStyle(.secondary)

                            HStack(spacing: 12) {
                                AnalysisMetric(value: "\(analysis.totalAppearances)", title: "有效出现", icon: "eye.fill")
                                AnalysisMetric(value: analysis.insufficientData ? "待积累" : "\(analysis.primaryPath?.count ?? 0)", title: "主要路径", icon: "arrow.triangle.turn.up.right.diamond.fill")
                            }

                            AnalysisCard(title: "活动路径", icon: "point.topleft.down.curvepath.point.bottomright.up") {
                                if analysis.paths.isEmpty {
                                    AnalysisEmpty(text: analysis.insufficientData ? "样本不足，暂不判断常用路径" : "还缺少可见的移动路径")
                                } else {
                                    ForEach(analysis.paths) { path in
                                        HStack(alignment: .top, spacing: 10) {
                                            Text(path.zones.joined(separator: " → "))
                                                .font(.subheadline.weight(.medium))
                                                .fixedSize(horizontal: false, vertical: true)
                                            Spacer(minLength: 4)
                                            Text("\(path.count)次")
                                                .font(.subheadline.weight(.semibold))
                                                .foregroundStyle(RoostTheme.sage)
                                        }
                                    }
                                }
                            }

                            AnalysisCard(title: "活跃时段", icon: "clock.fill") {
                                if analysis.activeHours.isEmpty {
                                    AnalysisEmpty(text: "尚无分时段记录")
                                } else {
                                    ScrollView(.horizontal, showsIndicators: false) {
                                        HStack(alignment: .bottom, spacing: 16) {
                                            ForEach(analysis.activeHours) { item in
                                                let maximum = max(1, analysis.activeHours.map(\.count).max() ?? 1)
                                                VStack(spacing: 6) {
                                                    Text("\(item.count)次").font(.caption2)
                                                    RoundedRectangle(cornerRadius: 4)
                                                        .fill(RoostTheme.sage)
                                                        .frame(width: 28, height: max(8, CGFloat(item.count) / CGFloat(maximum) * 68))
                                                    Text("\(item.hour):00").font(.caption2).foregroundStyle(.secondary)
                                                }
                                                .frame(minWidth: 38)
                                            }
                                        }
                                        .frame(maxWidth: .infinity, alignment: .center)
                                    }
                                }
                            }

                            AnalysisCard(title: "区域与停留", icon: "mappin.and.ellipse") {
                                if analysis.zones.isEmpty {
                                    AnalysisEmpty(text: "位置仍待确认")
                                } else {
                                    ForEach(analysis.zones) { zone in
                                        HStack(alignment: .top, spacing: 10) {
                                            VStack(alignment: .leading, spacing: 4) {
                                                Text(zone.name).font(.subheadline.weight(.medium))
                                                Text(zone.role).font(.caption).foregroundStyle(.secondary)
                                            }
                                            .fixedSize(horizontal: false, vertical: true)
                                            Spacer(minLength: 4)
                                            Text(zone.seconds > 0 ? "\(zone.visits)次 · \(durationText(zone.seconds))" : "\(zone.visits)次 · 时长待确认")
                                                .font(.caption).foregroundStyle(.secondary)
                                                .multilineTextAlignment(.trailing)
                                        }
                                    }
                                }
                            }

                            AnalysisCard(title: "活捉布置建议", icon: "scope") {
                                ForEach(analysis.recommendations) { advice in
                                    VStack(alignment: .leading, spacing: 7) {
                                        Text(advice.title).font(.subheadline.weight(.semibold))
                                        if !advice.zone.isEmpty {
                                            Text(advice.zone).font(.caption.weight(.medium)).foregroundStyle(RoostTheme.sage)
                                                .fixedSize(horizontal: false, vertical: true)
                                        }
                                        Text(advice.detail).font(.caption).foregroundStyle(.secondary)
                                            .fixedSize(horizontal: false, vertical: true)
                                    }
                                }
                            }

                            if !analysis.summary.isEmpty {
                                Text(analysis.summary).font(.footnote).foregroundStyle(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            Text(analysis.dataNote)
                                .font(.caption.weight(.medium))
                                .foregroundStyle(analysis.source == "demo" ? RoostTheme.orange : .secondary)
                                .fixedSize(horizontal: false, vertical: true)
                            if !analysis.model.isEmpty {
                                Text("\(analysis.source == "demo" ? "归纳模型" : "观察模型")：\(analysis.model)")
                                    .font(.caption2).foregroundStyle(.tertiary)
                                    .textSelection(.enabled)
                            }
                        }
                        .padding(20)
                    }
                    .refreshable { await store.load(client) }
                } else {
                    RoostEmptyView(title: "等待仓鼠活动记录", message: "有证据的活动会在这里形成区域、时间和路径分析。演示数据会单独标记。", symbol: "pawprint")
                }
            }
            .background(RoostTheme.background)
            .navigationTitle("活动分析")
            .navigationBarTitleDisplayMode(.inline)
        }
    }

    @EnvironmentObject private var client: APIClient
}

private struct AnalysisMetric: View {
    let value: String
    let title: String
    let icon: String

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: icon).foregroundStyle(RoostTheme.sage)
            VStack(alignment: .leading, spacing: 3) {
                Text(value).font(.title2.bold()).monospacedDigit()
                Text(title).font(.caption).foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(RoostTheme.card, in: RoundedRectangle(cornerRadius: 16))
    }
}

private struct AnalysisCard<Content: View>: View {
    let title: String
    let icon: String
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 13) {
            Label(title, systemImage: icon).font(.headline).foregroundStyle(RoostTheme.sage)
            content
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .background(RoostTheme.card, in: RoundedRectangle(cornerRadius: 18))
    }
}

private struct AnalysisEmpty: View {
    let text: String
    var body: some View {
        Text(text).font(.caption).foregroundStyle(.secondary)
    }
}
