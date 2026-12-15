import Foundation

private func require(_ condition: @autoclosure () -> Bool, _ message: String) {
    guard condition() else {
        FileHandle.standardError.write(Data("FAIL: \(message)\n".utf8))
        exit(1)
    }
}

@main
struct CollectionChecks {
    static func main() {
        let suite = "com.emwstudio.roost.collection-tests"
        guard let defaults = UserDefaults(suiteName: suite) else {
            FileHandle.standardError.write(Data("FAIL: cannot create isolated defaults\n".utf8))
            exit(1)
        }
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.removePersistentDomain(forName: suite)

        let store = CollectionStore(defaults: defaults)
        require(store.unlockedCount == 0, "a fresh collection must have no unlocks")
        require(!store.isUnlocked(species: "珠颈斑鸠"), "a new species must start locked")
        store.unlock(species: "珠颈斑鸠")
        require(store.isUnlocked(species: "珠颈斑鸠"), "the checked species must be unlocked")
        require(store.unlockedCount == 1, "the first unlock must count once")
        store.unlock(species: "珠颈斑鸠")
        store.unlock(species: "珠颈斑鸠")
        require(store.unlockedCount == 1, "repeated taps must not increase the total")

        let restored = CollectionStore(defaults: defaults)
        require(restored.isUnlocked(species: "珠颈斑鸠"), "a new store instance must restore the checked species")
        require(restored.unlockedCount == 1, "relaunch must preserve the count")
        restored.unlock(species: "麻雀")
        require(restored.unlockedCount == 2, "a different species must have its own unlock")

        print("Collection persistence: all checks passed")
    }
}
