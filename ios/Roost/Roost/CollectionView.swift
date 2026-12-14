import SwiftUI

struct CollectionView: View {
    @EnvironmentObject private var client: APIClient
    @EnvironmentObject private var collection: CollectionStore
    @ObservedObject var store: SnapshotStore
    @State private var catalog: SpeciesCatalog?
    @State private var catalogError: String?
    @State private var selected: CandidateSpecies?

    var body: some View {
        NavigationStack {
            SnapshotStateView(store: store) { snapshot in
                ScrollView {
                    VStack(alignment: .leading, spacing: 20) {
                        HStack(alignment: .bottom) {
                            VStack(alignment: .leading, spacing: 7) {
                                Text("把见过的小鸟，收进图鉴。")
                                    .font(.title2.bold())
                                Text("到访候选 \(snapshot.stats.candidateSpeciesCount) 种 · 已解锁 \(collection.unlockedCount) 种")
                                    .font(.subheadline)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            Image(systemName: "checkmark.seal.fill")
                                .font(.title)
                                .foregroundStyle(RoostTheme.sage)
                        }

                        if let catalogError {
                            Text(catalogError)
                                .font(.footnote)
                                .foregroundStyle(.red)
                        }

                        if snapshot.stats.speciesCounts.isEmpty {
                            RoostEmptyView(title: "等待第一位客人", message: "真实到访后，可以在录像详情中打卡，点亮对应的候选鸟种贴纸。", symbol: "bird")
                        } else {
                            LazyVGrid(columns: [GridItem(.flexible(), spacing: 14), GridItem(.flexible(), spacing: 14)], spacing: 14) {
                                ForEach(candidates(snapshot), id: \.id) { candidate in
                                    Button { selected = candidate } label: {
                                        SpeciesCard(candidate: candidate, unlocked: collection.isUnlocked(species: candidate.name))
                                    }
                                    .buttonStyle(.plain)
                                    .accessibilityLabel("\(candidate.name)，到访 \(candidate.count) 次，\(collection.isUnlocked(species: candidate.name) ? "已解锁" : "未解锁")")
                                }
                            }
                        }

                        VStack(alignment: .leading, spacing: 10) {
                            Text("贴纸：花叔（Huashu）/ huashu-bird-sticker · CC BY 4.0")
                                .font(.caption.weight(.medium))
                            Text("数据采用 MIT 许可。插画主要由 AI 生成，仅用于收藏展示，不作为识别证据。打卡仅保存在当前 iPhone，不进行云同步。")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Link(destination: URL(string: "https://github.com/alchaincyf/huashu-bird-sticker")!) {
                                Label("查看贴纸来源与许可", systemImage: "arrow.up.right")
                                    .font(.caption.weight(.semibold))
                            }
                            .accessibilityIdentifier("sticker-attribution")
                        }
                        .padding(16)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(RoostTheme.paleSage, in: RoundedRectangle(cornerRadius: 16))
                    }
                    .padding(20)
                }
                .refreshable { await store.load(client) }
            }
            .background(RoostTheme.background)
            .navigationTitle("鸟类图鉴")
            .task {
                guard catalog == nil else { return }
                do { catalog = try SpeciesCatalog() }
                catch { catalogError = error.localizedDescription }
            }
            .sheet(item: $selected) { candidate in
                SpeciesDetailSheet(candidate: candidate)
            }
        }
    }

    private func candidates(_ snapshot: Snapshot) -> [CandidateSpecies] {
        snapshot.stats.speciesCounts.map { name, count in
            let latin = snapshot.visits.first(where: { $0.speciesZh == name })?.speciesLatin
            return CandidateSpecies(name: name, count: count, info: catalog?.info(for: name, latin: latin))
        }
        .sorted { $0.count == $1.count ? $0.name < $1.name : $0.count > $1.count }
    }
}

private struct CandidateSpecies: Identifiable, Hashable {
    let name: String
    let count: Int
    let info: StickerInfo?
    var id: String { name }
}

private struct SpeciesCard: View {
    let candidate: CandidateSpecies
    let unlocked: Bool

    var body: some View {
        VStack(spacing: 8) {
            ZStack(alignment: .bottomTrailing) {
                StickerImage(info: candidate.info, size: 145)
                    .saturation(unlocked ? 1 : 0)
                    .opacity(unlocked ? 1 : 0.32)
                Image(systemName: unlocked ? "checkmark.circle.fill" : "lock.fill")
                    .font(.subheadline)
                    .foregroundStyle(unlocked ? RoostTheme.sage : .secondary)
                    .padding(8)
                    .background(RoostTheme.card, in: Circle())
                    .padding(4)
            }
            Text(candidate.info?.zh ?? candidate.name)
                .font(.headline)
                .lineLimit(2)
                .minimumScaleFactor(0.8)
            Text(unlocked ? "已解锁" : "待打卡")
                .font(.caption.weight(.medium))
                .foregroundStyle(unlocked ? RoostTheme.sage : .secondary)
            Text("\(candidate.count) 次真实到访")
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 16)
        .padding(.horizontal, 8)
        .background(RoostTheme.card, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}

private struct StickerImage: View {
    let info: StickerInfo?
    let size: CGFloat

    var body: some View {
        Group {
            if let name = info?.bundledImageName, let image = UIImage(named: name) {
                Image(uiImage: image)
                    .resizable()
                    .scaledToFit()
            } else if let url = info?.remoteImage {
                AsyncImage(url: url) { phase in
                    switch phase {
                    case .success(let image):
                        image.resizable().scaledToFit()
                    case .failure:
                        placeholder
                    default:
                        ProgressView()
                    }
                }
            } else {
                placeholder
            }
        }
        .frame(width: size, height: size)
    }

    private var placeholder: some View {
        Image(systemName: "bird")
            .font(.system(size: size * 0.32, weight: .light))
            .foregroundStyle(RoostTheme.sage)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(RoostTheme.paleSage, in: Circle())
    }
}

private struct SpeciesDetailSheet: View {
    @EnvironmentObject private var collection: CollectionStore
    let candidate: CandidateSpecies

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 18) {
                    StickerImage(info: candidate.info, size: 230)
                        .saturation(collection.isUnlocked(species: candidate.name) ? 1 : 0)
                        .opacity(collection.isUnlocked(species: candidate.name) ? 1 : 0.35)
                    Text(candidate.info?.zh ?? candidate.name)
                        .font(.title.bold())
                    if let info = candidate.info {
                        Text(info.scientificName)
                            .font(.subheadline.italic())
                            .foregroundStyle(.secondary)
                        Text(info.en)
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                    Label(
                        collection.isUnlocked(species: candidate.name) ? "已在当前 iPhone 打卡解锁" : "尚未打卡 · 请从真实到访详情解锁",
                        systemImage: collection.isUnlocked(species: candidate.name) ? "checkmark.seal.fill" : "lock"
                    )
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(RoostTheme.sage)
                    .multilineTextAlignment(.center)
                    Text("共有 \(candidate.count) 次真实到访记录。鸟种仍按模型分析状态区分，打卡不代表人工鉴定。")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                    if let page = candidate.info?.page {
                        Link(destination: page) {
                            Label("查看鸟种资料与插画来源", systemImage: "arrow.up.right")
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(RoostTheme.sage)
                    }
                    Text("贴纸：花叔（Huashu）/ huashu-bird-sticker，CC BY 4.0。插画可能有误，不作为识别证据。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                        .padding(.top, 8)
                }
                .padding(24)
            }
            .background(RoostTheme.background)
            .navigationTitle("鸟种卡片")
            .navigationBarTitleDisplayMode(.inline)
        }
        .presentationDetents([.large])
    }
}
