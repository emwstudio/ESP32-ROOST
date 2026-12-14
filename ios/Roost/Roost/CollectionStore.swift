import Foundation

final class CollectionStore: ObservableObject {
    @Published private(set) var checkedSpecies: Set<String>
    private let defaults: UserDefaults
    private let key = "checked-species-v1"

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        if let raw = defaults.string(forKey: key),
           let data = raw.data(using: .utf8),
           let saved = try? JSONDecoder().decode([String].self, from: data) {
            checkedSpecies = Set(saved)
        } else {
            checkedSpecies = []
        }
    }

    var unlockedCount: Int { checkedSpecies.count }

    func isUnlocked(species: String) -> Bool {
        checkedSpecies.contains(Self.normalize(species))
    }

    func unlock(species: String) {
        let name = Self.normalize(species)
        guard !name.isEmpty, !checkedSpecies.contains(name) else { return }
        checkedSpecies.insert(name)
        if let data = try? JSONEncoder().encode(checkedSpecies.sorted()),
           let raw = String(data: data, encoding: .utf8) {
            defaults.set(raw, forKey: key)
        }
    }

    private static func normalize(_ species: String) -> String {
        species.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
