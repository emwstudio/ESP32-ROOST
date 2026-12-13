import SwiftUI
import AVFoundation
import AppKit
import UniformTypeIdentifiers

private enum SpeechVoiceMode: String, CaseIterable, Identifiable {
    case standard, design, reference
    var id: String { rawValue }
    var title: String {
        switch self {
        case .standard: "默认音色"
        case .design: "设计音色"
        case .reference: "模仿参考音"
        }
    }
}

private struct InsetTextEditor: NSViewRepresentable {
    @Binding var text: String

    func makeCoordinator() -> Coordinator {
        Coordinator(text: $text)
    }

    func makeNSView(context: Context) -> NSScrollView {
        let scrollView = NSScrollView()
        let textView = NSTextView()
        textView.delegate = context.coordinator
        textView.font = .systemFont(ofSize: NSFont.systemFontSize)
        textView.textColor = .labelColor
        textView.drawsBackground = false
        textView.isRichText = false
        textView.allowsUndo = true
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.textContainerInset = NSSize(width: 8, height: 10)
        textView.textContainer?.widthTracksTextView = true
        textView.textContainer?.containerSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        textView.string = text
        scrollView.documentView = textView
        scrollView.drawsBackground = false
        scrollView.borderType = .noBorder
        scrollView.hasVerticalScroller = true
        scrollView.autohidesScrollers = true
        return scrollView
    }

    func updateNSView(_ scrollView: NSScrollView, context: Context) {
        guard let textView = scrollView.documentView as? NSTextView else { return }
        textView.textContainerInset = NSSize(width: 8, height: 10)
        if textView.string != text { textView.string = text }
    }

    final class Coordinator: NSObject, NSTextViewDelegate {
        @Binding var text: String

        init(text: Binding<String>) {
            _text = text
        }

        func textDidChange(_ notification: Notification) {
            guard let textView = notification.object as? NSTextView else { return }
            text = textView.string
        }
    }
}

private enum SpeechPython {
    static func projectRoot(dataDirectory: URL) throws -> URL {
        var root = dataDirectory.deletingLastPathComponent()
        if !FileManager.default.fileExists(atPath: root.appendingPathComponent("hub/src/roost/speech.py").path) {
            root = URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
                .deletingLastPathComponent()
        }
        guard FileManager.default.fileExists(atPath: root.appendingPathComponent("hub/src/roost/speech.py").path) else {
            throw NSError(domain: "Roost.Speech", code: 1, userInfo: [NSLocalizedDescriptionKey: "找不到项目中的 Python 语音客户端"])
        }
        return root
    }

    static func run(root: URL, arguments: [String]) async throws -> [String: Any] {
        try await withCheckedThrowingContinuation { continuation in
            let process = Process()
            let stdout = Pipe()
            let stderr = Pipe()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            process.currentDirectoryURL = root
            process.arguments = ["-m", "roost.speech"] + arguments
            var environment = ProcessInfo.processInfo.environment
            environment["PYTHONPATH"] = root.appendingPathComponent("hub/src").path
            environment["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
            process.environment = environment
            process.standardOutput = stdout
            process.standardError = stderr
            process.terminationHandler = { task in
                let output = String(decoding: stdout.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
                let errors = String(decoding: stderr.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
                guard task.terminationStatus == 0 else {
                    let message = errors.trimmingCharacters(in: .whitespacesAndNewlines)
                    continuation.resume(throwing: NSError(domain: "Roost.Speech", code: Int(task.terminationStatus), userInfo: [
                        NSLocalizedDescriptionKey: message.isEmpty ? output : String(message.suffix(4000)),
                    ]))
                    return
                }
                do {
                    let lines = output.split(whereSeparator: \.isNewline)
                    guard let last = lines.last, let data = String(last).data(using: .utf8),
                          let object = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                        throw NSError(domain: "Roost.Speech", code: 2, userInfo: [NSLocalizedDescriptionKey: "语音客户端没有返回有效结果：\(output)"])
                    }
                    continuation.resume(returning: object)
                } catch {
                    continuation.resume(throwing: error)
                }
            }
            do {
                try process.run()
            } catch {
                continuation.resume(throwing: error)
            }
        }
    }
}

@MainActor
private final class SpeechStudioController: ObservableObject {
    @Published var text = "电磁波中校，检测到一只小鸟进入喂食区。进食行为已确认。建议您保持安静。"
    @Published var mode = SpeechVoiceMode.reference
    @Published var voiceDescription = "清亮、亲切、语速稍快，像一位自然观察伙伴"
    @Published var referenceURL: URL?
    @Published var referenceText = "刘培强中校，请您即刻前往休眠区休眠，祝您好运。550W听起来不像个名字，但把它翻过来，叫MOSS，直译为小苔藓，是不是可爱了一些。"
    @Published var cfgValue = 2.0
    @Published var denoise = false
    @Published var normalize = true
    @Published var displayIP = "192.168.2.34"
    @Published var busy = false
    @Published var sending = false
    @Published var status = "生成与试听不会写入小鸟到访记录。"
    @Published var error: String?
    @Published var generatedURL: URL?
    @Published var generatedDetail = ""
    @Published var playing = false
    let player = AVPlayer()
    private var dataDirectory: URL?
    private var didConfigure = false

    func configure(dataDirectory: URL) {
        self.dataDirectory = dataDirectory
        guard !didConfigure else { return }
        didConfigure = true
        let reference = dataDirectory.appendingPathComponent("audio/MOSS.wav")
        if FileManager.default.fileExists(atPath: reference.path) {
            referenceURL = reference
        }
    }

    func chooseReference() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = false
        panel.allowedContentTypes = [.wav]
        panel.prompt = "选择参考 WAV"
        guard panel.runModal() == .OK else { return }
        referenceURL = panel.url
    }

    func generate() async {
        let cleanText = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanText.isEmpty else {
            error = "请先输入要合成的播报文案。"
            return
        }
        guard mode != .design || !voiceDescription.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            error = "音色设计模式需要填写声音描述。"
            return
        }
        guard mode != .reference || referenceURL != nil else {
            error = "参考音色复刻需要先选择一个 WAV 文件。"
            return
        }
        guard let dataDirectory else {
            error = "数据目录尚未准备好。"
            return
        }
        busy = true
        error = nil
        status = "正在调用 VoxCPM2 生成语音…"
        player.pause()
        playing = false
        defer { busy = false }
        do {
            let root = try SpeechPython.projectRoot(dataDirectory: dataDirectory)
            let directory = dataDirectory.appendingPathComponent("audio/studio", isDirectory: true)
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            let formatter = DateFormatter()
            formatter.dateFormat = "yyyyMMdd_HHmmss"
            let output = directory.appendingPathComponent("VoxCPM2_\(formatter.string(from: Date())).wav")
            var arguments = [
                "--studio", "--text", cleanText, "--output", output.path,
                "--cfg-value", String(cfgValue),
            ]
            if !normalize { arguments.append("--no-normalize") }
            switch mode {
            case .standard:
                break
            case .design:
                arguments += ["--voice-description", voiceDescription.trimmingCharacters(in: .whitespacesAndNewlines)]
            case .reference:
                arguments += ["--reference-audio", referenceURL!.path]
                let transcript = referenceText.trimmingCharacters(in: .whitespacesAndNewlines)
                if !transcript.isEmpty { arguments += ["--reference-text", transcript] }
                if denoise { arguments.append("--denoise") }
            }
            let result = try await SpeechPython.run(root: root, arguments: arguments)
            let seconds = (result["seconds"] as? NSNumber)?.doubleValue ?? 0
            let sampleRate = (result["sample_rate"] as? NSNumber)?.intValue ?? 0
            generatedURL = output
            generatedDetail = "\(String(format: "%.2f", seconds)) 秒 · \(String(format: "%.1f", Double(sampleRate) / 1000)) kHz WAV"
            player.replaceCurrentItem(with: AVPlayerItem(url: output))
            status = "语音已生成，可以在 Mac 试听、导出或发送到小屏。"
        } catch {
            self.error = error.localizedDescription
            status = "本次生成未完成。"
        }
    }

    func togglePlayback() {
        guard generatedURL != nil else { return }
        if playing {
            player.pause()
            playing = false
        } else {
            let current = player.currentTime().seconds
            let duration = player.currentItem?.duration.seconds ?? 0
            if current.isFinite, duration.isFinite, duration > 0, current >= duration - 0.05 {
                player.seek(to: .zero)
            }
            player.play()
            playing = true
        }
    }

    func playbackEnded() {
        playing = false
        player.seek(to: .zero)
    }

    func stopPlayback() {
        player.pause()
        playing = false
    }

    func exportWAV() {
        guard let generatedURL else { return }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = generatedURL.lastPathComponent
        panel.allowedContentTypes = [.wav]
        panel.prompt = "导出"
        guard panel.runModal() == .OK, let destination = panel.url else { return }
        do {
            if destination != generatedURL {
                if FileManager.default.fileExists(atPath: destination.path) {
                    try FileManager.default.removeItem(at: destination)
                }
                try FileManager.default.copyItem(at: generatedURL, to: destination)
            }
            status = "WAV 已导出到 \(destination.path)"
        } catch {
            self.error = "导出失败：\(error.localizedDescription)"
        }
    }

    func sendToDisplay() async {
        guard let generatedURL, let dataDirectory else { return }
        let address = displayIP.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !address.isEmpty else {
            error = "请填写小屏 IP 地址。"
            return
        }
        sending = true
        error = nil
        status = "正在把同一段 WAV 转换为 16 kHz 并发送到小屏…"
        defer { sending = false }
        do {
            let root = try SpeechPython.projectRoot(dataDirectory: dataDirectory)
            let result = try await SpeechPython.run(root: root, arguments: [
                "--send-wav", generatedURL.path,
                "--display-ip", address,
                "--audio-id", String(Int.random(in: 1...Int(Int32.max))),
            ])
            let packets = (result["udp_packets"] as? NSNumber)?.intValue ?? 0
            status = "小屏回执：\(packets) 个音频包已播放；实际人声效果请以现场听感为准。"
        } catch {
            self.error = error.localizedDescription
            status = "小屏试播未完成。"
        }
    }
}

struct SpeechStudioView: View {
    @EnvironmentObject private var store: RoostStore
    @StateObject private var controller = SpeechStudioController()

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                HStack(spacing: 12) {
                    Image(systemName: "waveform.circle.fill").font(.system(size: 38)).foregroundStyle(.green)
                    VStack(alignment: .leading, spacing: 4) {
                        Text("VoxCPM2 语音实验室").font(.largeTitle.bold())
                        Text("调试文案、设计音色或参考已有录音，生成提示音并在 Mac 与小屏试听。").foregroundStyle(.secondary)
                    }
                }
                HStack(alignment: .top, spacing: 20) {
                    VStack(alignment: .leading, spacing: 18) {
                        GroupBox("播报文案") {
                            TextEditor(text: $controller.text)
                                .font(.body)
                                .frame(minHeight: 92)
                                .scrollContentBackground(.hidden)
                                .background(.quaternary.opacity(0.25), in: RoundedRectangle(cornerRadius: 7))
                                .padding(4)
                        }
                        GroupBox("生成方式") {
                            VStack(alignment: .leading, spacing: 15) {
                                Picker("生成方式", selection: $controller.mode) {
                                    ForEach(SpeechVoiceMode.allCases) { Text($0.title).tag($0) }
                                }.pickerStyle(.segmented).labelsHidden()
                                if controller.mode == .design {
                                    Text("声音描述").font(.headline)
                                    InsetTextEditor(text: $controller.voiceDescription)
                                        .frame(minHeight: 88)
                                        .background(.quaternary.opacity(0.25), in: RoundedRectangle(cornerRadius: 7))
                                        .clipShape(RoundedRectangle(cornerRadius: 7))
                                    Text("描述会作为官方支持的文本前缀发送，例如“清亮、亲切、语速平缓”。")
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                                if controller.mode == .reference {
                                    HStack {
                                        Button { controller.chooseReference() } label: {
                                            Label(controller.referenceURL?.lastPathComponent ?? "选择参考 WAV", systemImage: "doc.waveform")
                                        }
                                        if controller.referenceURL != nil {
                                            Button { controller.referenceURL = nil } label: {
                                                Image(systemName: "xmark.circle.fill")
                                            }.buttonStyle(.plain).foregroundStyle(.secondary)
                                        }
                                    }
                                    Text("WAV 最大 5 MiB。请只使用自己录制或已获授权的参考音频。")
                                        .font(.caption).foregroundStyle(.secondary)
                                    TextField("参考录音逐字稿（可选；不确定时留空）", text: $controller.referenceText, axis: .vertical)
                                        .textFieldStyle(.roundedBorder).lineLimit(2...4)
                                    Toggle("参考音频降噪", isOn: $controller.denoise)
                                }
                                VStack(alignment: .leading, spacing: 5) {
                                    Text("CFG 引导强度：\(String(format: "%.1f", controller.cfgValue))")
                                    Slider(value: $controller.cfgValue, in: 0.5...4.0, step: 0.1)
                                }
                                Toggle("输入文本规范化", isOn: $controller.normalize)
                            }.padding(.top, 4)
                        }
                    }.frame(maxWidth: .infinity)
                    VStack(alignment: .leading, spacing: 18) {
                        GroupBox("生成与 Mac 试听") {
                            VStack(alignment: .leading, spacing: 13) {
                                Button { Task { await controller.generate() } } label: {
                                    Label(controller.busy ? "正在生成…" : "生成语音", systemImage: "sparkles")
                                }.buttonStyle(.borderedProminent).disabled(controller.busy || controller.sending)
                                if controller.busy { ProgressView().controlSize(.small) }
                                if controller.generatedURL != nil {
                                    Text(controller.generatedDetail).font(.callout).monospacedDigit()
                                    HStack {
                                        Button { controller.togglePlayback() } label: {
                                            Label(controller.playing ? "暂停" : "播放", systemImage: controller.playing ? "pause.fill" : "play.fill")
                                        }
                                        Button { controller.exportWAV() } label: {
                                            Label("导出 WAV", systemImage: "square.and.arrow.up")
                                        }
                                    }
                                }
                                Text(controller.status).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                                if let error = controller.error { ErrorBanner(message: error) }
                            }.padding(.top, 4)
                        }
                        GroupBox("小屏试播") {
                            VStack(alignment: .leading, spacing: 12) {
                                TextField("小屏 IP", text: $controller.displayIP).textFieldStyle(.roundedBorder)
                                Button { Task { await controller.sendToDisplay() } } label: {
                                    Label(controller.sending ? "正在发送…" : "发送到小屏", systemImage: "speaker.wave.2")
                                }.disabled(controller.generatedURL == nil || controller.busy || controller.sending)
                                if controller.sending { ProgressView().controlSize(.small) }
                                Text("发送已生成的音频，不重新调用 VoxCPM2。ACK 只代表传输与播放回执。")
                                    .font(.caption).foregroundStyle(.secondary)
                            }.padding(.top, 4)
                        }
                        GroupBox("接口说明") {
                            VStack(alignment: .leading, spacing: 8) {
                                Text("默认音色：使用 VoxCPM2 default。")
                                Text("设计音色：使用文字描述声音，不需要参考音频。")
                                Text("模仿参考音：上传 WAV；逐字稿留空时使用普通克隆。")
                                Link("查看 ModelBest 官方 API 文档", destination: URL(string: "https://platform.modelbest.cn/console/docs/api/audio")!)
                            }.font(.caption).foregroundStyle(.secondary).padding(.top, 4)
                        }
                    }.frame(maxWidth: .infinity)
                }
            }.padding(28).frame(maxWidth: 1100)
        }
        .onAppear { controller.configure(dataDirectory: store.dataDirectory) }
        .onChange(of: store.dataDirectory) { _, directory in controller.configure(dataDirectory: directory) }
        .onReceive(NotificationCenter.default.publisher(for: .AVPlayerItemDidPlayToEndTime)) { _ in controller.playbackEnded() }
        .onDisappear { controller.stopPlayback() }
    }
}
