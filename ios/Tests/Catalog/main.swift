import Foundation

private func require(_ condition: @autoclosure () -> Bool, _ message: String) {
    guard condition() else {
        FileHandle.standardError.write(Data("FAIL: \(message)\n".utf8))
        exit(1)
    }
}

@main
struct CatalogChecks {
    static func main() throws {
        require(CommandLine.arguments.count == 2, "pass the real sticker index path")
        let data = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
        let catalog = try SpeciesCatalog(data: data)
        let dove = catalog.info(for: "珠颈斑鸠", latin: nil)
        require(dove?.id == "Spilopelia_chinensis", "Chinese species name must match the index")
        require(dove?.page?.absoluteString == "https://birdalbum.com/birds/spotted-dove/", "source page must be preserved")
        let sparrow = catalog.info(for: "待复核·麻雀", latin: "Passer montanus")
        require(sparrow?.id == "Passer_montanus", "Latin name must match independently of a review prefix")
        require(catalog.info(for: "待确认鸟种", latin: nil) == nil, "unknown species must not unlock a sticker")
        print("Species catalog: all checks passed")
    }
}
