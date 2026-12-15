import SwiftUI
import UIKit

@MainActor
final class LiveViewModel: NSObject, ObservableObject, URLSessionDataDelegate {
    @Published private(set) var image: UIImage?
    @Published private(set) var framesPerSecond = 0.0
    @Published private(set) var status = "未连接"
    @Published private(set) var isConnected = false

    private let client: APIClient
    private var session: URLSession?
    private var streamTask: URLSessionDataTask?
    private var retryTask: Task<Void, Never>?
    private var assembler = LiveFrameAssembler()
    private var generation = 0
    private var fpsStart = Date()
    private var fpsFrames = 0

    init(client: APIClient) {
        self.client = client
        super.init()
    }

    func start() {
        stop()
        generation += 1
        let current = generation
        status = "正在连接 Mac…"
        image = nil
        assembler = LiveFrameAssembler()
        fpsStart = Date()
        fpsFrames = 0
        do {
            let url = try client.url("/api/v0.2/live.mjpeg")
            let configuration = URLSessionConfiguration.ephemeral
            configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
            configuration.timeoutIntervalForRequest = 15
            configuration.timeoutIntervalForResource = 7 * 24 * 3600
            let queue = OperationQueue()
            queue.maxConcurrentOperationCount = 1
            let session = URLSession(configuration: configuration, delegate: self, delegateQueue: queue)
            self.session = session
            let task = session.dataTask(with: url)
            streamTask = task
            task.resume()
        } catch {
            status = (error as? APIError)?.errorDescription ?? "直播地址无效"
            scheduleRetry(current)
        }
    }

    func stop() {
        generation += 1
        retryTask?.cancel()
        streamTask?.cancel()
        session?.invalidateAndCancel()
        streamTask = nil
        session = nil
        isConnected = false
        framesPerSecond = 0
    }

    nonisolated func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse, completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        Task { @MainActor in
            guard dataTask == self.streamTask else {
                completionHandler(.cancel)
                return
            }
            let http = response as? HTTPURLResponse
            guard LiveStreamResponse.allows(mimeType: response.mimeType, statusCode: http?.statusCode ?? -1) else {
                self.status = "Mac 没有提供有效的直播流，请检查 Hub 状态。"
                completionHandler(.cancel)
                return
            }
            self.display(self.assembler.beginPart(mimeType: response.mimeType))
            completionHandler(.allow)
        }
    }

    nonisolated func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        Task { @MainActor in
            guard dataTask == self.streamTask else { return }
            self.display(self.assembler.append(data))
        }
    }

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        Task { @MainActor in
            guard task == self.streamTask else { return }
            self.streamTask = nil
            self.isConnected = false
            self.framesPerSecond = 0
            if !self.status.contains("有效的直播流") {
                self.status = error == nil ? "直播已暂停，正在重新连接…" : "连接中断，正在重新连接…"
            }
            self.scheduleRetry(self.generation)
        }
    }

    private func display(_ frames: [Data]) {
        guard let latest = frames.last, let image = UIImage(data: latest) else { return }
        self.image = image
        self.isConnected = true
        self.status = "实时画面"
        self.updateFrameRate()
    }

    private func updateFrameRate() {
        fpsFrames += 1
        let elapsed = Date().timeIntervalSince(fpsStart)
        guard elapsed >= 1 else { return }
        framesPerSecond = Double(fpsFrames) / elapsed
        fpsFrames = 0
        fpsStart = Date()
    }

    private func scheduleRetry(_ current: Int) {
        retryTask?.cancel()
        retryTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(2))
            guard !Task.isCancelled, current == self.generation else { return }
            self.start()
        }
    }
}

struct LiveView: View {
    @ObservedObject var client: APIClient
    @ObservedObject var store: SnapshotStore
    @StateObject private var model: LiveViewModel
    @State private var showingSettings = false
    @State private var showingFullScreen = false

    private var isCage: Bool { store.snapshot?.scene == "cage" }

    init(client: APIClient, store: SnapshotStore) {
        self.client = client
        self.store = store
        _model = StateObject(wrappedValue: LiveViewModel(client: client))
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    HStack(alignment: .bottom) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(isCage ? "鸟笼直播" : "阳台直播")
                                .font(.largeTitle.bold())
                            Text(isCage ? "看看小白、小黑今天在做什么。" : "留一点时间，看看谁来吃饭。")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        Circle()
                            .fill(model.isConnected ? RoostTheme.sage : RoostTheme.orange)
                            .frame(width: 10, height: 10)
                            .accessibilityLabel(model.isConnected ? "直播已连接" : "直播未连接")
                    }

                    ZStack {
                        Color.black
                        if let image = model.image {
                            Image(uiImage: image)
                                .resizable()
                                .scaledToFit()
                                .frame(maxWidth: .infinity, maxHeight: .infinity)
                                .accessibilityLabel("摄像头实时画面")
                        } else {
                            VStack(spacing: 14) {
                                ProgressView().tint(.white)
                                Image(systemName: "bird")
                                    .font(.system(size: 40, weight: .light))
                                    .foregroundStyle(.white.opacity(0.65))
                                Text("正在等待摄像头画面")
                                    .font(.subheadline)
                                    .foregroundStyle(.white.opacity(0.8))
                            }
                        }
                    }
                    .frame(maxWidth: .infinity)
                    .frame(height: 380)
                    .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
                    .overlay(alignment: .topLeading) {
                        Label(model.isConnected ? "LIVE" : "连接中", systemImage: "dot.radiowaves.left.and.right")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .background(.black.opacity(0.55), in: Capsule())
                            .padding(16)
                    }
                    .overlay(alignment: .bottomTrailing) {
                        if model.image != nil {
                            Button { showingFullScreen = true } label: {
                                Image(systemName: "arrow.up.left.and.arrow.down.right")
                                    .font(.body.weight(.semibold))
                                    .foregroundStyle(.white)
                                    .frame(width: 44, height: 44)
                                    .background(.black.opacity(0.55), in: Circle())
                            }
                            .accessibilityLabel("全屏观看")
                            .padding(12)
                        }
                    }

                    if isCage, let subjects = store.snapshot?.cageSubjects {
                        VStack(alignment: .leading, spacing: 13) {
                            Text("小白和小黑")
                                .font(.title3.bold())
                            HStack(alignment: .top, spacing: 12) {
                                ForEach(subjects) { subject in
                                    CageStatusCard(subject: subject)
                                }
                            }
                        }
                    }

                    HStack(spacing: 16) {
                        Label(String(format: "实测 %.1f FPS", model.framesPerSecond), systemImage: "speedometer")
                        Label("原始 JPEG", systemImage: "photo")
                    }
                    .font(.caption.weight(.medium))
                    .foregroundStyle(.secondary)

                    Text(model.status)
                        .font(.footnote)
                        .foregroundStyle(model.isConnected ? .secondary : RoostTheme.orange)
                        .fixedSize(horizontal: false, vertical: true)

                    HStack(spacing: 12) {
                        Button { showingSettings = true } label: {
                            Label("连接设置", systemImage: "slider.horizontal.3")
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                        .accessibilityIdentifier("live-settings")
                        Button { model.start() } label: {
                            Label("重新连接", systemImage: "arrow.clockwise")
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(RoostTheme.sage)
                        .accessibilityIdentifier("live-reconnect")
                    }
                    .controlSize(.large)
                    Text("iPhone 通过同一 Wi-Fi 下的 Mac 观看画面；事件录像保留现场声音。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .padding(20)
            }
            .background(RoostTheme.background)
            .toolbar(.hidden, for: .navigationBar)
            .onAppear { model.start() }
            .onDisappear { model.stop() }
            .onChange(of: client.host) { _, _ in model.start() }
            .sheet(isPresented: $showingSettings) {
                ConnectionSettingsView(client: client, isPresented: $showingSettings)
            }
            .fullScreenCover(isPresented: $showingFullScreen) {
                FullScreenLiveView(image: model.image, isPresented: $showingFullScreen)
            }
        }
    }
}

private struct ConnectionSettingsView: View {
    @ObservedObject var client: APIClient
    @Binding var isPresented: Bool
    @State private var address = ""
    @State private var errorMessage: String?

    var body: some View {
        NavigationStack {
            Form {
                Section("Mac 局域网地址") {
                    TextField("192.168.2.27:8765", text: $address)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .accessibilityIdentifier("server-address-field")
                    Text("只填写同一 Wi-Fi 下的 Mac 地址。默认端口为 8765，不包含模型密钥。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                if let errorMessage {
                    Text(errorMessage).foregroundStyle(.red)
                }
            }
            .navigationTitle("连接设置")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { isPresented = false }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存并连接") {
                        do {
                            _ = try APIClient.url(host: address, path: "/api/v0.2/health")
                            client.host = address.trimmingCharacters(in: .whitespacesAndNewlines)
                            isPresented = false
                        } catch {
                            errorMessage = (error as? APIError)?.errorDescription
                        }
                    }
                    .accessibilityIdentifier("save-server-address")
                }
            }
            .onAppear { address = client.host }
        }
        .presentationDetents([.medium])
    }
}

private struct FullScreenLiveView: View {
    let image: UIImage?
    @Binding var isPresented: Bool

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            if let image {
                Image(uiImage: image)
                    .resizable()
                    .scaledToFit()
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .ignoresSafeArea()
            }
            VStack {
                HStack {
                    Spacer()
                    Button { isPresented = false } label: {
                        Image(systemName: "xmark")
                            .font(.headline)
                            .foregroundStyle(.white)
                            .frame(width: 48, height: 48)
                            .background(.black.opacity(0.55), in: Circle())
                    }
                    .accessibilityLabel("退出全屏")
                }
                Spacer()
            }
            .padding()
        }
    }
}
