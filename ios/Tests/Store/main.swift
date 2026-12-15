import Foundation

private func require(_ condition: @autoclosure () -> Bool, _ message: String) {
    guard condition() else {
        FileHandle.standardError.write(Data("FAIL: \(message)\n".utf8))
        exit(1)
    }
}

@main
struct StoreChecks {
    @MainActor
    static func main() async {
        let client = APIClient()
        let original = client.host
        defer { client.host = original }
        client.host = "127.0.0.1:54991"
        let store = SnapshotStore()
        await store.load(client)
        require(store.snapshot?.visits.count == 2, "the real fixture must load before testing offline behavior")

        client.host = "127.0.0.1:1"
        await store.load(client)
        require(store.errorMessage != nil, "an unreachable host must expose an error")
        require(store.snapshot == nil, "stale records must not remain presented as current data after a failed host change")
        let firstStarted = AsyncStream<Void>.makeStream()
        let firstCancelled = AsyncStream<Void>.makeStream()
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let legacy = Data(#"{"visits":[],"summaries":[],"stats":{"visit_count":0,"candidate_species_count":0,"total_duration_seconds":0,"behavior_counts":{},"species_counts":{}}}"#.utf8)
        final class Counter: @unchecked Sendable {
            private let lock = NSLock()
            private var value = 0
            func next() -> Int {
                lock.lock()
                defer { lock.unlock() }
                value += 1
                return value
            }
        }
        let counter = Counter()
        let storeWithDelay = SnapshotStore { _ in
            if counter.next() == 1 {
                firstStarted.continuation.yield()
                return try await withTaskCancellationHandler {
                    try await Task.sleep(for: .seconds(60))
                    throw APIError.unavailable
                } onCancel: {
                    firstCancelled.continuation.yield()
                }
            }
            return try decoder.decode(Snapshot.self, from: legacy)
        }
        let oldRequest = Task { await storeWithDelay.load(client) }
        var startedIterator = firstStarted.stream.makeAsyncIterator()
        _ = await startedIterator.next()
        await storeWithDelay.load(client)
        await oldRequest.value
        var cancelledIterator = firstCancelled.stream.makeAsyncIterator()
        _ = await cancelledIterator.next()
        require(storeWithDelay.snapshot?.scene == "balcony", "a superseded request must not replace the new snapshot")
        print("Snapshot offline state and cancellation: all checks passed")
    }
}
