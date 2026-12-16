import EMSControlCore
import SwiftUI

struct BatteryDaySheet: View {
    let theme: EMSTheme
    @Environment(DashboardStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @Environment(\.locale) private var locale
    @State private var yesterday = false
    @State private var day: BatteryDay?
    @State private var failed = false
    @State private var revision = 0

    var body: some View {
        NavigationStack {
            VStack(spacing: 10) {
                Picker("Day", selection: $yesterday) {
                    Text("Yesterday").tag(true)
                    Text("Today").tag(false)
                }
                .pickerStyle(.segmented)
                .padding(.horizontal)
                if let day {
                    BatteryDayContent(day: day, theme: theme, yesterday: $yesterday)
                        .id(day.date)
                } else if failed {
                    ContentUnavailableView {
                        Label("Day unavailable", systemImage: "calendar.badge.exclamationmark")
                    } description: {
                        Text("Check your connection and EMS version.")
                    } actions: {
                        Button("Try again") { revision += 1 }
                    }
                } else {
                    Spacer()
                    ProgressView()
                    Spacer()
                }
            }
            .background(themeColor(theme.background))
            .navigationTitle("Battery through the day")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { dismiss() }.accessibilityIdentifier("batteryDay.close")
                }
                ToolbarItem(placement: .primaryAction) {
                    Button { revision += 1 } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                }
            }
        }
        .tint(themeColor(theme.accent))
        .presentationDetents([.large])
        .task(id: "\(yesterday)-\(revision)-\(locale.identifier)-\(store.client?.baseURL.absoluteString ?? "")-\(store.demoSessionActive)") {
            day = nil
            failed = false
            let dutch = locale.language.languageCode?.identifier == "nl"
            if store.demoSessionActive {
                day = .demo(yesterday: yesterday, dutch: dutch)
            } else if let client = store.client {
                do {
                    let result = try await client.fetchBatteryDay(yesterday: yesterday, dutch: dutch)
                    guard !Task.isCancelled else { return }
                    if result.duration > 0 && !result.points.isEmpty { day = result }
                    else { failed = true }
                } catch { if !Task.isCancelled { failed = true } }
            } else { failed = true }
        }
    }
}

private func phase(_ key: String) -> LocalizedStringKey {
    switch key {
    case "actual": "Measured"
    case "planned": "Expected"
    case "decision": "Decision"
    case "goal": "Target"
    case "outcome": "Outcome"
    case "advice": "Advice"
    default: "No reading"
    }
}

private func percent(_ value: Double?) -> String {
    guard let value else { return "—" }
    return value.formatted(.number.precision(.fractionLength(0...1))) + "%"
}

private struct BatteryDayContent: View {
    let day: BatteryDay
    let theme: EMSTheme
    @Binding var yesterday: Bool
    @Environment(\.dynamicTypeSize) private var size
    @Environment(DashboardStore.self) private var store
    @State private var minute: Int?
    @State private var specific: Int?
    @State private var more = false

    private var selected: Int { minute ?? day.initial }
    private var index: Int? {
        if let specific { return specific }
        if minute == nil, day.now == nil,
           let i = day.events.firstIndex(where: { $0.kind == "outcome" }) { return i }
        return day.eventIndex(at: selected)
    }
    private var accent: Color { themeColor(theme.accent) }

    private func pick(_ m: Int, event: Int? = nil) {
        minute = m
        specific = event
        more = false
    }

    private func choose(_ i: Int) {
        if day.events.indices.contains(i) { pick(day.events[i].minute, event: i) }
    }

    var body: some View {
        GeometryReader { geo in
            let wide = geo.size.width >= 700 && !size.isAccessibilitySize
            let layout = wide ? AnyLayout(HStackLayout(alignment: .top, spacing: 14))
                : AnyLayout(VStackLayout(alignment: .leading, spacing: 14))
            ScrollView {
                layout {
                    if let point = day.nearest(selected) {
                        graph(point).frame(maxWidth: .infinity)
                    }
                    timeline.frame(maxWidth: .infinity)
                }
                .padding(14)
            }
        }
        .foregroundStyle(themeColor(theme.text))
        .accessibilityIdentifier("batteryDay.content")
    }

    private func graph(_ point: BatteryDay.Point) -> some View {
        let i = index ?? -1
        let previous = i >= 0 && day.events[i].minute < selected ? i : i - 1
        let tariff = point.price.map {
            $0.formatted(.currency(code: "EUR").precision(.fractionLength(2...3))) + "/kWh"
        } ?? "—"
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(point.time).monospacedDigit()
                Text(point.minute == day.now ? "Now" : phase(point.kind))
                Spacer()
                if selected != day.now {
                    Button("Now") {
                        if let now = day.now { pick(now) } else { yesterday = false }
                    }.buttonStyle(.bordered).buttonBorderShape(.capsule)
                }
            }.font(.subheadline.bold()).foregroundStyle(accent)
            let metrics = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading))
                : AnyLayout(HStackLayout())
            metrics {
                Text(percent(point.soc)).font(.title.bold().monospacedDigit())
                Text(tariff).font(.footnote).foregroundStyle(.secondary)
                HStack(spacing: 2) {
                    Button { choose(previous) } label: {
                        Image(systemName: "chevron.left").frame(width: 44, height: 44)
                    }.disabled(previous < 0).accessibilityLabel("Previous decision")
                    Button { choose(i+1) } label: {
                        Image(systemName: "chevron.right").frame(width: 44, height: 44)
                    }.disabled(i+1 >= day.events.count).accessibilityLabel("Next decision")
                }.emsControlSurface(theme, interactive: true)
            }
            if selected == day.now, let snapshot = store.snapshot, !store.demoSessionActive {
                let flow = EnergyFlow(status: snapshot.status, freshness: snapshot.freshness)
                Text("Live · " + meterHeadline(store.isStale ? nil : flow.battery))
                    .font(.subheadline)
            }
            BatteryDayChart(day: day, selected: point, theme: theme) { pick($0) }
                .accessibilityValue(point.time + ", " + percent(point.soc) + ", " + tariff)
            let legend = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading))
                : AnyLayout(HStackLayout(spacing: 9))
            legend {
                Label("Measured", systemImage: "minus").foregroundStyle(accent)
                if day.now != nil {
                    HStack(spacing: 4) {
                        Path { path in
                            path.move(to: CGPoint(x: 0, y: 1))
                            path.addLine(to: CGPoint(x: 16, y: 1))
                        }.stroke(accent, style: StrokeStyle(lineWidth: 2, dash: [4, 2]))
                            .frame(width: 16, height: 2)
                        Text("Forecast")
                    }.foregroundStyle(accent)
                }
                Label("Price", systemImage: "chart.bar.fill").foregroundStyle(themeColor(theme.warningText))
            }.font(.caption)
            Divider()
            if let index {
                let event = day.events[index]
                HStack { Text(event.time); Text(phase(event.kind)) }.font(.caption).foregroundStyle(.secondary)
                Text(event.title).font(.headline)
                Text(event.why).font(.subheadline)
                if !event.detail.isEmpty {
                    let changes = ["sun", "change"].contains(event.icon)
                    let heading: LocalizedStringKey = changes ? "What changed?" : "More detail"
                    DisclosureGroup(heading, isExpanded: $more) {
                        Text(event.detail).frame(maxWidth: .infinity, alignment: .leading)
                    }.font(.subheadline)
                }
            } else {
                Text("No decisions recorded by this time.").font(.subheadline)
            }
            if let goal = day.goal {
                Divider()
                Label(percent(goal.target) + " · " +
                      (goal.nextDay ? String(localized: "Tomorrow") + " " : "") + goal.due,
                      systemImage: "flag.fill").font(.headline).foregroundStyle(accent)
                Text(goal.status).font(.subheadline)
            }
        }
        .dashboardCard(theme)
    }

    private func symbol(_ icon: String) -> String {
        switch icon {
        case "solar_charge", "sun": "sun.max"
        case "goal": "flag"
        case "grid_charge": "bolt"
        case "discharge": "house"
        case "change": "arrow.triangle.2.circlepath"
        case "warning": "exclamationmark.triangle"
        default: "battery.50percent"
        }
    }

    private var timeline: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("EMS decisions").font(.headline)
            if store.demoSessionActive { Text("Demo").font(.caption) }
            else { Text(day.date).font(.caption).foregroundStyle(.secondary) }
            if day.events.isEmpty { Text("No decisions yet.") }
            ForEach(day.events.indices, id: \.self) { i in
                let event = day.events[i]
                let active = index == i
                Button { choose(i) } label: {
                    HStack(alignment: .top, spacing: 10) {
                        VStack(spacing: 2) {
                            Image(systemName: symbol(event.icon)).font(.subheadline)
                                .frame(width: 30, height: 30)
                                .foregroundStyle(active ? themeColor(theme.panel) : accent)
                                .background(active ? accent : themeColor(theme.background), in: Circle())
                            if i < day.events.count - 1 {
                                Rectangle().fill(accent.opacity(0.25)).frame(width: 1.5)
                            }
                        }
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text(event.time).monospacedDigit()
                                Text(phase(event.kind))
                                if let measured = event.measured { Text(percent(measured)) }
                            }.font(.caption).foregroundStyle(.secondary)
                            Text(event.title).font(.subheadline.bold())
                                .foregroundStyle(active ? accent : themeColor(theme.text))
                            Text(event.why).font(.subheadline)
                            if active && !event.detail.isEmpty {
                                Text(event.detail).font(.footnote).foregroundStyle(.secondary)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(9)
                    .background(accent.opacity(active ? 0.11 : 0), in: RoundedRectangle(cornerRadius: 15))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(active ? .isSelected : [])
                .accessibilityIdentifier("batteryDay.event.\(i)")
            }
        }.dashboardCard(theme)
    }
}

/// Both plots share one elapsed-minute domain. No connection across missing quarters.
private struct BatteryDayChart: View {
    let day: BatteryDay
    let selected: BatteryDay.Point
    let theme: EMSTheme
    let pick: (Int) -> Void

    var body: some View {
        GeometryReader { geo in
            let width = max(1, geo.size.width - 44)
            Canvas { context, _ in
                draw(&context, width: width)
            }
            .contentShape(Rectangle())
            .simultaneousGesture(DragGesture(minimumDistance: 0).onChanged { gesture in
                guard abs(gesture.translation.height) <= abs(gesture.translation.width) else { return }
                let m = Int(((gesture.location.x - 36) / width * CGFloat(day.duration)).rounded())
                if let point = day.nearest(m) { pick(point.minute) }
            })
        }
        .frame(height: 228)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Battery level and electricity price")
        .accessibilityIdentifier("batteryDay.chart")
        .accessibilityAdjustableAction { direction in
            guard let i = day.points.firstIndex(where: { $0.minute == selected.minute }) else { return }
            let next = i + (direction == .increment ? 1 : -1)
            if day.points.indices.contains(next) { pick(day.points[next].minute) }
        }
    }

    private func draw(_ ctx: inout GraphicsContext, width: CGFloat) {
        let muted = themeColor(theme.muted), accent = themeColor(theme.accent)
        func x(_ m: Int) -> CGFloat { 36 + width * CGFloat(m) / CGFloat(day.duration) }
        func y(_ pct: Double) -> CGFloat { 134 - CGFloat(pct) * 1.14 }
        func line(_ a: CGPoint, _ b: CGPoint, _ color: Color, _ stroke: CGFloat, dash: [CGFloat] = []) {
            var path = Path()
            path.move(to: a)
            path.addLine(to: b)
            ctx.stroke(path, with: .color(color), style: StrokeStyle(lineWidth: stroke, dash: dash))
        }
        func label(_ text: String, _ left: CGFloat, _ top: CGFloat, anchor: UnitPoint = .leading) {
            ctx.draw(Text(text).font(.system(size: 11)).foregroundColor(muted),
                     at: CGPoint(x: left, y: top), anchor: anchor)
        }
        func dot(_ at: CGPoint, color: Color, r: CGFloat) {
            ctx.fill(Path(ellipseIn: CGRect(x: at.x-r,y: at.y-r,width: 2*r,height: 2*r)), with: .color(color))
        }
        for value in [0,50,100] {
            let h = y(Double(value))
            label("\(value)%", 0, h)
            line(CGPoint(x:36,y:h), CGPoint(x:x(day.duration),y:h), muted.opacity(0.25), 1)
        }
        let prices = day.points.compactMap(\.price)
        let low = min(prices.min() ?? 0, 0), high = max(prices.max() ?? 0, 0)
        func priceY(_ rate: Double) -> CGFloat { 201 - 47 * CGFloat((rate-low)/max(0.00001, high-low)) }
        let zero = priceY(0)
        label("€/kWh", 0, 175)
        line(CGPoint(x:36,y:zero),CGPoint(x:x(day.duration),y:zero),muted.opacity(0.35),1)
        var previous: CGPoint?
        var measured = Path()
        var forecast = Path()
        for point in day.points {
            let left = x(point.minute)
            if point.minute.isMultiple(of: 15) {
                if let price = point.price {
                    let bar = CGRect(x:left,y:min(priceY(price),zero),width:max(1,x(15)-37),
                                     height:abs(priceY(price)-zero))
                    ctx.fill(Path(bar), with: .color(themeColor(theme.amber).opacity(0.75)))
                }
                if ["00:00","06:00","12:00","18:00"].contains(point.time) {
                    label(point.time, left, 217, anchor: point.minute == 0 ? .leading : .center)
                }
                if point.soc == nil { previous = nil }
            }
            if let soc = point.soc {
                let here = CGPoint(x:left,y:y(soc))
                if point.kind == "actual" {
                    if previous == nil { measured.move(to: here) } else { measured.addLine(to: here) }
                    dot(here,color:accent,r:1.3)
                } else {
                    if let previous {
                        if forecast.currentPoint != previous { forecast.move(to: previous) }
                        forecast.addLine(to: here)
                    } else { forecast.move(to: here) }
                }
                previous = here
            }
        }
        ctx.stroke(measured, with: .color(accent), lineWidth: 2.4)
        ctx.stroke(forecast, with: .color(accent), style: StrokeStyle(lineWidth: 2.4, dash: [5,4]))
        label("24:00", x(day.duration), 217, anchor: .trailing)
        let markers = day.events.filter { $0.kind == "goal" || $0.kind == "outcome" }
        for event in markers {
            if let target = event.target {
                let p = CGPoint(x:x(event.minute),y:y(target))
                line(p,CGPoint(x:p.x,y:134),muted,1,dash:[2,3])
                dot(p,color:themeColor(theme.text),r:3)
                if markers.count == 1 {
                    label(percent(target) + " · " + event.time,
                          min(x(day.duration)-40, max(76,p.x)), p.y-10, anchor: .center)
                }
            }
        }
        let mark = x(selected.minute)
        line(CGPoint(x:mark,y:16),CGPoint(x:mark,y:201),themeColor(theme.text),1)
        if let soc = selected.soc {
            dot(CGPoint(x:mark,y:y(soc)),color:themeColor(theme.text),r:5)
            dot(CGPoint(x:mark,y:y(soc)),color:accent,r:3)
        }
    }
}
