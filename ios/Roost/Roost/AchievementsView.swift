import SwiftUI

struct AchievementsView: View {
    @EnvironmentObject private var client: APIClient
    @ObservedObject var store: SnapshotStore

    var body: some View {
        NavigationStack {
            SnapshotStateView(store: store) { snapshot in
                if snapshot.scene != "cage" {
                    RoostEmptyView(title: "当前是阳台观察模式", message: "切换到鸟笼场景后，小白和小黑的饮水、进食成就会在这里自动记录。", symbol: "bird")
                        .padding(24)
                } else {
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 22) {
                            VStack(alignment: .leading, spacing: 7) {
                                Text("一日三餐，慢慢长大。")
                                    .font(.title2.bold())
                                Text("已解锁 \(snapshot.achievements.filter(\.isUnlocked).count) / \(snapshot.achievements.count) 项 · 只由真实行为事件解锁")
                                    .font(.subheadline)
                                    .foregroundStyle(.secondary)
                            }
                            if snapshot.cageSubjects.isEmpty {
                                RoostEmptyView(title: "等待认识小白和小黑", message: "鸟笼服务启动后，这里会显示两只鸟各自的真实成长进度。", symbol: "trophy")
                            } else {
                                ForEach(snapshot.cageSubjects) { subject in
                                    VStack(alignment: .leading, spacing: 13) {
                                        Label(subject.displayName, systemImage: "bird.fill")
                                            .font(.title3.bold())
                                        ForEach(["drinking", "eating"], id: \.self) { behavior in
                                            AchievementTrack(
                                                behavior: behavior,
                                                milestones: snapshot.achievements.filter {
                                                    $0.subjectId == subject.id && $0.behavior == behavior
                                                }.sorted { $0.threshold < $1.threshold }
                                            )
                                        }
                                    }
                                }
                            }
                            Label("同一趟活动中的同一种行为只计一次，次数是保守下限；不能用于判断疾病或实际摄入量。", systemImage: "info.circle")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(20)
                    }
                    .refreshable { await store.load(client) }
                }
            }
            .background(RoostTheme.background)
            .navigationTitle("成长成就")
        }
    }
}

private struct AchievementTrack: View {
    let behavior: String
    let milestones: [Achievement]

    private var current: Int { milestones.first?.count ?? 0 }
    private var unlocked: [Achievement] { milestones.filter(\.isUnlocked) }
    private var next: Achievement? { milestones.first { !$0.isUnlocked } }
    private var title: String { behavior == "drinking" ? "饮水成长" : "进食成长" }
    private var symbol: String { behavior == "drinking" ? "drop.fill" : "fork.knife" }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label(title, systemImage: symbol)
                    .font(.headline)
                Spacer()
                Text("Lv. \(unlocked.count)")
                    .font(.subheadline.bold())
                    .foregroundStyle(RoostTheme.sage)
            }
            HStack(spacing: 8) {
                ForEach(milestones) { milestone in
                    VStack(spacing: 6) {
                        Image(systemName: milestone.isUnlocked ? "checkmark.seal.fill" : "lock.fill")
                            .font(.system(size: 17, weight: .semibold))
                            .foregroundStyle(milestone.isUnlocked ? RoostTheme.sage : .secondary)
                            .frame(width: 42, height: 42)
                            .background(milestone.isUnlocked ? RoostTheme.paleSage : Color.secondary.opacity(0.08), in: Circle())
                        Text("\(milestone.threshold) 次")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .accessibilityLabel("\(title)，\(milestone.threshold) 次，\(milestone.isUnlocked ? "已解锁" : "未解锁")")
                }
            }
            if let next {
                ProgressView(value: Double(min(current, next.threshold)), total: Double(next.threshold))
                    .tint(RoostTheme.sage)
                Text("已记录 \(current) 次 · 再 \(max(0, next.threshold - current)) 次解锁 \(next.threshold) 次成就")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else if !milestones.isEmpty {
                Label("这条成长线的成就已全部解锁", systemImage: "checkmark.circle.fill")
                    .font(.caption.weight(.medium))
                    .foregroundStyle(RoostTheme.sage)
            }
            if let latest = unlocked.last?.unlockedAt {
                Text("最近解锁：\(RoostDates.display(latest))")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(17)
        .background(RoostTheme.card, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}
