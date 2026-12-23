import SwiftUI
import EMSControlCore

private extension BatteryProgram {
    var title: String {
        switch self {
        case .auto: goalText("Automatisch", "Automatic")
        case .full: goalText("Elke nacht vol", "Full every night")
        case .self: goalText("Eigen stroom eerst", "Own power first")
        case .room: goalText("Minder terugleveren", "Reduce export")
        case .safe: goalText("Extra reserve", "Extra reserve")
        case .trip: goalText("Vakantie", "Vacation")
        case .cheap: goalText("Goedkope stroom", "Cheap power")
        }
    }

    var symbol: String {
        switch self {
        case .auto: "sparkles"
        case .full: "moon.stars"
        case .self: "sun.max"
        case .room: "sunset"
        case .safe: "shield"
        case .trip: "suitcase"
        case .cheap: "eurosign.circle"
        }
    }

    var reason: String {
        switch self {
        case .auto: goalText("Je seizoensplan bepaalt wanneer de batterij laadt.",
                             "Your seasonal plan decides when to charge.")
        case .full: goalText("EMS kiest de goedkoopste uren tussen 23.00 en 07.00, ook als je niets bespaart.",
                             "EMS picks the cheapest hours between 23:00 and 07:00 even without savings.")
        case .self: goalText("Je huis gebruikt eerst je eigen stroom. Een overschot gaat naar de batterij.",
                             "Use your own power first. Surplus power charges the battery.")
        case .room: goalText("Gebruik vannacht opgeslagen stroom tot de minimumreserve. Overdag geldt je seizoensplan.",
                             "Use stored energy down to the reserve overnight. Your seasonal plan applies by day.")
        case .safe: goalText("EMS bewaart vannacht de opgeslagen stroom en laadt zo nodig bij tot je ochtenddoel.",
                             "EMS holds stored power overnight and tops up to your morning target if needed.")
        case .trip: goalText("EMS rekent met het basisverbruik. Bij terugkomst geldt je vorige modus weer.",
                             "EMS assumes base load and restores the previous mode on return.")
        case .cheap: goalText("EMS laadt vannacht alleen onder je prijsgrens. Lagere limieten blijven gelden.",
                              "EMS charges only below your price limit overnight. Lower limits still apply.")
        }
    }

    func label(_ value: Int) -> String {
        let suffix: String
        switch self {
        case .trip: suffix = value == 1 ? goalText("1 dag", "1 day") : String(value) + goalText(" dagen", " days")
        case .cheap: suffix = String(value) + " ct/kWh"
        case .safe: suffix = String(value) + "%"
        default: return title
        }
        return title + " · " + suffix
    }
}

private extension BatteryChoice {
    var summary: String {
        mode.label(value) + " · " + reserve.formatted() + " kWh · "
            + (advice ? goalText("Laadadvies aan", "Advice on") : goalText("Laadadvies uit", "Advice off"))
    }
}

private enum ProgramStep {
    case loading, ready, saving, saved, failed, unknown, conflict
    var retry: Bool { self == .failed || self == .unknown || self == .conflict }
}

struct BatteryProgramView: View {
    @Environment(DashboardStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var size
    let session: InstallationSession
    @State private var response: BatteryOptions?
    @State private var draft: BatteryChoice?
    @State private var step = ProgramStep.loading
    @State private var generation = 0
    @State private var confirm = false
    @State private var revision: String?
    private var winter: Bool { store.snapshot?.strategy?.active == "winter" }

    var body: some View {
        NavigationStack {
            DuoViewport { layout in
                if let response, let draft {
                    content(layout, response, draft)
                } else if step.retry {
                    retry
                } else {
                    ProgressView()
                }
            }
            .navigationTitle(goalText("Batterijmodus", "Battery mode"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(goalText("Sluiten", "Close")) { dismiss() }.disabled(step == .saving)
                }
            }
            .interactiveDismissDisabled(step == .saving)
            .task(id: generation) { await load(generation) }
            .alert(goalText("Controleer je keuze", "Review your choice"), isPresented: $confirm) {
                Button(goalText("Annuleer", "Cancel"), role: .cancel) {}
                Button(goalText("Bevestigen", "Confirm")) { Task { await save() } }
            } message: {
                if let response, let draft {
                    Text(confirmation(response, draft))
                }
            }
        }
    }

    private func confirmation(_ data: BatteryOptions, _ pick: BatteryChoice) -> String {
        var items = [data.saved.summary + " → " + pick.summary]
        if let pct = data.preview.pct {
            items.append(goalText("Verwacht om 07.00 · ", "Expected at 07:00 · ") + String(pct) + "%")
        }
        if let cost = data.preview.cost { items.append(cost.formatted(.currency(code: "EUR"))) }
        if data.trial {
            items.append(goalText("Het proefplan stuurt je batterij niet aan.", "The trial does not control your battery."))
            if pick.advice != data.saved.advice || pick.reserve != data.saved.reserve {
                items.append(goalText("Wijzigingen aan je voorkeuren gelden wel direct.",
                                      "Your preference changes take effect immediately."))
            }
        }
        if pick.mode == .full { items.append(goalText("Dit kan elke nacht extra geld kosten.", "This may cost more every night.")) }
        if data.goal != nil { items.append(goalText("Je eenmalige doel gaat voor.", "Your one-time goal takes priority.")) }
        return items.joined(separator: "\n")
    }

    @ViewBuilder private func content(_ layout: DuoLayout, _ data: BatteryOptions, _ pick: BatteryChoice) -> some View {
        if let table = layout.table {
            table.arrange {
                ScrollView { preview(data, pick).padding() }
            } lower: {
                ScrollView { controls(data, pick, expanded: true).padding() }
            }
        } else if let columns = layout.columns {
            columns.arrange {
                ScrollView { controls(data, pick, expanded: true).padding() }
            } trailing: {
                ScrollView { preview(data, pick).padding() }
            }
        } else {
            GeometryReader { proxy in
                if proxy.size.width >= 660 && !size.isAccessibilitySize {
                    HStack(alignment: .top, spacing: 0) {
                        ScrollView { controls(data, pick, expanded: true).padding() }
                            .frame(width: proxy.size.width * 0.43)
                        ScrollView { preview(data, pick).padding() }
                    }
                } else {
                    ScrollView {
                        VStack(spacing: 16) {
                            controls(data, pick, expanded: false)
                            preview(data, pick)
                        }.padding()
                    }
                }
            }
        }
    }

    private func controls(_ data: BatteryOptions, _ pick: BatteryChoice, expanded: Bool) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(goalText("Actief · ", "Active · ") + data.active.mode.label(data.active.value))
                .font(.subheadline).foregroundStyle(.secondary)
            if expanded {
                ForEach(BatteryProgram.allCases, id: \.self) { mode in
                    Button { select(mode, data, pick) } label: {
                        HStack {
                            Label(mode.title, systemImage: mode.symbol)
                            Spacer()
                            if pick.mode == mode { Image(systemName: "checkmark.circle.fill") }
                        }
                        .padding(.horizontal, 12).frame(minHeight: 48)
                        .background(.tint.opacity(pick.mode == mode ? 0.14 : 0), in: RoundedRectangle(cornerRadius: 16))
                    }
                    .accessibilityAddTraits(pick.mode == mode ? .isSelected : [])
                }
            } else {
                Picker(goalText("Modus", "Mode"), selection: Binding(get: { pick.mode },
                      set: { select($0, data, pick) })) {
                    ForEach(BatteryProgram.allCases, id: \.self) { mode in
                        Label(mode.title, systemImage: mode.symbol).tag(mode)
                    }
                }.pickerStyle(.menu).frame(minHeight: 44)
            }
            if let range = pick.mode.range {
                Text(pick.mode.label(pick.value)).monospacedDigit()
                Slider(value: Binding(get: { Double(pick.value) }, set: { value in
                    var next = pick
                    next.value = Int(value.rounded())
                    choose(next)
                }), in: Double(range.lowerBound)...Double(range.upperBound), step: 1)
                .accessibilityLabel(pick.mode.title).accessibilityValue(pick.mode.label(pick.value))
            }
            DisclosureGroup(goalText("Voorkeuren", "Preferences")) {
                VStack(alignment: .leading, spacing: 12) {
                    Text(goalText("Nachtreserve · ", "Night reserve · ") + pick.reserve.formatted() + " kWh")
                    Slider(value: Binding(get: { pick.reserve }, set: { value in
                        var next = pick
                        next.reserve = value
                        choose(next)
                    }), in: 0...20, step: 0.5)
                    .accessibilityLabel(goalText("Nachtreserve", "Night reserve")).disabled(winter)
                    if winter { Text(goalText("Het winterplan bepaalt de reserve.", "The winter plan manages your reserve.")) }
                    Toggle(goalText("Laadadvies auto", "Car charging advice"), isOn: Binding(get: { pick.advice }, set: { value in
                        var next = pick
                        next.advice = value
                        choose(next)
                    }))
                }.padding(.vertical, 12)
            }
            if !data.history.isEmpty {
                DisclosureGroup(goalText("Eerdere keuzes", "Previous choices")) {
                    ForEach(data.history, id: \.at) { item in
                        Button {
                            choose(item.choice)
                        } label: {
                            VStack(alignment: .leading) {
                                if let date = ISOTimestamp.parse(item.at) {
                                    Text(date.formatted(date: .abbreviated, time: .shortened)).font(.caption)
                                }
                                Text(item.choice.summary).multilineTextAlignment(.leading)
                            }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 8)
                        }
                    }
                }
            }
        }.disabled(step == .saving || step.retry)
    }

    private func preview(_ data: BatteryOptions, _ pick: BatteryChoice) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            if step.retry { retry }
            if data.watch { Text(goalText("Alleen advies", "Watch only")).font(.footnote) }
            BatteryNightCard(data: data, mode: pick.mode)
                .opacity(step == .loading ? 0.55 : 1)
            if data.trial {
                Label(goalText("Proefplan. De batterij blijft werken volgens ", "Trial plan. The battery keeps using ")
                      + data.active.mode.label(data.active.value), systemImage: "info.circle")
            }
            if !data.editable {
                Label(goalText("Alleen lezen. Opslaan vereist beheerdersrechten en bedieningstoestemming.",
                               "Read only. Saving requires an administrator with control permission."), systemImage: "lock")
            } else if step == .saved {
                Text(data.trial ? goalText("Proefplan bewaard", "Trial saved")
                                : goalText("Opgeslagen op de Mac mini", "Saved on the Mac mini")).bold()
                if let last = data.history.first {
                    Button(goalText("Herstel", "Restore")) { choose(last.choice) }
                }
            } else if pick != data.saved && !step.retry {
                Button { confirm = true } label: {
                    Text(data.trial ? goalText("Proefplan bewaren", "Save trial plan") : goalText("Opslaan", "Save"))
                        .frame(maxWidth: .infinity, minHeight: 36)
                }.buttonStyle(.borderedProminent).disabled(step != .ready)
                Button(goalText("Annuleer", "Cancel")) { choose(data.saved) }.disabled(step == .saving)
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    private var retry: some View {
        VStack(alignment: .leading) {
            Text(step == .conflict ? goalText("Het plan is gewijzigd. Vergelijk opnieuw.", "The plan changed. Compare again.")
                : step == .unknown ? goalText("Geen bevestiging ontvangen. Controleer het plan.", "No confirmation received. Check the plan.")
                : goalText("Controleer je verbinding, rechten en EMS-versie.", "Check your connection, access and EMS version."))
            Button(goalText("Haal plan op", "Reload plan")) {
                revision = nil
                step = .loading
                generation += 1
            }.buttonStyle(.bordered)
        }
    }

    private func select(_ mode: BatteryProgram, _ data: BatteryOptions, _ pick: BatteryChoice) {
        guard mode != pick.mode else { return }
        var p = pick
        p.mode = mode
        p.value = data.saved.mode == mode ? data.saved.value : mode.initial
        choose(p)
    }

    private func choose(_ next: BatteryChoice) {
        let samePlan = draft?.mode == next.mode && draft?.value == next.value
        draft = next
        if samePlan && (step == .ready || step == .saved) {
            step = .ready
            return
        }
        step = .loading
        generation += 1
    }

    static var sample: BatteryOptions? {
        #if DEBUG && targetEnvironment(simulator)
        if let json = ProcessInfo.processInfo.environment["EMS_UI_BATTERY_OPTIONS"] {
            return try? JSONDecoder().decode(BatteryOptions.self, from: Data(json.utf8))
        }
        #endif
        return nil
    }

    private func load(_ id: Int) async {
        if store.demoSessionActive, let sample = Self.sample {
            response = sample
            if draft == nil { draft = sample.saved }
            step = .ready
            return
        }
        guard let client = store.client, !store.demoSessionActive else { step = .failed; return }
        let connection = store.connectionRevision
        do {
            if draft != nil { try await Task.sleep(for: .milliseconds(180)) }
            let result = try await client.batteryOptions(draft)
            guard !Task.isCancelled, generation == id, connection == store.connectionRevision else { return }
            if let revision, revision != result.revision { step = .conflict; return }
            if revision == nil && draft != nil { accept(result) }
            revision = result.revision
            response = result
            if draft == nil { draft = result.saved }
            step = .ready
        } catch {
            if !Task.isCancelled && generation == id { step = .failed }
        }
    }

    private func accept(_ result: BatteryOptions) {
        guard session.revision == store.connectionRevision else { return }
        session.data?.accept(["strategy.nightly_full": .bool(result.nightlyFull ?? (result.active.mode == .full)),
                              "battery.night_reserve_kwh": .number(result.saved.reserve)], for: .battery)
        session.data?.accept(["ev.advice_enabled": .bool(result.saved.advice)], for: .car)
    }

    private func save() async {
        guard step == .ready, let client = store.client, !store.demoSessionActive, let draft,
              let revision, response?.editable == true, session.revision == store.connectionRevision else { return }
        let connection = store.connectionRevision
        step = .saving
        do {
            try await client.saveBatteryChoice(draft, revision: revision)
            let result = try await client.batteryOptions()
            guard connection == store.connectionRevision else { return }
            guard draft == result.saved else { step = .conflict; return }
            response = result
            self.revision = result.revision
            step = .saved
            accept(result)
            await store.refresh()
        } catch APIClientError.httpStatus(409) { step = .conflict }
        catch APIClientError.httpStatus(403), APIClientError.httpStatus(422) { step = .failed }
        catch { step = .unknown }
    }
}

private struct BatteryNightCard: View {
    let data: BatteryOptions
    let mode: BatteryProgram
    private var p: BatteryOptions.Forecast { data.preview }
    private static let image = Bundle.main.path(forResource: "night", ofType: "webp", inDirectory: "home")
        .flatMap { UIImage(contentsOfFile: $0) }

    private var headline: String {
        switch p.state {
        case "manual": return goalText("Handmatige bediening gaat voor", "Manual control takes priority")
        case "pending": return goalText("Wachten op nachtprijzen en plangegevens", "Waiting for overnight prices and plan data")
        case "unavailable": return goalText("Batterijgegevens of netlading niet beschikbaar", "Battery data or grid charging unavailable")
        case "limited": return goalText("Door laad- of prijsgrenzen blijft het doel buiten bereik.", "Charging or price limits prevent reaching your goal.")
        default: return p.windows.isEmpty ? goalText("Geen netlading vannacht", "No grid charging tonight")
            : goalText("Laden · ", "Charging · ") + p.windows.joined(separator: ", ")
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 6) {
                    if data.trial {
                        Text(goalText("Proefplan · niet actief", "Trial · inactive")).font(.footnote.bold())
                    }
                    Text(goalText("Om 07.00 uur", "At 07:00")).font(.subheadline)
                    Text(p.pct.map { String($0) + "%" } ?? "—").font(.largeTitle.bold())
                    if let current = data.current.pct, data.trial || p.pct != current {
                        Text(goalText("Huidig plan · ", "Current plan · ") + String(current) + "%").font(.footnote)
                    }
                    if let now = p.soc {
                        Text(goalText("Nu · ", "Now · ") + now.formatted() + "%").font(.caption)
                    }
                }.layoutPriority(1)
                Spacer(minLength: 0)
                if let image = Self.image {
                    Image(uiImage: image).resizable().scaledToFit().frame(maxHeight: 128).accessibilityHidden(true)
                }
            }.foregroundStyle(.white).padding().background(Color(red: 0.1, green: 0.19, blue: 0.27))
            VStack(alignment: .leading, spacing: 10) {
                if let goal = data.goal {
                    Text(goalText("Je eenmalige doel gaat voor · ", "One-time goal first · ") + goal.pct.formatted() + "% · " + goal.time).bold()
                }
                Text(headline).font(.headline)
                if let target = p.target, p.state != "planned" {
                    Text(goalText("Doel · ", "Target · ") + target.formatted() + "%")
                }
                if p.state == "planned", data.goal == nil { Text(mode.reason).foregroundStyle(.secondary) }
                if let points = p.points, points.count > 1 {
                    ProgramChart(points: points, current: data.current.points ?? [])
                }
                if let cost = p.cost, let energy = p.kwh {
                    Divider()
                    LabeledContent(goalText("Uit het net laden", "Grid charging"), value: energy.formatted() + " kWh")
                    LabeledContent(goalText("Laadkosten", "Charging cost"), value: cost.formatted(.currency(code: "EUR")))
                    if let old = data.current.cost, abs(cost-old) >= 0.005 {
                        Text(abs(cost-old).formatted(.currency(code: "EUR")) +
                             (cost > old ? goalText(" meer dan nu gepland", " more than the current plan") : goalText(" minder dan nu gepland", " less than the current plan")))
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }.font(.subheadline).padding()
        }.monospacedDigit().background(Color(uiColor: .secondarySystemGroupedBackground))
            .clipShape(RoundedRectangle(cornerRadius: 22))
    }
}

private struct ProgramChart: View {
    let points: [BatteryOptions.Point]
    let current: [BatteryOptions.Point]
    @State private var selected: Int?
    private var index: Int { min(selected ?? points.count-1, points.count-1) }
    private var compare: Bool {
        current.map(\.time) == points.map(\.time) && zip(current, points).contains { $0.pct != $1.pct }
    }
    private var action: String {
        if index == points.count-1 { return goalText("Einde nachtplan", "End of night plan") }
        let p = points[index]
        if p.buy { return goalText("Laden uit het net", "Charging from the grid") }
        if p.pct > points[index+1].pct { return goalText("De accu levert stroom","Battery supplies power") }
        if p.pct < points[index+1].pct { return goalText("De accu laadt","Battery charges") }
        return goalText("Accustand blijft gelijk","Battery level unchanged")
    }
    private var starts: [Int] {
        points.indices.filter { points[$0].buy && ($0 == 0 || !points[$0-1].buy) }
    }
    private var reading: String {
        let p = points[index]
        return p.time + " · " + p.pct.formatted() + "%" +
            (p.price.map { " · " + $0.formatted(.currency(code: "EUR")) + "/kWh" } ?? "")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(compare ? goalText("Batterij · - - huidig · ▥ prijs", "Battery · - - current · ▥ price")
                         : goalText("Batterij · ▥ prijs", "Battery · ▥ price")).foregroundStyle(.secondary)
            Text(reading).bold()
            Canvas { context, size in
                let w = size.width / CGFloat(points.count-1)
                func path(_ series: [BatteryOptions.Point]) -> Path {
                    Path { p in
                        for (i, point) in series.enumerated() {
                            let xy = CGPoint(x: CGFloat(i)*w, y: 93 - point.pct*0.88)
                            if i == 0 { p.move(to: xy) } else { p.addLine(to: xy) }
                        }
                    }
                }
                let maximum = max(0.001, points.compactMap(\.price).map { abs($0) }.max() ?? 0)
                for (i, point) in points.enumerated() {
                    guard let price = point.price else { continue }
                    let height = 13 * abs(price) / maximum
                    let rect = CGRect(x: CGFloat(i)*w, y: price < 0 ? 111 : 111-height, width: w*0.82, height: height)
                    context.fill(Path(rect), with: .color(point.buy ? .accentColor : .secondary.opacity(0.4)))
                }
                if compare {
                    context.stroke(path(current), with: .color(.secondary), style: StrokeStyle(lineWidth: 1.5, dash: [4,4]))
                }
                context.stroke(path(points), with: .color(.accentColor), lineWidth: 2.5)
                context.fill(Path(CGRect(x: CGFloat(index)*w, y: 0, width: 1.5, height: 111)), with: .color(.primary))
            }
            .frame(height: 126)
            .overlay {
                GeometryReader { geo in
                    Color.clear.contentShape(Rectangle()).simultaneousGesture(DragGesture(minimumDistance: 0).onChanged {
                        let f = min(1, max(0, $0.location.x / max(1, geo.size.width)))
                        selected = Int((f * CGFloat(points.count-1)).rounded())
                    })
                }
            }
            HStack {
                Text(points[0].time)
                Spacer()
                if points.count > 2 {
                    Text(points[points.count/2].time)
                    Spacer()
                }
                Text(points[points.count-1].time)
            }
            Text(action).bold()
            if compare { Text(goalText("Huidig plan · ", "Current plan · ") + current[index].pct.formatted() + "%") }
        }.font(.caption)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(goalText("Batterij per kwartier", "Battery by quarter hour"))
        .accessibilityValue(reading + " · " + action + (compare ? goalText(" · Huidig plan ", " · Current plan ") + current[index].pct.formatted() + "%" : ""))
        .accessibilityAdjustableAction { direction in
            selected = min(points.count-1, max(0, index + (direction == .increment ? 1 : -1)))
        }
        if !starts.isEmpty {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 106))]) {
                ForEach(starts.filter { $0 < points.count - 1 } + [points.count - 1], id: \.self) { i in
                    Button { selected = i } label: {
                        Label(points[i].time, systemImage: i == points.count-1 ? "flag" : "bolt")
                            .frame(minHeight: 34)
                    }.buttonStyle(.bordered)
                        .tint(index == i ? Color.accentColor : Color.secondary)
                        .accessibilityAddTraits(index == i ? .isSelected : [])
                }
            }
        }
    }
}
