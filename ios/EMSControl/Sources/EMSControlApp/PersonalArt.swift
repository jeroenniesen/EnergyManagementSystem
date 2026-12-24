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

    private func car(_ context: GraphicsContext) {
        let g = context
        let end: CGFloat = [82,94,105,117][size]
        let h: CGFloat = [32,34,40,44][size]
        g.fill(Path(ellipseIn:CGRect(x:-4,y:-4,width:end+8,height:10)),with:.color(.black.opacity(0.35)))
        g.fill(shape([(0,-7),(0,-19),(10,-h),(end-38,-h),(end-19,-21),(end,-16),(end,-7)]),
               with:.color(Self.paints[paint]))
        let glass = Color(red:0.14,green:0.25,blue:0.33)
        g.fill(shape([(10,-21),(14,4-h),(end-46,4-h),(end-46,-21)]),with:.color(glass))
        g.fill(shape([(end-42,-21),(end-42,4-h),(end-36,4-h),(end-23,-21)]),with:.color(glass))
        g.fill(Path(CGRect(x:0,y:-18,width:8,height:4)),with:.color(.orange))
        g.fill(Path(CGRect(x:end-10,y:-16,width:9,height:4)),with:.color(.white))
        for x in [16,end-17] {
            g.fill(Path(ellipseIn:CGRect(x:x-10,y:-18,width:20,height:20)),with:.color(.black))
            g.fill(Path(ellipseIn:CGRect(x:x-5,y:-13,width:10,height:10)),with:.color(.gray))
        }
    }

    private func shape(_ points: [(CGFloat,CGFloat)]) -> Path {
        var path = Path()
        path.addLines(points.map { CGPoint(x:$0.0,y:$0.1) })
        path.closeSubpath()
        return path
    }

    private func building(_ context: GraphicsContext, _ offset: Int, night: Bool) {
        var g = context
        let w: CGFloat = [122,66,72,76,108,136][house]
        let h: CGFloat = [99,71,71,54,76,86][house]
        g.translateBy(x:176-w/2+CGFloat(offset)*(w+1),y:157-h)
        g.fill(shape([(0,0),(w,0),(w+30,-15),(w+30,h-15),(w,h),(0,h)]),
               with:.color(offset == 0 ? Self.paints[wall] : Color(red:0.57,green:0.66,blue:0.67)))
        g.fill(shape([(w,0),(w+30,-15),(w+30,h-15),(w,h)]),with:.color(.black.opacity(0.31)))
        let rows = house == 0 ? 4 : h > 60 ? 2 : 1
        let cols = house == 0 ? 4 : 3
        let dx = w / CGFloat(cols), dy = h / CGFloat(rows)
        let glass = Color(red:0.20,green:0.34,blue:0.42)
        for i in 0..<(rows*cols) {
            let frame = CGRect(x:6+CGFloat(i%cols)*dx, y:5+CGFloat(i/cols)*dy, width:dx-11, height:dy-10)
            g.fill(Path(roundedRect:frame,cornerRadius:1),with:.color(night ? Color(red:1,green:0.85,blue:0.54) : glass))
        }
        let slate = Color(red:0.14,green:0.26,blue:0.35)
        g.fill(Path(CGRect(x:w/2-7,y:h-24,width:14,height:24)),with:.color(slate))
        g.fill(shape([(-3,0),(28,-16),(w+33,-16),(w+3,0)]),with:.color(glass))
        if house != 0 {
            g.fill(shape([(-3,0),(11,-29),(w+16,-29),(w+33,-16),(w+3,0)]),with:.color(slate))
            g.fill(shape([(-3,0),(11,-29),(w+16,-29),(w+3,0)]),with:.color(glass))
            let solar = shape([(11,-5),(20,-24),(w-2,-24),(w-11,-5)])
            g.fill(solar,with:.color(slate))
            g.stroke(solar,with:.color(.white.opacity(0.6)))
            var line = Path()
            line.move(to:CGPoint(x:16,y:-15));line.addLine(to:CGPoint(x:w-6,y:-15))
            line.move(to:CGPoint(x:w/2,y:-5));line.addLine(to:CGPoint(x:w/2+9,y:-24))
            g.stroke(line,with:.color(.white.opacity(0.6)))
        }
    }

    func draw(_ context: GraphicsContext, in frame: CGSize, night: Bool, ride: Bool, includeCar: Bool) {
        var g = context
        g.scaleBy(x:frame.width/(ride ? 640 : 400),y:frame.height/(ride ? 277 : 252))
        let ground = Color(red:0.23,green:0.4,blue:0.4)
        g.fill(Path(ellipseIn:ride ? CGRect(x:456,y:26,width:64,height:64) : CGRect(x:99,y:27,width:36,height:36)),
               with:.color(night ? .white : Color(red:1,green:0.81,blue:0.46)))
        if ride {
            g.fill(Path(ellipseIn:CGRect(x:23,y:197,width:594,height:50)),with:.color(ground))
            g.fill(Path(roundedRect:CGRect(x:64,y:71,width:48,height:152),cornerRadius:10),with:.color(.gray))
            g.fill(Path(roundedRect:CGRect(x:72,y:83,width:32,height:38),cornerRadius:6),with:.color(.black))
            g.translateBy(x:158,y:218); g.scaleBy(x:3.85,y:3.85)
        } else {
            g.fill(shape([(45,155),(204,95),(352,150),(193,213)]),with:.color(.black.opacity(0.55)))
            g.fill(shape([(45,149),(204,89),(352,144),(193,207)]),with:.color(ground))
            g.fill(shape([(185,167),(275,133),(336,155),(245,189)]),with:.color(.gray))
            if house == 1 || house == 2 { building(g,-1,night:night) }
            building(g,0,night:night)
            if house == 1 { building(g,1,night:night) }
            g.fill(Path(ellipseIn:CGRect(x:67,y:106,width:24,height:50)),with:.color(.teal))
            g.fill(Path(ellipseIn:CGRect(x:85,y:127,width:18,height:34)),with:.color(.mint))
            g.fill(Path(roundedRect:CGRect(x:115,y:145,width:19,height:29),cornerRadius:3),with:.color(.white))
            g.fill(Path(CGRect(x:119,y:151,width:11,height:4)),with:.color(.teal))
            g.translateBy(x:229,y:172); g.scaleBy(x:0.8,y:0.8)
        }
        if includeCar && size != 4 { car(g) }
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
                Canvas { ctx, frame in
                    let phase = SkyPhase.at(date, sunrise: sky?.sunrise.flatMap(ISOTimestamp.parse),
                                            sunset: sky?.sunset.flatMap(ISOTimestamp.parse))
                    art.draw(ctx, in: frame, night: rideNight ?? (phase != .day), ride:ride, includeCar:includeCar)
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
            picker(goalText("Auto","Car"),2,[goalText("Klein","Small"),goalText("Middel","Medium"),
                goalText("Groot","Large"),goalText("Extra groot","Extra large"),goalText("Geen auto","No car")])
            if PersonalArt(code)?.size != 4 { palette(goalText("Lak","Paint"),3) }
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
                    ArtImage(image:image,preview:code).frame(maxHeight:160).accessibilityHidden(true)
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
