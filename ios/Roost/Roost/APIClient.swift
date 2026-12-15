import SwiftUI

@MainActor
final class APIClient: ObservableObject {
    @AppStorage("roost.server-address") var host = "192.168.2.27:8765" {
        willSet { objectWillChange.send() }
    }

    func snapshot() async throws -> Snapshot {
        let request = URLRequest(url: try url("/api/v0.2/snapshot"), cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 12)
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
            throw APIError.unavailable
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        do {
            return try decoder.decode(Snapshot.self, from: data)
        } catch {
            throw APIError.invalidResponse
        }
    }

    func url(_ path: String) throws -> URL {
        try Self.url(host: host, path: path)
    }

    static func url(host: String, path: String) throws -> URL {
        var text = host.trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.contains("://") { text = "http://" + text }
        guard var components = URLComponents(string: text),
              components.scheme?.lowercased() == "http",
              components.host != nil,
              components.path.isEmpty || components.path == "/",
              components.query == nil,
              components.fragment == nil
        else { throw APIError.invalidAddress }
        components.path = path
        if components.port == nil { components.port = 8765 }
        guard let url = components.url else { throw APIError.invalidAddress }
        return url
    }
}

enum APIError: LocalizedError {
    case invalidAddress
    case unavailable
    case invalidResponse

    var errorDescription: String? {
        switch self {
        case .invalidAddress: return "请输入 Mac 的局域网地址，例如 192.168.2.27:8765"
        case .unavailable: return "暂时无法连接 Mac。请确认它与 iPhone 在同一个 Wi-Fi 下，并且 Hub 正在运行。"
        case .invalidResponse: return "Mac 返回的数据格式不兼容，请检查 Hub 版本。"
        }
    }
}

@MainActor
final class SnapshotStore: ObservableObject {
    @Published private(set) var snapshot: Snapshot?
    @Published private(set) var isLoading = false
    @Published private(set) var hasLoaded = false
    @Published private(set) var errorMessage: String?
    private var generation = 0
    private var requestTask: Task<Snapshot, Error>?
    private let requestLoader: ((APIClient) async throws -> Snapshot)?

    init(requestLoader: ((APIClient) async throws -> Snapshot)? = nil) {
        self.requestLoader = requestLoader
    }

    func load(_ client: APIClient) async {
        generation += 1
        let current = generation
        requestTask?.cancel()
        let request = Task<Snapshot, Error> {
            if let requestLoader { return try await requestLoader(client) }
            return try await client.snapshot()
        }
        requestTask = request
        isLoading = true
        errorMessage = nil
        defer {
            if current == generation { requestTask = nil }
        }
        do {
            let result = try await request.value
            guard current == generation, !Task.isCancelled else { return }
            snapshot = result
            hasLoaded = true
            isLoading = false
        } catch {
            guard current == generation, !Task.isCancelled, !(error is CancellationError) else { return }
            snapshot = nil
            errorMessage = (error as? APIError)?.errorDescription ?? "数据加载失败，请检查网络后重试。"
            hasLoaded = true
            isLoading = false
        }
    }
}
