import SwiftUI

struct ContentView: View {
    @StateObject private var client = APIClient()
    @StateObject private var store = SnapshotStore()

    var body: some View {
        RootView()
            .environmentObject(client)
            .environmentObject(store)
            .task(id: client.host) {
                await store.load(client)
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(15))
                    guard !Task.isCancelled else { break }
                    await store.load(client)
                }
            }
    }
}
