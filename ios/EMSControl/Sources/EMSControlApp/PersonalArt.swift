import SwiftUI
import EMSControlCore

// Cosmetic choices live on this device. They never enter HouseLayout or an EV profile.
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

private struct CarPaint: View {
    let art: PersonalArt
    var body: some View {
        if let car = PaintedLayer.layer("auto-\(art.size)") {
            PaintedLayer(image: car, mask: "paint-\(art.size)", tint: PersonalArt.paints[art.paint])
        }
    }
}

private struct ResidenceImage: View {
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
    @AppStorage(PersonalArt.key) private var saved = ""
    var body: some View {
        let ride = rideNight != nil
        Group {
            if let art = PersonalArt(preview ?? saved), !ride || art.size != 4 {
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

struct AppearanceSettings: View {
    @AppStorage(PersonalArt.key) private var saved = ""
    @State private var draft: String?
    @State private var expanded = false
    @Environment(\.accessibilityReduceMotion) private var reduce
    private var code: String { draft ?? saved }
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
            draft = String(digits)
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
                expanded.toggle()
            } label: {
                HStack {
                    Text(goalText("Uiterlijk aanpassen","Personalise appearance"))
                    Spacer()
                    Image(systemName:expanded ? "chevron.up" : "chevron.down")
                }.frame(minHeight:44)
            }.buttonStyle(.borderless).accessibilityIdentifier("house.appearance")
            if expanded { VStack(alignment:.leading,spacing:12) {
                Text(goalText("Alleen de afbeelding op dit apparaat verandert. Je energieplan blijft gelijk.","Only the illustration on this device changes. Your energy plan stays the same.")).font(.footnote)
                if let image = EnergyHomeView.illustration(at:Date(),sky:nil) {
                    ArtImage(image:image,preview:code)
                        .frame(maxWidth:.infinity, maxHeight:218)
                        .background(LinearGradient(colors:[Color(red:0.2,green:0.32,blue:0.39),Color(red:0.09,green:0.18,blue:0.21)],startPoint:.topLeading,endPoint:.bottomTrailing),
                                    in: RoundedRectangle(cornerRadius:16))
                        .accessibilityHidden(true)
                }
                Toggle(goalText("Zelf kiezen","Custom"),isOn:Binding(get:{ PersonalArt(code) != nil },set:{
                    draft = $0 ? (PersonalArt(saved) == nil ? PersonalArt.initial : saved) : ""
                }))
                .accessibilityIdentifier("house.customArt")
                if PersonalArt(code) != nil { choices }
                if draft != nil {
                    Button(goalText("Bewaar uiterlijk","Save appearance")) { saved=code; draft=nil; expanded=false }
                        .buttonStyle(.borderedProminent).frame(minHeight:44).accessibilityIdentifier("house.saveArt")
                    Button(goalText("Annuleer","Cancel")) { draft=nil; expanded=false }.frame(minHeight:44)
                        .accessibilityIdentifier("house.cancelArt")
                }
            }.animation(reduce ? nil : .easeInOut(duration:0.2),value:code) }
        }.onChange(of:expanded) { _, open in if !open { draft=nil } }
            .sensoryFeedback(.selection,trigger:saved)
    }
}
