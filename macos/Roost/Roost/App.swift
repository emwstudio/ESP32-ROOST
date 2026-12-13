import SwiftUI

@main
struct RoostEntry {
    static func main() async {
        if let index = CommandLine.arguments.firstIndex(of: "--self-check"), CommandLine.arguments.indices.contains(index + 1) {
            let status = await RoostSelfCheck.run(URL(fileURLWithPath: CommandLine.arguments[index + 1]))
            exit(status)
        }
        RoostApp.main()
    }
}

struct RoostApp: App {
    @StateObject private var store = RoostStore()

    var body: some Scene {
        WindowGroup("Roost 喂鸟观察") {
            NavigationSplitView {
                List(RoostSection.allCases, selection: $store.section) { section in
                    Label(section.title, systemImage: section.icon).tag(section)
                }
                .navigationSplitViewColumnWidth(min: 180, ideal: 200)
                .navigationTitle("Roost")
            } detail: {
                VStack(spacing: 0) {
                    if let error = store.error {
                        ErrorBanner(message: error).padding(.horizontal, 16).padding(.top, 8)
                    }
                    Group {
                        switch store.section {
                        case .recordings: RecordingsView()
                        case .visits: VisitsView()
                        case .summary: SummaryView()
                        case .speech: SpeechStudioView()
                        }
                    }
                    .frame(minWidth: 720, minHeight: 520)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
            .frame(minWidth: 940, minHeight: 620)
            .environmentObject(store)
            .task { await store.refresh() }
            .toolbar {
                ToolbarItemGroup {
                    Button { store.chooseDirectory() } label: {
                        Label("选择数据目录", systemImage: "folder")
                    }
                    .help("当前数据目录：\(store.dataDirectory.path)\n点按选择其他目录")
                    Button { Task { await store.refresh() } } label: {
                        Label("刷新", systemImage: "arrow.clockwise")
                    }
                    .disabled(store.loading)
                }
            }
        }
        .defaultSize(width: 1180, height: 760)
    }
}

enum RoostSection: String, CaseIterable, Identifiable {
    case recordings, visits, summary, speech
    var id: String { rawValue }
    var title: String {
        switch self {
        case .recordings: "录像"
        case .visits: "行为"
        case .summary: "总结"
        case .speech: "语音实验室"
        }
    }
    var icon: String {
        switch self {
        case .recordings: "play.rectangle"
        case .visits: "bird"
        case .summary: "chart.bar"
        case .speech: "waveform"
        }
    }
}

struct EmptyState: View {
    let title: String
    let detail: String
    var body: some View {
        ContentUnavailableView(title, systemImage: "bird", description: Text(detail))
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

struct ErrorBanner: View {
    let message: String
    var body: some View {
        Label(message, systemImage: "exclamationmark.triangle")
            .font(.callout).padding(12).frame(maxWidth: .infinity, alignment: .leading)
            .background(.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
    }
}
