import Foundation

struct StickerInfo: Hashable {
    let id: String
    let scientificName: String
    let zh: String
    let en: String
    let page: URL?
    let remoteImage: URL?
    let bundledImageName: String?
}

struct SpeciesCatalog {
    static let revision = "c47e1d03c0255a28884cbb7bc01b57c8702465d9"
    private let entries: [Entry]

    init(data: Data) throws {
        entries = try JSONDecoder().decode(StickerIndex.self, from: data).stickers
    }

    init(bundle: Bundle = .main) throws {
        guard let url = bundle.url(forResource: "stickers", withExtension: "json", subdirectory: "BirdStickers")
            ?? bundle.url(forResource: "stickers", withExtension: "json") else {
            throw CatalogError.missingIndex
        }
        try self.init(data: Data(contentsOf: url))
    }

    func info(for species: String, latin: String?) -> StickerInfo? {
        let name = species.trimmingCharacters(in: .whitespacesAndNewlines)
        let scientific = latin?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard let entry = entries.first(where: {
            $0.zh == name || (!scientific.isEmpty && $0.scientificName.caseInsensitiveCompare(scientific) == .orderedSame)
        }) else { return nil }
        let imagePath = "https://raw.githubusercontent.com/alchaincyf/huashu-bird-sticker/\(Self.revision)/\(entry.file)"
        return StickerInfo(
            id: entry.id,
            scientificName: entry.scientificName,
            zh: entry.zh ?? entry.en ?? entry.scientificName,
            en: entry.en ?? entry.scientificName,
            page: entry.page.flatMap { URL(string: $0) },
            remoteImage: URL(string: imagePath),
            bundledImageName: ["Spilopelia_chinensis", "Passer_montanus"].contains(entry.id) ? entry.id : nil
        )
    }
}

enum CatalogError: LocalizedError {
    case missingIndex

    var errorDescription: String? { "App 中缺少鸟类贴纸索引，请重新安装完整版本。" }
}

private struct StickerIndex: Decodable {
    let stickers: [Entry]
}

private struct Entry: Decodable {
    let id: String
    let scientificName: String
    let en: String?
    let zh: String?
    let file: String
    let page: String?
}
