import SwiftUI
import AVKit

@MainActor
final class PlayerController: ObservableObject {
    @Published var currentTime = 0.0
    @Published var duration = 0.0
    @Published var playing = false
    let player = AVPlayer()
    private var observer: Any?
    private var itemObservation: NSKeyValueObservation?
    private var playbackObservation: NSKeyValueObservation?
    private var readyAction: (() -> Void)?

    init() {
        player.volume = 0.8
        playbackObservation = player.observe(\.timeControlStatus, options: [.initial, .new]) { [weak self] player, _ in
            Task { @MainActor in
                self?.playing = player.timeControlStatus == .playing
            }
        }
        observer = player.addPeriodicTimeObserver(forInterval: CMTime(seconds: 0.25, preferredTimescale: 600), queue: .main) { [weak self] time in
            MainActor.assumeIsolated {
                guard let self else { return }
                self.currentTime = time.seconds.isFinite ? time.seconds : 0
                let duration = self.player.currentItem?.duration.seconds ?? 0
                self.duration = duration.isFinite ? duration : 0
            }
        }
    }

    func load(_ recording: Recording?) {
        readyAction = nil
        itemObservation = nil
        player.pause()
        currentTime = 0
        duration = recording?.duration ?? 0
        guard let recording, recording.isPlayable else {
            player.replaceCurrentItem(with: nil)
            return
        }
        let item = AVPlayerItem(url: recording.url)
        itemObservation = item.observe(\.status, options: [.new]) { [weak self, weak item] _, _ in
            Task { @MainActor in
                guard let self, item?.status == .readyToPlay else { return }
                self.readyAction?()
                self.readyAction = nil
            }
        }
        player.replaceCurrentItem(with: item)
    }

    func seekWhenReady(_ seconds: Double) {
        readyAction = { [weak self] in self?.seek(seconds) }
        if player.currentItem?.status == .readyToPlay {
            readyAction?()
            readyAction = nil
        }
    }

    func toggle() { playing ? player.pause() : player.play() }
    func seek(_ seconds: Double) {
        guard seconds.isFinite, seconds >= 0 else { return }
        player.seek(to: CMTime(seconds: seconds, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
    }
    deinit { if let observer { player.removeTimeObserver(observer) } }
}

struct RecordingsView: View {
    @EnvironmentObject private var store: RoostStore
    @StateObject private var controller = PlayerController()

    var body: some View {
        HSplitView {
            List(store.recordings, selection: $store.selectedRecordingID) { recording in
                VStack(alignment: .leading, spacing: 5) {
                    Text(recording.title).font(.headline).lineLimit(1)
                    Text(RoostDates.time.string(from: recording.date)).font(.caption).foregroundStyle(.secondary)
                    HStack {
                        Text(recording.isEvent ? "到访片段" : "连续录像")
                        Spacer()
                        Text(recording.formattedDuration)
                    }.font(.caption)
                    Text(recording.status).font(.caption2).foregroundStyle(recording.hasAudio ? .green : .secondary)
                }.padding(.vertical, 4).tag(recording.id)
            }
            .frame(minWidth: 260, idealWidth: 300, maxWidth: 340)
            .overlay { if store.recordings.isEmpty { EmptyState(title: "还没有录像", detail: "启动本地服务后，这里会显示确认有鸟或待复核的到访片段。") } }
            VStack(spacing: 20) {
                if let recording = store.selectedRecording {
                    Text(recording.title).font(.title2.bold()).frame(maxWidth: .infinity, alignment: .leading)
                    VideoPlayer(player: controller.player)
                        .aspectRatio(4 / 3, contentMode: .fit)
                        .background(.black)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                    HStack {
                        Button { controller.toggle() } label: {
                            Label(controller.playing ? "暂停" : "播放", systemImage: controller.playing ? "pause.fill" : "play.fill")
                        }.disabled(!recording.isPlayable)
                        Slider(value: $controller.currentTime, in: 0...max(controller.duration, 1)) { editing in
                            if !editing { controller.seek(controller.currentTime) }
                        }.disabled(!recording.isPlayable)
                        Text("\(recording.formattedDuration)").monospacedDigit().foregroundStyle(.secondary)
                    }
                    HStack {
                        Label("音量", systemImage: "speaker.wave.2")
                        Slider(value: Binding(get: { controller.player.volume }, set: { controller.player.volume = $0 }), in: 0...1)
                    }
                    HStack {
                        Label(RoostDates.time.string(from: recording.date), systemImage: "calendar")
                        Spacer()
                        Text(ByteCountFormatter.string(fromByteCount: recording.bytes, countStyle: .file))
                        Text(recording.status)
                    }.font(.callout).foregroundStyle(.secondary)
                    if let error = recording.error { ErrorBanner(message: error) }
                    Spacer()
                } else {
                    EmptyState(title: "选择一段录像", detail: "支持播放、暂停、拖动进度和调节现场音量。")
                }
            }.padding(24).frame(minWidth: 420)
        }
        .onAppear { loadPlayback() }
        .onChange(of: store.selectedRecordingID) { _, _ in loadPlayback() }
        .onChange(of: store.pendingPlaybackID) { _, _ in loadPlayback() }
    }

    private func loadPlayback() {
        controller.load(store.selectedRecording)
        if let time = store.pendingSeekTime {
            controller.seekWhenReady(time)
            store.pendingSeekTime = nil
        }
    }
}
