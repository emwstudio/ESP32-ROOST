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
            }
    }
}
