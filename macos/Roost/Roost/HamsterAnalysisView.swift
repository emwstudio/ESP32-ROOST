import SwiftUI

struct HamsterAnalysisView: View {
    @EnvironmentObject private var store: RoostStore

    var body: some View {
        if let analysis = store.hamsterAnalysis {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    HStack(alignment: .top, spacing: 14) {
                        Image(systemName: "pawprint.circle.fill").font(.system(size: 42)).foregroundStyle(.green)
                        VStack(alignment: .leading, spacing: 5) {
                            Text("仓鼠活动分析").font(.largeTitle.bold())
                            Text(analysis.source == "demo" ? "拍摄用示例，不用于真实抓捕决策" : "只根据有证据的活动记录归纳")
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        Text(analysis.sourceLabel)
                            .font(.callout.weight(.semibold))
                            .padding(.horizontal, 10).padding(.vertical, 6)
                            .background(analysis.source == "demo" ? Color.orange.opacity(0.14) : Color.green.opacity(0.12), in: Capsule())
                            .foregroundStyle(analysis.source == "demo" ? .orange : .green)
                    }

                    HStack(spacing: 12) {
                        AnalysisMetric(title: "有效出现", value: "\(analysis.totalAppearances)", icon: "eye.fill")
                        AnalysisMetric(title: "主要路径", value: analysis.insufficientData ? "待积累" : "\(analysis.primaryPath?.count ?? 0)", icon: "arrow.triangle.turn.up.right.diamond.fill")
                        AnalysisMetric(title: "最近出现", value: analysis.lastSeenAt.flatMap(RoostDates.date).map(RoostDates.time.string) ?? "尚无记录", icon: "clock.fill")
                    }

                    HStack(alignment: .top, spacing: 16) {
                        AnalysisCard(title: "活动路径", icon: "point.topleft.down.curvepath.point.bottomright.up") {
                            if analysis.paths.isEmpty {
                                AnalysisEmpty(text: analysis.insufficientData ? "样本不足，暂不判断常用路径" : "还缺少可见的移动路径")
                            } else {
                                ForEach(analysis.paths) { path in
                                    HStack(alignment: .top, spacing: 12) {
                                        Text(path.zones.joined(separator: " → "))
                                            .font(.callout.weight(.medium))
                                            .fixedSize(horizontal: false, vertical: true)
                                        Spacer(minLength: 8)
                                        Text("\(path.count)次").font(.callout.weight(.semibold)).foregroundStyle(.green)
                                    }
                                }
                            }
                        }
                        .frame(maxWidth: .infinity)

                        AnalysisCard(title: "区域与停留", icon: "mappin.and.ellipse") {
                            if analysis.zones.isEmpty {
                                AnalysisEmpty(text: "位置仍待确认")
                            } else {
                                ForEach(analysis.zones) { zone in
                                    VStack(alignment: .leading, spacing: 4) {
                                        Text(zone.name).font(.callout.weight(.medium))
                                        Text("\(zone.role) · \(zone.visits)次 · \(zone.seconds > 0 ? durationText(zone.seconds) : "时长待确认")")
                                            .font(.caption).foregroundStyle(.secondary)
                                            .fixedSize(horizontal: false, vertical: true)
                                    }
                                }
                            }
                        }
                        .frame(maxWidth: .infinity)
                    }

                    AnalysisCard(title: "活跃时段", icon: "clock.fill") {
                        if analysis.activeHours.isEmpty {
                            AnalysisEmpty(text: "尚无分时段记录")
                        } else {
                            ScrollView(.horizontal, showsIndicators: false) {
                                HStack(alignment: .bottom, spacing: 24) {
                                    ForEach(analysis.activeHours) { item in
                                        let maximum = max(1, analysis.activeHours.map(\.count).max() ?? 1)
                                        VStack(spacing: 6) {
                                            Text("\(item.count)次").font(.caption)
                                            RoundedRectangle(cornerRadius: 4)
                                                .fill(.green)
                                                .frame(width: 34, height: max(8, CGFloat(item.count) / CGFloat(maximum) * 76))
                                            Text("\(item.hour):00").font(.caption).foregroundStyle(.secondary)
                                        }
                                    }
                                }
                                .frame(maxWidth: .infinity, alignment: .center)
                            }
                        }
                    }

                    AnalysisCard(title: "活捉布置建议", icon: "scope") {
                        ForEach(analysis.recommendations) { advice in
                            VStack(alignment: .leading, spacing: 7) {
                                Text(advice.title).font(.callout.weight(.semibold))
                                if !advice.zone.isEmpty {
                                    Text(advice.zone).font(.caption.weight(.medium)).foregroundStyle(.green)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                Text(advice.detail).font(.callout).foregroundStyle(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }

                    if !analysis.summary.isEmpty {
                        Text(analysis.summary).font(.callout).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Text(analysis.dataNote)
                        .font(.callout.weight(.medium))
                        .foregroundStyle(analysis.source == "demo" ? .orange : .secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    if !analysis.model.isEmpty {
                        Text("\(analysis.source == "demo" ? "归纳模型" : "观察模型")：\(analysis.model)").font(.caption).foregroundStyle(.tertiary)
                            .textSelection(.enabled)
                    }
                }
                .padding(28).frame(maxWidth: 1060)
            }
        } else {
            EmptyState(title: "等待仓鼠活动记录", detail: "有证据的活动会在这里形成区域、时间和路径分析。演示数据会单独标记。")
        }
    }
}

private struct AnalysisMetric: View {
    let title: String
    let value: String
    let icon: String

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: icon).font(.title3).foregroundStyle(.green)
            VStack(alignment: .leading, spacing: 4) {
                Text(value).font(.title3.bold()).lineLimit(2).minimumScaleFactor(0.7)
                Text(title).font(.caption).foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .background(.quaternary.opacity(0.25), in: RoundedRectangle(cornerRadius: 14))
    }
}

private struct AnalysisCard<Content: View>: View {
    let title: String
    let icon: String
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label(title, systemImage: icon).font(.headline).foregroundStyle(.green)
            content
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(18)
        .background(.quaternary.opacity(0.22), in: RoundedRectangle(cornerRadius: 16))
    }
}

private struct AnalysisEmpty: View {
    let text: String
    var body: some View {
        Text(text).font(.callout).foregroundStyle(.secondary)
    }
}
