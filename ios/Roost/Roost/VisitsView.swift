import SwiftUI
import AVKit

struct VisitsView: View {
    @EnvironmentObject private var client: APIClient
    @ObservedObject var store: SnapshotStore

    var body: some View {
        NavigationStack {
            SnapshotStateView(store: store) { snapshot in
                if snapshot.visits.isEmpty {
                    ScrollView {
                        RoostEmptyView(
                            title: snapshot.scene == "hamster" ? "等待仓鼠出现" : snapshot.scene == "cage" ? "等待饮水或进食瞬间" : "还没有到访录像",
                            message: snapshot.scene == "hamster" ? "仓鼠出现后，事件录像和 MOSS 提醒会显示在这里。" : snapshot.scene == "cage" ? "明确识别到小白或小黑喝水、吃小米后，带现场声音的复核片段会出现在这里。" : "有小鸟到访并完成分析后，真实片段会出现在这里。系统不会用测试视频填充记录。",
                            symbol: "film",
                            retryTitle: "重新加载"
                        ) {
                            Task { await store.load(client) }
                        }
                        .containerRelativeFrame(.vertical)
                    }
                    .refreshable { await store.load(client) }
                } else {
                    ScrollView {
                        LazyVStack(spacing: 14) {
                            ForEach(snapshot.visits) { visit in
                                NavigationLink(value: visit.id) {
                                    VisitCard(visit: visit, recordingURL: visit.recordingUrl.flatMap { try? client.url($0) }, isHamster: snapshot.scene == "hamster")
                                }
                                .buttonStyle(.plain)
                                .accessibilityHint("查看录像和观察详情")
                            }
                        }
                        .padding(20)
                    }
                    .refreshable { await store.load(client) }
                }
            }
            .background(RoostTheme.background)
            .navigationTitle(store.snapshot?.scene == "hamster" ? "仓鼠动态" : "行为动态")
            .navigationDestination(for: String.self) { id in
                if let visit = store.snapshot?.visits.first(where: { $0.id == id }) {
                    VisitDetailView(visit: visit, scene: store.snapshot?.scene ?? "balcony")
                } else {
                    RoostEmptyView(title: "记录已更新", message: "返回录像列表，刷新后查看最新到访。", symbol: "film")
                }
            }
        }
    }
}

private struct VisitCard: View {
    let visit: Visit
    let recordingURL: URL?
    let isHamster: Bool

    var body: some View {
        HStack(alignment: .center, spacing: 14) {
            RecordingThumbnail(url: recordingURL)
                .frame(width: 120, height: 104)
                .background(RoostTheme.paleSage)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            VStack(alignment: .leading, spacing: 7) {
                Text(visit.speciesName)
                    .font(.headline)
                    .foregroundStyle(RoostTheme.ink)
                    .fixedSize(horizontal: false, vertical: true)
                Text(visit.arrivalText)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                VStack(alignment: .leading, spacing: 5) {
                    Label(isHamster ? visit.hamsterActivityName : visit.behaviorName, systemImage: isHamster ? "pawprint" : "bird")
                        .fixedSize(horizontal: false, vertical: true)
                    Label(durationText(visit.durationSeconds), systemImage: "clock")
                }
                .font(.caption.weight(.medium))
                .foregroundStyle(RoostTheme.sage)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Spacer(minLength: 0)
            Image(systemName: "play.circle.fill")
                .font(.title2)
                .foregroundStyle(RoostTheme.sage)
        }
        .padding(12)
        .background(RoostTheme.card, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}

private struct RecordingThumbnail: View {
    let url: URL?
    @State private var image: UIImage?

    var body: some View {
        ZStack {
            if let image {
                Image(uiImage: image)
                    .resizable()
                    .scaledToFill()
            } else {
                Image(systemName: "film")
                    .font(.title)
                    .foregroundStyle(RoostTheme.sage)
            }
        }
        .clipped()
        .task(id: url) {
            image = nil
            guard let url else { return }
            let generator = AVAssetImageGenerator(asset: AVURLAsset(url: url))
            generator.appliesPreferredTrackTransform = true
            generator.requestedTimeToleranceBefore = CMTime(seconds: 0.5, preferredTimescale: 600)
            generator.requestedTimeToleranceAfter = CMTime(seconds: 0.5, preferredTimescale: 600)
            let generated = await withTaskCancellationHandler {
                await withCheckedContinuation { (continuation: CheckedContinuation<CGImage?, Never>) in
                    guard !Task.isCancelled else {
                        continuation.resume(returning: nil)
                        return
                    }
                    generator.generateCGImagesAsynchronously(forTimes: [NSValue(time: CMTime(seconds: 0.1, preferredTimescale: 600))]) { _, image, _, _, _ in
                        continuation.resume(returning: image)
                    }
                }
            } onCancel: {
                generator.cancelAllCGImageGeneration()
            }
            guard !Task.isCancelled, let generated else { return }
            image = UIImage(cgImage: generated)
        }
    }
}

struct VisitDetailView: View {
    @EnvironmentObject private var client: APIClient
    let visit: Visit
    let scene: String
    @State private var player: AVPlayer?
    @State private var isPlaying = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                Group {
                    if let player {
                        VideoPlayer(player: player)
                    } else if visit.recordingUrl == nil {
                        ZStack {
                            Color.black
                            VStack(spacing: 10) {
                                Image(systemName: "film")
                                    .font(.title)
                                    .foregroundStyle(.white.opacity(0.7))
                                Text("录像不可用，保留模型证据供复核")
                                    .font(.footnote)
                                    .foregroundStyle(.white.opacity(0.8))
                                    .multilineTextAlignment(.center)
                                    .padding()
                            }
                        }
                    } else {
                        ZStack {
                            Color.black
                            ProgressView().tint(.white)
                        }
                    }
                }
                .aspectRatio(4 / 3, contentMode: .fit)
                .background(Color.black)
                .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
                .accessibilityLabel("到访录像，包含现场录音")

                Button {
                    guard let player else { return }
                    if isPlaying {
                        player.pause()
                    } else {
                        player.play()
                    }
                    isPlaying.toggle()
                } label: {
                    Label(isPlaying ? "暂停录像" : "播放录像", systemImage: isPlaying ? "pause.fill" : "play.fill")
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .tint(RoostTheme.sage)
                .controlSize(.large)
                .disabled(player == nil)
                .accessibilityIdentifier("visit-play-toggle")

                VStack(alignment: .leading, spacing: 9) {
                    Text(visit.speciesName)
                        .font(.title.bold())
                        .fixedSize(horizontal: false, vertical: true)
                    if visit.subjectNames == nil, let latin = visit.speciesLatin, !latin.isEmpty {
                        Text(latin)
                            .font(.subheadline.italic())
                            .foregroundStyle(.secondary)
                    } else if scene == "cage", visit.subjectNames != nil {
                        Text("小白、小黑是按羽色命名的身份，品种需结合画面复核。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if visit.needsReview {
                        Label(scene == "hamster" ? "位置和动作由模型判断，请结合录像复核。" : "这是模型候选，仍需人工复核，不代表已确认鸟种。", systemImage: "exclamationmark.circle")
                            .font(.footnote)
                            .foregroundStyle(RoostTheme.orange)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }

                DetailSection(title: "事件信息") {
                    DetailRow(label: "开始时间", value: visit.arrivalText)
                    DetailRow(label: "结束时间", value: visit.departureText)
                    DetailRow(label: "片段时长", value: durationText(visit.durationSeconds))
                    if scene == "hamster" {
                        DetailRow(label: "位置", value: visit.hamsterLocationName)
                        DetailRow(label: "动作", value: visit.hamsterActivityName)
                    } else {
                        DetailRow(label: "行为", value: visit.behaviorName)
                    }
                    if scene == "cage", visit.subjectNames != nil {
                        DetailRow(label: "统计口径", value: "可见行为事件")
                        Text("同一趟活动中的同一种行为只计一次。次数是保守下限，不代表摄入量。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    } else if scene != "hamster" {
                        DetailRow(label: "食量估算", value: visit.estimatedFoodG.map { String(format: "%.1f 克", $0) } ?? "未估算")
                        Text("没有可靠标定时，不会通过视觉画面强行换算食量克数。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }

                DetailSection(title: "模型观察") {
                    Text(visit.evidence.isEmpty ? "本次记录没有返回可用的文字证据。" : visit.evidence)
                        .font(.body)
                        .fixedSize(horizontal: false, vertical: true)
                    if let uncertainty = visit.uncertainty, !uncertainty.isEmpty {
                        Text("不确定性：\(uncertainty)")
                            .font(.footnote)
                            .foregroundStyle(RoostTheme.orange)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if let basis = visit.estimateBasis, !basis.isEmpty {
                        Text(basis)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if let model = visit.model {
                        Text("分析模型：\(model)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .textSelection(.enabled)
                    }
                }
            }
            .padding(20)
        }
        .background(RoostTheme.background)
        .navigationTitle(scene == "hamster" ? "观察详情" : "行为详情")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            guard let recordingUrl = visit.recordingUrl, let url = try? client.url(recordingUrl) else { return }
            player = AVPlayer(url: url)
        }
        .task(id: player) {
            guard let item = player?.currentItem else { return }
            for await _ in NotificationCenter.default.notifications(named: .AVPlayerItemDidPlayToEndTime, object: item) {
                isPlaying = false
                await player?.seek(to: .zero)
            }
        }
        .onDisappear {
            player?.pause()
            player = nil
            isPlaying = false
        }
    }
}

struct DetailSection<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(title).font(.headline)
            content
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(18)
        .background(RoostTheme.card, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}

struct DetailRow: View {
    let label: String
    let value: String

    var body: some View {
        HStack(alignment: .top, spacing: 16) {
            Text(label).foregroundStyle(.secondary)
            Spacer(minLength: 12)
            Text(value)
                .multilineTextAlignment(.trailing)
                .fixedSize(horizontal: false, vertical: true)
        }
        .font(.subheadline)
    }
}
