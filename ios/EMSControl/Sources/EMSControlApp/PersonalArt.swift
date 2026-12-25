import SwiftUI
import EMSControlCore

// Only the demo and unshared legacy choices use local storage. They never enter HouseLayout or an EV profile.
struct PersonalArt {
    static let key = "ems.art.v1"
    static let initial = "4022"
    static let paints: [Color] = [0xecc790,0xcc7358,0xedf3f2,0x85b99c,0x71a7d6,0x647386].map { rgb in
        Color(red: Double(rgb >> 16) / 255, green: Double((rgb >> 8) & 255) / 255, blue: Double(rgb & 255) / 255)
    }
    let house, wall, size, paint: Int

    init?(_ code: String) {
        let v = code.utf8.map { Int($0) - 48 }
        guard v.count == 4, v.allSatisfy({ (0...5).contains($0) }), v[2] <= 4 else { return nil }
        (house,wall,size,paint) = (v[0],v[1],v[2],v[3])
    }

}

// Reuse the web illustration's paint masks. Multiply preserves shadows and
// reflections while leaving the warm window light and roof untouched.
private struct PaintedLayer: View {
    let image: UIImage
    let mask: String
    let tint: Color

    private static let cache: NSCache<NSString, UIImage> = {
        let cache = NSCache<NSString, UIImage>()
        cache.countLimit = 8
        return cache
    }()

    static func layer(_ name: String) -> UIImage? {
        if let hit = cache.object(forKey: name as NSString) { return hit }
        guard let file = Bundle.main.path(forResource: name, ofType: "webp", inDirectory: "home"),
              let image = UIImage(contentsOfFile: file) else { return nil }
        cache.setObject(image, forKey: name as NSString)
        return image
    }

    var body: some View {
        Image(uiImage: image).resizable()
            .overlay {
                if let finish = Self.layer(mask) {
                    Image(uiImage: finish).renderingMode(.template).resizable()
                        .foregroundStyle(tint).blendMode(.multiply)
                }
            }.compositingGroup()
    }
}

struct CarPaint: View {
    let art: PersonalArt
    var body: some View {
        if let car = PaintedLayer.layer("auto-\(art.size)") {
            PaintedLayer(image: car, mask: "paint-\(art.size)", tint: PersonalArt.paints[art.paint])
        }
    }
}

struct ResidenceImage: View {
    let art: PersonalArt
    let phase: SkyPhase
    let includeCar: Bool
    let fallback: UIImage

    var body: some View {
        let light = phase == .dawn ? "dusk" : phase.rawValue
        if let base = PaintedLayer.layer("house-\(art.house)-\(light)") {
            PaintedLayer(image: base, mask: "walls-\(art.house)", tint: PersonalArt.paints[art.wall])
                .overlay {
                    if includeCar, art.size != 4 {
                        GeometryReader { geo in
                            let unit = geo.size.width / 400
                            CarPaint(art:art)
                                .frame(width:640*0.165*unit,height:277*0.165*unit)
                                .scaleEffect(x:-1,y:1)
                                .rotationEffect(.degrees(-10))
                                .position(x:266*unit,y:143*unit)
                        }
                    }
                }
        } else {
            Image(uiImage: fallback).resizable()
        }
    }
}

struct ArtImage: View {
    let image: UIImage
    var date = Date()
    var sky: SkyTimes?
    var includeCar = true
    var preview: String?
    var rideNight: Bool?
    @Environment(DashboardStore.self) private var store: DashboardStore?
    @AppStorage(PersonalArt.key) private var saved = ""
    var body: some View {
        let ride = rideNight != nil
        Group {
            if let art = PersonalArt(preview ?? store?.snapshot?.appearance?.code ?? saved), !ride || art.size != 4 {
                if let rideNight {
                    if let road = PaintedLayer.layer(rideNight ? "road-night" : "road-day") {
                        Image(uiImage:road).resizable().overlay {
                            CarPaint(art:art)
                                .brightness(rideNight ? -0.07 : 0)
                                .saturation(rideNight ? 1.3 : 1)
                        }
                    } else { Image(uiImage:image).resizable() }
                } else {
                    let phase = SkyPhase.at(date, sunrise: sky?.sunrise.flatMap(ISOTimestamp.parse),
                                            sunset: sky?.sunset.flatMap(ISOTimestamp.parse))
                    ResidenceImage(art:art, phase:phase, includeCar:includeCar, fallback:image)
                }
            } else {
                Image(uiImage:image).resizable()
            }
        }.aspectRatio(ride ? 640.0/277 : 400.0/252, contentMode:.fit)
    }
}

struct AppearanceDraft {
    var draft: String?
    var editingRevision: Int?
    var response: HouseAppearance?
    var reloaded = false
    var busy = false
    var error = ""
    var expanded = false
}

struct AppearanceSettings: View {
    @Environment(DashboardStore.self) private var store
    let home: HouseSnapshot
    @AppStorage(PersonalArt.key) private var local = ""
    @Binding var editor: AppearanceDraft
    @Environment(\.accessibilityReduceMotion) private var reduce
    private var shared: HouseAppearance? {
        [editor.response,editor.reloaded ? nil : home.appearance,store.snapshot?.appearance].compactMap { $0 }.max { $0.revision < $1.revision }
    }
    private var saved: String { shared?.code ?? local }
    private var code: String { editor.draft ?? saved }
    private var revision: Int { shared?.revision ?? 0 }
    private var conflict: Bool { editor.draft != nil && editor.editingRevision != revision }

    private func start(_ value: String) {
        editor.editingRevision = revision
        editor.draft = value
        editor.error = ""
    }
    private func save() async {
        guard !editor.busy, let code = editor.draft, let base = editor.editingRevision, !conflict else { return }
        if store.demoSessionActive { local = code; editor.expanded = false; return }
        guard let client = store.lanClient, !client.isAway else {
            editor.error = goalText("Meld je thuis aan als beheerder.", "Sign in at home as admin.")
            return
        }
        let connection = store.connectionRevision
        editor.busy = true
        defer { if connection == store.connectionRevision { editor.busy = false } }
        do {
            let result = try await client.shareAppearance(home, code:code, revision:base)
            guard connection == store.connectionRevision else { return }
            editor.response = result
            store.receiveAppearance(result)
            local = ""
            editor.expanded = false
        } catch {
            if let fresh = try? await client.houseLayout(), connection == store.connectionRevision,
               (fresh.appearance?.revision ?? 0) != base {
                editor.response = fresh.appearance
                editor.reloaded = true
                store.receiveAppearance(fresh.appearance, authoritative:true)
            } else if connection == store.connectionRevision {
                editor.error = goalText("Niet bewaard. Controleer je verbinding en probeer opnieuw.",
                                      "Not saved. Check your connection and retry.")
            }
        }
    }

    @ViewBuilder private func illustration(_ value: String) -> some View {
        if let image = EnergyHomeView.illustration(at:Date(),sky:nil) {
            ArtImage(image:image,preview:value)
                .frame(maxWidth:.infinity, maxHeight:218)
                .background(Color.secondary.opacity(0.1), in: RoundedRectangle(cornerRadius:16))
                .accessibilityHidden(true)
        }
    }

    private var comparison: some View {
        VStack(alignment:.leading,spacing:10) {
            Text(goalText("Gedeeld huis", "Shared home")).bold()
            illustration(saved)
            Text(conflict ? goalText("Jouw ontwerp", "Your design") : goalText("Op dit apparaat", "On this device")).bold()
            illustration(editor.draft ?? local)
            Button(goalText("Houd het gedeelde huis", "Keep shared home")) {
                local = ""
                editor.draft = nil
            }
            Button(goalText("Bekijk voor je deelt", "Preview before sharing")) { start(editor.draft ?? local) }
        }.buttonStyle(.bordered)
    }

    private var colors: [String] {
        [goalText("Zand","Sand"),"Terracotta",goalText("Wit","White"),goalText("Salie","Sage"),goalText("Blauw","Blue"),goalText("Grafiet","Graphite")]
    }
    private func selection(_ index: Int) -> Binding<Int> {
        Binding {
            guard PersonalArt(code) != nil else { return 0 }
            return Int(Array(code.utf8)[index])-48
        } set: { choice in
            var digits = Array(code)
            guard digits.indices.contains(index) else { return }
            digits[index] = Character(String(choice))
            if editor.draft == nil { editor.editingRevision = revision }
            editor.draft = String(digits)
        }
    }
    private func picker(_ title: String, _ index: Int, _ labels: [String]) -> some View {
        Picker(title, selection:selection(index)) {
            ForEach(labels.indices,id:\.self) { i in Text(labels[i]).tag(i) }
        }.pickerStyle(.menu)
    }
    private func palette(_ title: String, _ index: Int) -> some View {
        let binding = selection(index)
        return VStack(alignment:.leading,spacing:4) {
            Text(title + " · " + colors[binding.wrappedValue]).font(.subheadline)
            LazyVGrid(columns:[GridItem(.adaptive(minimum:44),spacing:4)]) {
                ForEach(0..<6) { i in
                    let selected = binding.wrappedValue == i
                    Button { binding.wrappedValue = i } label: {
                        Circle().fill(PersonalArt.paints[i]).frame(width:26,height:26)
                            .overlay { if selected { Circle().stroke(Color.primary,lineWidth:2).padding(-4) } }
                            .frame(width:44,height:44)
                    }.buttonStyle(.plain).accessibilityLabel(title + " " + colors[i])
                        .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
        }
    }
    private var choices: some View {
        VStack(alignment:.leading) {
            picker(goalText("Woning","Home"),0,[goalText("Appartement","Apartment"),goalText("Rijtjeshuis","Terraced"),
                goalText("Rijtjeshuis (hoek)","End of terrace"),goalText("Vrijstaand (klein)","Detached (small)"),
                goalText("Vrijstaand (middel)","Detached (medium)"),goalText("Vrijstaand (groot)","Detached (large)")])
            palette(goalText("Gevel","Walls"),1)
            picker(goalText("Auto","Car"),2,[goalText("Klein · Hatchback","Small · Hatchback"),goalText("Middel · Fastback","Medium · Fastback"),
                goalText("Groot · Crossover","Large · Crossover"),goalText("Extra groot · SUV","Extra large · SUV"),goalText("Geen auto","No car")])
            if let art = PersonalArt(code), art.size != 4 {
                CarPaint(art:art).aspectRatio(640.0/277,contentMode:.fit)
                    .frame(maxWidth:.infinity,maxHeight:132)
                    .accessibilityHidden(true)
                palette(goalText("Lak","Paint"),3)
            }
        }
    }
    var body: some View {
        VStack(alignment:.leading,spacing:4) {
            Button {
                editor.expanded.toggle()
            } label: {
                HStack {
                    Text(goalText("Uiterlijk aanpassen","Personalise appearance"))
                    Spacer()
                    Image(systemName:editor.expanded ? "chevron.up" : "chevron.down")
                }.frame(minHeight:44)
            }.buttonStyle(.borderless).accessibilityIdentifier("house.appearance")
            if editor.expanded { VStack(alignment:.leading,spacing:12) {
                if store.demoSessionActive {
                    Text(goalText("Voorbeeld op dit apparaat.", "Preview on this device.")).font(.footnote)
                } else {
                    Text(goalText("Iedereen in huis ziet dezelfde afbeelding. Je energieplan blijft gelijk.",
                                  "Everyone at home sees the same illustration. Your energy plan stays the same.")).font(.footnote)
                }
                if conflict || (editor.draft == nil && shared != nil && PersonalArt(local) != nil && local != saved) {
                    comparison
                } else {
                    illustration(code)
                    if shared == nil && editor.draft == nil && PersonalArt(local) != nil && !store.demoSessionActive {
                        Button(goalText("Dit uiterlijk delen","Share this appearance")) { start(local) }
                    }
                    editControls
                }
                if editor.busy { ProgressView() }
                if !editor.error.isEmpty { Text(editor.error).font(.footnote) }
            }.disabled(editor.busy).animation(reduce ? nil : .easeInOut(duration:0.2),value:code) }
        }.onChange(of:editor.expanded) { _, open in if !open { editor.draft=nil; editor.editingRevision=nil; editor.error="" } }
            .sensoryFeedback(.selection,trigger:saved)
    }
    private var editControls: some View {
        VStack(alignment:.leading,spacing:12) {
                Toggle(goalText("Zelf kiezen","Custom"),isOn:Binding(get:{ PersonalArt(code) != nil },set:{
                    start($0 ? (PersonalArt(saved) == nil ? PersonalArt.initial : saved) : "standard")
                }))
                .accessibilityIdentifier("house.customArt")
                if PersonalArt(code) != nil { choices }
                if editor.draft != nil {
                    Button(goalText("Bewaar uiterlijk","Save appearance")) { Task { await save() } }
                        .buttonStyle(.borderedProminent).frame(minHeight:44).accessibilityIdentifier("house.saveArt")
                    Button(goalText("Annuleer","Cancel")) { editor.draft=nil; editor.expanded=false }.frame(minHeight:44)
                        .accessibilityIdentifier("house.cancelArt")
                }
        }
    }
}
