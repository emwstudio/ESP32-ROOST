import SwiftUI

struct CageStatusCard: View {
    let subject: CageSubject

    var body: some View {
        VStack(alignment: .leading, spacing: 13) {
            HStack(spacing: 9) {
                Circle()
                    .fill(subject.color == "white" ? Color.white : Color(white: 0.18))
                    .frame(width: 15, height: 15)
                    .overlay(Circle().stroke(Color.secondary.opacity(0.35), lineWidth: 1))
                Text(subject.displayName)
                    .font(.title3.bold())
                Spacer(minLength: 0)
                Image(systemName: "bird")
                    .foregroundStyle(RoostTheme.sage)
            }
            Text(subject.speciesLabel)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                BehaviorCountView(symbol: "drop.fill", value: subject.todayCounts.drinking, label: "今日饮水")
                BehaviorCountView(symbol: "fork.knife", value: subject.todayCounts.eating, label: "今日进食")
            }
            Divider()
            Label(RoostDates.relative(subject.lastSeenAt), systemImage: "eye")
                .font(.caption.weight(.medium))
                .foregroundStyle(RoostTheme.sage)
            if let behavior = subject.lastBehavior {
                Text("最近行为：\(behaviorName(behavior))")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                Text("还没有可确认的行为记录")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoostTheme.card, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
        .accessibilityElement(children: .combine)
    }
}

private struct BehaviorCountView: View {
    let symbol: String
    let value: Int
    let label: String

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Label("\(value) 次", systemImage: symbol)
                .font(.headline)
                .foregroundStyle(RoostTheme.ink)
            Text(label)
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
