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
        print("Snapshot offline state: all checks passed")
    }
}
