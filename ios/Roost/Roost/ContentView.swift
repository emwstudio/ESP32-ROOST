import SwiftUI

struct ContentView: View {
    @StateObject private var client = APIClient()
    @StateObject private var store = SnapshotStore()
    @StateObject private var collection = CollectionStore()

    var body: some View {
        RootView()
            .environmentObject(client)
            .environmentObject(store)
            .environmentObject(collection)
            .task(id: client.host) {
                await store.load(client)
            }
    }
}
