import SwiftUI

struct RootView: View {
    @EnvironmentObject private var client: APIClient
    @EnvironmentObject private var store: SnapshotStore
    @State private var selectedTab = AppTab.live

    var body: some View {
        TabView(selection: $selectedTab) {
            LiveView(client: client)
                .tabItem { Label("直播", systemImage: "video.fill") }
                .tag(AppTab.live)
                .accessibilityIdentifier("tab-live")
            VisitsView(store: store)
                .tabItem { Label("录像", systemImage: "film") }
                .tag(AppTab.visits)
                .accessibilityIdentifier("tab-visits")
            AnalysisView(store: store)
                .tabItem { Label("分析", systemImage: "chart.bar.fill") }
                .tag(AppTab.analysis)
                .accessibilityIdentifier("tab-analysis")
            CollectionView(store: store)
                .tabItem { Label("图鉴", systemImage: "bird") }
                .tag(AppTab.collection)
                .accessibilityIdentifier("tab-collection")
        }
        .tint(RoostTheme.sage)
    }
}

private enum AppTab {
    case live, visits, analysis, collection
}

struct SnapshotStateView<Content: View>: View {
    @EnvironmentObject private var client: APIClient
    @ObservedObject var store: SnapshotStore
    @ViewBuilder let content: (Snapshot) -> Content

    var body: some View {
        Group {
            if let snapshot = store.snapshot {
                content(snapshot)
            } else if store.isLoading || !store.hasLoaded {
                VStack(spacing: 14) {
                    ProgressView()
                    Text("正在从 Mac 读取真实记录…")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    RoostEmptyView(
                        title: "暂时无法读取数据",
                        message: store.errorMessage ?? "请检查网络后重试。",
                        symbol: "wifi.exclamationmark",
                        retryTitle: "重新加载"
                    ) {
                        Task { await store.load(client) }
                    }
                    .padding(.top, 80)
                }
                .refreshable { await store.load(client) }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

struct RoostEmptyView: View {
    let title: String
    let message: String
    let symbol: String
    var retryTitle: String?
    var retry: (() -> Void)?

    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: symbol)
                .font(.system(size: 40, weight: .light))
                .foregroundStyle(RoostTheme.sage)
                .frame(width: 76, height: 76)
                .background(RoostTheme.paleSage, in: Circle())
            Text(title)
                .font(.title3.bold())
            Text(message)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            if let retryTitle, let retry {
                Button(retryTitle, action: retry)
                    .buttonStyle(.borderedProminent)
                    .tint(RoostTheme.sage)
                    .accessibilityIdentifier("snapshot-retry")
            }
        }
        .frame(maxWidth: .infinity)
        .padding(32)
    }
}

struct CollectionView: View {
    @EnvironmentObject private var client: APIClient
    @ObservedObject var store: SnapshotStore

    var body: some View {
        NavigationStack {
            SnapshotStateView(store: store) { snapshot in
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        Text("把见过的小鸟，收进图鉴。")
                            .font(.title2.bold())
                        Text("候选鸟种 \(snapshot.stats.candidateSpeciesCount) 种 · 打卡状态保存在当前 iPhone")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                        RoostEmptyView(title: "从真实到访开始收集", message: "在录像详情中确认本次到访后打卡，对应候选鸟种会点亮。打卡不会改变模型的待复核状态。", symbol: "bird")
                    }
                    .padding(20)
                }
                .refreshable { await store.load(client) }
            }
            .background(RoostTheme.background)
            .navigationTitle("鸟类图鉴")
        }
    }
}

enum RoostTheme {
    static let sage = Color(red: 0.23, green: 0.38, blue: 0.27)
    static let orange = Color(red: 0.61, green: 0.32, blue: 0.17)
    static let ink = Color.primary
    static let card = Color(uiColor: .secondarySystemGroupedBackground)
    static let background = Color(uiColor: UIColor { traits in
        traits.userInterfaceStyle == .dark
            ? UIColor(red: 0.075, green: 0.095, blue: 0.08, alpha: 1)
            : UIColor(red: 0.955, green: 0.96, blue: 0.93, alpha: 1)
    })
    static let paleSage = Color(uiColor: UIColor { traits in
        traits.userInterfaceStyle == .dark
            ? UIColor(red: 0.16, green: 0.23, blue: 0.17, alpha: 1)
            : UIColor(red: 0.88, green: 0.92, blue: 0.85, alpha: 1)
    })
}
