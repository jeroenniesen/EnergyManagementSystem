import EMSControlCore
import SwiftUI

private typealias Channel = EnergyFlow.Channel
private typealias Frame = EnergyFlow.Frame

private extension Channel {
    // The exported illustration, Canvas and web SVG all use the same 400 × 252 grid.
    var endpoint: CGPoint {
        switch self {
        case .solar: CGPoint(x: 89, y: 43)
        case .grid: CGPoint(x: 311, y: 43)
        case .battery: CGPoint(x: 64, y: 202)
        case .car: CGPoint(x: 336, y: 202)
        case .home: CGPoint(x: 200, y: 219)
        }
    }

    var pin: CGPoint {
        switch self {
        case .solar: CGPoint(x: 64, y: 43)
        case .grid: CGPoint(x: 336, y: 43)
        default: endpoint
        }
    }

    var color: Color {
        switch self {
        case .solar: themeColor(HexColor("#e5a029"))
        case .grid: themeColor(HexColor("#5596d7"))
        case .battery: themeColor(HexColor("#12a387"))
        case .car: themeColor(HexColor("#ce7498"))
        case .home: themeColor(HexColor("#008974"))
        }
    }
}

// The diagram and the system readings share sign conventions and names.
extension EnergyFlow.Channel {
    var symbol: String {
        switch self {
        case .solar: "sun.max"
        case .grid: "powerplug"
        case .battery: "battery.75percent"
        case .car: "car"
        case .home: "house"
        }
    }

    func label(_ w: Double?) -> String {
        switch self {
        case .solar: return String(localized: "Solar")
        case .grid:
            guard let w, w != 0 else { return String(localized: "Grid") }
            return w > 0 ? String(localized: "To grid") : String(localized: "From grid")
        case .battery:
            guard let w, abs(w) > 50 else { return String(localized: "Battery") }
            return w > 0 ? String(localized: "Charging") : String(localized: "Discharging")
        case .car: return String(localized: "Car")
        case .home: return String(localized: "Home")
        }
    }
}

private extension Channel {
    func detail(_ power: EnergyFlow) -> String {
        guard let w = power[self] else { return String(localized: "No separate reading available.") }
        switch self {
        case .solar: return String(localized: "Power from the solar panels.")
        case .grid:
            if w == 0 { return String(localized: "No grid exchange.") }
            return w > 0 ? String(localized: "Power sent to the grid.") : String(localized: "Power drawn from the grid.")
        case .battery:
            if abs(w) <= 50 { return String(localized: "The battery is idle.") }
            return w > 0 ? String(localized: "The battery is storing energy.") : String(localized: "The battery is supplying power.")
        case .car: return w == 0 ? String(localized: "No charging detected.") : String(localized: "Car charging power.")
        case .home: return power.car == nil ? String(localized: "Home and car combined") : String(localized: "Home consumption excluding car charging.")
        }
    }
}

func flowPower(_ value: Double?) -> String {
    guard let value else { return "—" }
    let watts = abs(value)
    if watts < 1000 { return watts.formatted(.number.precision(.fractionLength(0))) + " W" }
    return (watts / 1000).formatted(.number.precision(.fractionLength(1))) + " kW"
}

private struct EnergyWires: View {
    let power: EnergyFlow
    let motion: Bool
    let theme: EMSTheme
    var includeCar = true
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase

    @State private var pulses: [Channel: EnergyFlow.Pulse] = [:]
    @State private var visible = false

    private func watts(_ channel: Channel) -> Double {
        let value = power[channel] ?? 0
        return channel == .battery && abs(value) <= 50 ? 0 : value
    }

    var body: some View {
        let paused = !visible || !motion || reduceMotion || scenePhase != .active
            || !Channel.allCases.contains { watts($0) != 0 }
        let fps = ProcessInfo.processInfo.isLowPowerModeEnabled ? 30.0 : 60.0
        TimelineView(.animation(minimumInterval: 1 / fps, paused: paused)) { tick in
            Canvas { context, size in
                context.scaleBy(x: size.width / 400, y: size.height / 252)
                context.translateBy(x: 200, y: 154)
                for channel in Channel.allCases where includeCar || channel != .car {
                    let shift = paused ? 0 : pulses[channel]?.offset(at: tick.date.timeIntervalSinceReferenceDate) ?? 0
                    draw(channel, context: context, shift: shift)
                }
                let hub = Path(ellipseIn: CGRect(x: -6, y: -6, width: 12, height: 12))
                context.fill(hub, with: .color(themeColor(HexColor("#077b6b"))))
                context.stroke(hub, with: .color(.white), lineWidth: 2.5)
            }
        }
        .onAppear { visible = true }
        .onDisappear { visible = false }
        .onChange(of: power, initial: true) {
            let time = Date.timeIntervalSinceReferenceDate
            var next = pulses
            for channel in Channel.allCases {
                next[channel, default: .init()].update(watts: watts(channel), at: time)
            }
            pulses = next
        }
        .accessibilityHidden(true)
        .allowsHitTesting(false)
    }

    private func draw(_ channel: Channel, context: GraphicsContext, shift: Double) {
        var ctx = context
        let dx = channel.endpoint.x - 200, dy = channel.endpoint.y - 154
        ctx.rotate(by: .radians(atan2(dy, dx)))
        let w = watts(channel)
        let width = w == 0 ? 1.2 : 2.1 + min(abs(w) / 1000, 6) * 0.32
        let line = Path { p in
            p.move(to: .zero)
            p.addLine(to: CGPoint(x: hypot(dx, dy), y: 0))
        }
        ctx.stroke(line, with: .color(themeColor(theme.panel).opacity(0.78)),
                   style: StrokeStyle(lineWidth: width + 2.6, lineCap: .round))
        ctx.stroke(line, with: .color(w == 0 ? themeColor(theme.muted).opacity(0.55) : channel.color),
                   style: StrokeStyle(lineWidth: width, lineCap: .round, dash: w == 0 ? [3, 5] : []))
        guard w != 0 else { return }
        ctx.stroke(line, with: .color(.white),
                   style: StrokeStyle(lineWidth: width - 0.7, lineCap: .round, dash: [2, 14], dashPhase: shift))
        let distance: CGFloat = switch channel {
        case .solar, .grid: 103
        case .battery, .car: 43
        case .home: 24
        }
        ctx.translateBy(x: distance, y: 0)
        if w < 0 { ctx.rotate(by: .degrees(180)) }
        let arrow = Path { p in
            p.move(to: CGPoint(x: -3, y: -4))
            p.addLine(to: CGPoint(x: 3, y: 0))
            p.addLine(to: CGPoint(x: -3, y: 4))
        }
        ctx.stroke(arrow, with: .color(themeColor(theme.panel)), style: StrokeStyle(lineWidth: 4, lineCap: .round, lineJoin: .round))
        ctx.stroke(arrow, with: .color(themeColor(theme.text)), style: StrokeStyle(lineWidth: 2.1, lineCap: .round, lineJoin: .round))
    }
}

struct EnergyDetail: View {
    let channel: EnergyFlow.Channel
    let power: EnergyFlow
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Label(channel.label(power[channel]) + " · " + flowPower(power[channel]), systemImage: channel.symbol)
                .bold()
            Text(channel.detail(power))
        }
        .font(.subheadline)
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(themeColor(theme.secondaryPanel), in: RoundedRectangle(cornerRadius: 12))
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("energy.detail")
    }
}

/// A small, non-animating copy of the same scene for a vertically stacked plan.
struct TimelineHouse: View {
    let date: Date
    let sky: SkyTimes?
    let power: EnergyFlow
    let theme: EMSTheme
    var includeCar = true

    var body: some View {
        Group {
            if let art = EnergyHomeView.illustration(at: date, sky: sky) {
                Image(uiImage: art).resizable().aspectRatio(400.0 / 252, contentMode: .fit)
                    .overlay { EnergyWires(power: power, motion: false, theme: theme, includeCar: includeCar) }
            } else {
                Image(systemName: "house.fill").font(.title)
            }
        }
        .frame(width: 76, height: 52)
        .accessibilityHidden(true)
    }
}

struct EnergyHomeView: View {
    enum Part { case all, illustration, timeline }
    var part: Part = .all
    var illustrationLimit: CGFloat? = nil
    var chartHere = true
    let snapshot: MobileDashboardSnapshot
    let sky: SkyTimes?
    let simulated: Bool
    let demo: Bool
    let theme: EMSTheme
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.scenePhase) private var scenePhase
    let separateDetail: Bool
    let frames: [EnergyFlow.Frame]
    @Binding var selected: Date?
    @Binding var detail: EnergyFlow.Channel?
    var editGoal: () -> Void = {}
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @AppStorage("energy.motion") private var motion = true
    @Binding var playing: Bool

    private static let illustrations = ["day", "dusk", "night"].reduce(into: [String: UIImage]()) { images, name in
        if let file = Bundle.main.path(forResource: name, ofType: "webp", inDirectory: "home") {
            images[name] = UIImage(contentsOfFile: file)
        }
    }

    static func illustration(at date: Date, sky: SkyTimes?) -> UIImage? {
        let sunrise = sky?.sunrise.flatMap(ISOTimestamp.parse)
            .flatMap { Calendar.current.isDate($0, inSameDayAs: date) ? $0 : nil }
        let phase = SkyPhase.at(date, sunrise: sunrise, sunset: sky?.sunset.flatMap(ISOTimestamp.parse))
        return Self.illustrations[phase == .dawn ? "dusk" : phase.rawValue]
    }

    private var frame: Frame? { frames.first { $0.time == selected } }

    var body: some View {
        let power = frame?.flow ?? EnergyFlow(status: snapshot.status, freshness: snapshot.freshness)
        VStack(alignment: .leading, spacing: 6) {
            if part == .all && !separateDetail { controls }
            if part != .timeline {
                TimelineView(.everyMinute) { tick in
                    HomeScene(power: power, date: selected ?? (demo ? snapshot.generatedAt : tick.date),
                              sky: sky, theme: theme, motion: motion, live: selected == nil,
                              detail: $detail, playing: $playing)
                }
                .frame(maxWidth: illustrationLimit)
                .frame(maxWidth: .infinity)
            }
            if part != .illustration {
                if separateDetail { controls }
                timelineReadings(power)
            }
        }
        .foregroundStyle(themeColor(theme.text))
        // In tabletop the illustration and playback controls are separate views.
        .onChange(of: detail) { playing = false }
        .onChange(of: selected) { if selected == nil { playing = false } }
        .onChange(of: scenePhase) { if scenePhase != .active { playing = false } }
        .onDisappear { playing = false }
        .task(id: playing) {
            while part != .illustration && playing && !Task.isCancelled {
                do { try await Task.sleep(for: .milliseconds(650)) } catch { return }
                guard !Task.isCancelled, playing, let selectedTime = selected,
                      let next = frames.first(where: { $0.time > selectedTime }) else {
                    playing = false
                    return
                }
                selected = next.time
                if selected == frames.last?.time { playing = false }
            }
        }
    }

    @ViewBuilder private func timelineReadings(_ power: EnergyFlow) -> some View {
        // Keep the scrubber still when time-specific labels appear or wrap.
        if let progress = snapshot.batteryPlan.graph.goalProgress {
            GoalSummary(progress: progress, theme: theme, edit: editGoal)
        } else if let goal = snapshot.batteryPlan.graph.chargeGoal {
            GoalCaption(goal: goal)
        }
        if chartHere, frames.count > 1 {
            FlowTimeBar(frames: frames, goal: snapshot.batteryPlan.graph.chargeGoal, selected: selected, pick: { playing = false; selected = $0 })
        }
        if let detail {
            if !separateDetail {
                EnergyDetail(channel: detail, power: power, theme: theme)
            }
        }
        if frames.count > 1 || frame != nil || detail == nil && Channel.allCases.contains(where: { power[$0] == nil }) {
            let price = frame == nil ? snapshot.energyStory.currentPriceEurPerKwh : frame?.price
            HStack(spacing: 6) {
                if frame != nil {
                    Text("Home and car combined")
                } else if detail == nil && Channel.allCases.contains(where: { power[$0] == nil }) {
                    Text("Some readings are outdated or unavailable.")
                } else {
                    Text("Now")
                }
                Spacer(minLength: 0)
                if let price {
                    Text(price.formatted(.currency(code: "EUR")) + "/kWh").monospacedDigit()
                }
            }
            .font(.caption)
        }
    }

    private var controls: some View {
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    timeLabel()
                    playbackButtons(compact: false)
                }
                .buttonStyle(.bordered)
            } else if !reduceMotion || frames.count > 1 || selected != nil {
                // Measure the full, localized row before sharing space. A selected
                // time adds both a longer timestamp and a return-to-now button.
                ViewThatFits(in: .horizontal) {
                    playbackRow(compact: false)
                    playbackRow(compact: true)
                    playbackRow(compact: true, splitTime: true)
                    VStack(alignment: .leading, spacing: 4) {
                        timeLabel()
                        playbackTools(compact: true)
                    }
                }
            } else {
                timeLabel()
            }
        }
        .font(.caption.weight(.semibold))
        .tint(themeColor(theme.accent))
    }

    private func timeLabel(split: Bool = false) -> some View {
        Group {
            if let frame {
                let kind = frame.measured ? String(localized: "Recorded") : String(localized: "Forecast")
                Text(kind + (split ? "\n" : " · ") + frame.time.formatted(.dateTime.weekday(.abbreviated).hour().minute()))
            } else {
                Text(simulated ? "Simulation" : "Now")
            }
        }
        .monospacedDigit()
        .accessibilityIdentifier("energy.timestamp")
    }

    private func playbackRow(compact: Bool, splitTime: Bool = false) -> some View {
        HStack(spacing: 0) {
            timeLabel(split: splitTime).fixedSize()
            Spacer(minLength: 8)
            playbackTools(compact: compact)
        }
    }

    private func playbackTools(compact: Bool) -> some View {
        HStack(spacing: 6) { playbackButtons(compact: compact) }
            .padding(.horizontal, 8)
            .fixedSize()
            .emsControlSurface(theme)
    }

    @ViewBuilder private func playbackButtons(compact: Bool) -> some View {
        if !reduceMotion {
            Button { motion.toggle() } label: {
                Image(systemName: motion ? "waveform.path.ecg" : "minus")
                    .frame(minWidth: 44, minHeight: 44)
            }
            .accessibilityLabel("Flow animation")
            .accessibilityAddTraits(motion ? .isSelected : [])
        }
        if frames.count > 1 {
            Button {
                if !playing, selected == nil || selected == frames.last?.time { selected = frames.first?.time }
                playing.toggle()
            } label: {
                let label = Label(playing ? "Pause" : "Play day", systemImage: playing ? "pause" : "play")
                Group {
                    if compact { label.labelStyle(.iconOnly) } else { label }
                }
                .frame(minWidth: 44, minHeight: 44)
                .contentShape(Rectangle())
            }
            .accessibilityIdentifier("energy.play")
        }
        if selected != nil {
            Button { playing = false; selected = nil } label: {
                Text(compact ? "Now" : "Back to now").frame(minWidth: 44, minHeight: 44)
            }
            .accessibilityLabel("Back to now")
            .accessibilityIdentifier("energy.now")
        }
    }

}

struct HomeScene: View {
    let power: EnergyFlow
    let date: Date
    let sky: SkyTimes?
    let theme: EMSTheme
    let motion: Bool
    let live: Bool
    @Binding var detail: EnergyFlow.Channel?
    @Binding var playing: Bool
    var includeCar = true
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var narrowScene = false
    private var channels: [EnergyFlow.Channel] { Channel.allCases.filter { includeCar || $0 != .car } }

    var body: some View {
        let art = EnergyHomeView.illustration(at: date, sky: sky)
        let showPins = !narrowScene && typeSize <= .xLarge
        if let art {
            illustrated(art, power: power, showPins: showPins)
                .onGeometryChange(for: Bool.self) { $0.size.width < 260 } action: { narrowScene = $0 }
        }
        if !showPins || art == nil { readings(power) }
    }

    private func illustrated(_ art: UIImage, power: EnergyFlow, showPins: Bool) -> some View {
        let phase = SkyPhase.at(Date(), sunrise: sky?.sunrise.flatMap(ISOTimestamp.parse),
                                sunset: sky?.sunset.flatMap(ISOTimestamp.parse))
        let clouds = live && phase == .day ? min(1, max(0, (sky?.cloudCover ?? 0) / 100)) : 0
        return Image(uiImage: art).resizable().aspectRatio(400.0 / 252, contentMode: .fit)
            .saturation(1 - clouds * 0.38).brightness(-clouds * 0.08)
            .accessibilityHidden(true)
            .overlay {
                EnergyWires(power: power, motion: motion, theme: theme, includeCar: includeCar)
                if showPins {
                    GeometryReader { proxy in
                        ForEach(channels, id: \.self) { channel in
                            pin(channel, power)
                                .frame(width: proxy.size.width * 0.31)
                                .position(x: proxy.size.width * channel.pin.x / 400,
                                          y: proxy.size.height * channel.pin.y / 252)
                        }
                    }
                }
            }
    }

    private func readings(_ power: EnergyFlow) -> some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 135))]) {
            ForEach(channels, id: \.self) { channel in pin(channel, power) }
        }
    }

    private func pin(_ channel: Channel, _ power: EnergyFlow) -> some View {
        let label = channel.label(power[channel])
        let value = flowPower(power[channel])
        return Button {
            playing = false
            detail = detail == channel ? nil : channel
        } label: {
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 3) {
                    Image(systemName: channel.symbol).foregroundStyle(channel.color)
                    Text(label).foregroundStyle(themeColor(theme.muted))
                }
                .font(.caption2.weight(.medium))
                .lineLimit(typeSize > .xLarge ? nil : 1)
                .minimumScaleFactor(0.82)
                Text(value).font(.footnote.weight(.bold)).monospacedDigit()
            }
            .padding(.horizontal, 6)
            .padding(.vertical, 4)
            .frame(minWidth: 66, minHeight: 44)
            .background(themeColor(theme.panel), in: RoundedRectangle(cornerRadius: 12))
            .overlay {
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(detail == channel ? themeColor(theme.accent) : themeColor(theme.line),
                                  lineWidth: detail == channel ? 2 : 1)
            }
            .animation(EMSMotion.feedback(reduceMotion), value: detail == channel)
            .shadow(color: .black.opacity(0.07), radius: 3, y: 2)
        }
        .buttonStyle(EMSPressStyle())
        .accessibilityLabel(label)
        .accessibilityValue(value)
        .accessibilityAddTraits(detail == channel ? .isSelected : [])
        .accessibilityIdentifier("energy." + channel.rawValue)
    }
}

struct FlowTimeBar: View {
    let frames: [EnergyFlow.Frame]
    let goal: ChargeGoal?
    let selected: Date?
    let pick: (Date) -> Void
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let theme = scheme == .dark ? EMSTheme.dark : EMSTheme.light
        let index = frames.firstIndex { $0.time == selected }
            ?? frames.firstIndex { !$0.measured } ?? (frames.count - 1)
        let maxSolar = max(1, frames.compactMap { $0.flow.solar.map(abs) }.max() ?? 1)
        VStack(spacing: 2) {
            Canvas { ctx, size in
                let step = size.width / CGFloat(frames.count - 1)
                for (i, frame) in frames.enumerated() {
                    let x = CGFloat(i) * step
                    let h = abs(frame.flow.solar ?? 0) / maxSolar * 42
                    ctx.fill(Path(CGRect(x: x - step / 2, y: 48 - h, width: step, height: h)), with: .color(themeColor(theme.amber).opacity(0.32)))
                    guard i > 0, let previous = frames[i-1].soc, let soc = frame.soc,
                          frame.time.timeIntervalSince(frames[i-1].time) <= 1800 else { continue }
                    if let goal, !goal.points.isEmpty, !frame.measured,
                       let due = goal.due, frame.time <= due { continue }
                    let segment = Path { p in
                        p.move(to: CGPoint(x: x - step, y: 48 - previous * 0.44))
                        p.addLine(to: CGPoint(x: x, y: 48 - soc * 0.44))
                    }
                    ctx.stroke(segment, with: .color(themeColor(theme.accent)),
                               style: StrokeStyle(lineWidth: 2, dash: frame.measured ? [] : [3, 3]))
                }
                if let goal, let due = goal.due {
                    func position(_ date: Date, _ level: Double) -> CGPoint? {
                        guard date >= frames[0].time, let i = frames.firstIndex(where: { $0.time >= date }) else { return nil }
                        let delta = i > 0 ? frames[i].time.timeIntervalSince(frames[i-1].time) : 0
                        let fraction = delta > 0 ? frames[i].time.timeIntervalSince(date) / delta : 0
                        return CGPoint(x: step * (CGFloat(i) - fraction), y: 48 - level * 0.44)
                    }
                    var curve = Path()
                    for point in goal.points {
                        guard let date = ISOTimestamp.parse(point.ts), let soc = point.socPct,
                              let p = position(date, soc) else { continue }
                        if curve.isEmpty { curve.move(to: p) } else { curve.addLine(to: p) }
                    }
                    ctx.stroke(curve, with: .color(themeColor(theme.accent)), style: StrokeStyle(lineWidth: 2, dash: [4, 2]))
                    if let p = position(due, goal.targetSocPct) {
                        let dot = CGRect(x: p.x-3, y: p.y-3, width: 6, height: 6)
                        ctx.stroke(Path(ellipseIn: dot), with: .color(themeColor(theme.text)), lineWidth: 1.5)
                    }
                    if let ready = goal.expected, let p = position(ready, goal.targetSocPct) {
                        ctx.fill(Path(ellipseIn: CGRect(x: p.x-2, y: p.y-2, width: 4, height: 4)),
                                 with: .color(themeColor(theme.accent)))
                    }
                }
                let marker = CGRect(x: step * CGFloat(index) - 1, y: 0, width: 2, height: 50)
                ctx.fill(Path(marker), with: .color(themeColor(theme.text)))
            }
            .frame(height: 50)
            .clipped()
            .overlay {
                FlowScrubber { fraction in
                    pick(frames[Int((fraction * CGFloat(frames.count - 1)).rounded())].time)
                }
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("Select a time")
            .accessibilityValue(frames[index].time.formatted(.dateTime.weekday().hour().minute()))
            .accessibilityIdentifier("energy.time")
            .accessibilityAdjustableAction { direction in
                let next = index + (direction == .increment ? 1 : -1)
                if frames.indices.contains(next) { pick(frames[next].time) }
            }
            HStack {
                Text(frames[0].time.formatted(.dateTime.weekday(.abbreviated).hour().minute()))
                Spacer()
                Text("Solar · Battery")
                Spacer()
                Text(frames[frames.count-1].time.formatted(.dateTime.weekday(.abbreviated).hour().minute()))
            }.font(.caption2).foregroundStyle(themeColor(theme.muted))
        }
    }
}

/// Decide direction *before* recognizing the drag. Ignoring vertical changes in a
/// SwiftUI DragGesture still takes the gesture away from the enclosing ScrollView.
private struct FlowScrubber: UIViewRepresentable {
    let pick: (CGFloat) -> Void

    func makeUIView(context: Context) -> Input {
        Input(frame: .zero)
    }

    func updateUIView(_ view: Input, context: Context) {
        view.pick = pick
    }

    final class Input: UIView, UIGestureRecognizerDelegate {
        var pick: ((CGFloat) -> Void)?

        override init(frame: CGRect) {
            super.init(frame: frame)
            let pan = UIPanGestureRecognizer(target: self, action: #selector(selectTime(_:)))
            pan.delegate = self
            addGestureRecognizer(pan)
            addGestureRecognizer(UITapGestureRecognizer(target: self, action: #selector(selectTime(_:))))
        }

        required init?(coder: NSCoder) { nil }

        override func gestureRecognizerShouldBegin(_ gestureRecognizer: UIGestureRecognizer) -> Bool {
            guard gestureRecognizer.view === self, let pan = gestureRecognizer as? UIPanGestureRecognizer else {
                return super.gestureRecognizerShouldBegin(gestureRecognizer)
            }
            let velocity = pan.velocity(in: self)
            return abs(velocity.x) > abs(velocity.y)
        }

        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer,
                               shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool {
            guard let scroll = other.view as? UIScrollView else { return false }
            return other === scroll.panGestureRecognizer && isDescendant(of: scroll)
        }

        @objc private func selectTime(_ gesture: UIGestureRecognizer) {
            guard bounds.width > 0 else { return }
            pick?(min(1, max(0, gesture.location(in: self).x / bounds.width)))
        }
    }
}


/// The two columns never change meaning when a forecast is selected.
/// Keep this view independent of the playback and battery control bindings.
struct HouseComparison: View {
    let snapshot: MobileDashboardSnapshot
    let frames: [EnergyFlow.Frame]
    let selected: EnergyFlow.Frame?
    let theme: EMSTheme
    private func grid(_ value: Double?) -> String {
        guard let value else { return "—" }
        guard value != 0 else { return flowPower(value) }
        return (value > 0 ? "Export " : "Import ") + flowPower(value)
    }

    private func price(_ value: Double?) -> String {
        value?.formatted(.currency(code: "EUR")) ?? "—"
    }

    private func level(_ value: Double?) -> String {
        EnergyFlow.batteryPercent(value)
    }

    var body: some View {
        let live = EnergyFlow(status: snapshot.status, freshness: snapshot.freshness)
        let next = frames.first { !$0.measured && $0.time > snapshot.generatedAt }
        if let frame = selected ?? next {
            let when = frame.time.formatted(.dateTime.weekday(.abbreviated).hour().minute())
            let current = live.battery == nil ? nil : snapshot.status.socPct ?? snapshot.battery.aggregate?.socPct
            let kind = frame.measured ? String(localized: "Recorded") : String(localized: "Forecast")
            Grid(alignment: .trailing, horizontalSpacing: 8, verticalSpacing: 4) {
                GridRow {
                    Text(kind).gridColumnAlignment(.leading)
                    Text("Now")
                    Text(when)
                }.foregroundStyle(.secondary)
                comparisonRow(String(localized: "Battery"), level(current),
                              level(frame.batteryLevel(goal: snapshot.batteryPlan.graph.chargeGoal)))
                comparisonRow(goalText("Net", "Grid"), grid(live.grid), grid(frame.flow.grid))
                comparisonRow(goalText("Prijs/kWh", "Price/kWh"),
                              price(snapshot.energyStory.currentPriceEurPerKwh), price(frame.price))
            }
            .font(.caption).monospacedDigit()
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 6)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("energy.compare")
        }
    }

    private func comparisonRow(_ title: String, _ current: String, _ other: String) -> some View {
        GridRow {
            Text(title)
            Text(current)
            Text(other).fontWeight(.semibold).foregroundStyle(themeColor(theme.accent))
        }
        .accessibilityElement(children: .combine)
    }
}
