import SwiftUI
import EMSControlCore

/// The third main part of Today: every source, and every device, the car, the battery and the
/// grid that used it. The same numbers as the web diagram, as a list that reads on a phone.
struct EnergyDestinationsView: View {
    @Environment(DashboardStore.self) private var store
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize
    let theme: EMSTheme
    /// Counts pull-to-refresh, which also refreshes this block.
    let refresh: Int
    let openCar: () -> Void
    let openPlan: () -> Void

    private static let periods: [PlugPeriod] = [.now, .day, .week]
    @State private var period: PlugPeriod = .day
    @State private var loaded: Loaded?
    @State private var failed = false
    @State private var revision = 0
    @State private var selected: String?
    @State private var expanded = false
    // An older server knows today only.
    @State private var hasPeriods = false

    private struct Loaded {
        let connection: Int
        let period: PlugPeriod
        let at: Date
        let flows: EnergyFlows
        let plugs: PlugReport?
    }

    private var key: String { "\(store.connectionRevision)-\(period.rawValue)-\(revision)-\(refresh)-\(scenePhase == .active)" }

    /// Only what belongs to this home, this tab and this day: yesterday never sits under "today".
    private var current: Loaded? {
        guard let loaded, loaded.connection == store.connectionRevision, loaded.period == period,
              Calendar.current.isDateInToday(loaded.at) else { return nil }
        return loaded
    }

    var body: some View {
        if !store.demoSessionActive, store.client != nil {
            content
                .task(id: key) { await load() }
                .onReceive(NotificationCenter.default.publisher(for: plugUpdated)) { _ in revision += 1 }
                .onReceive(NotificationCenter.default.publisher(for: .NSCalendarDayChanged).receive(on: RunLoop.main)) { _ in
                    revision += 1
                }
        }
    }

    private var content: some View {
        let data = current
        let model = data.flatMap {
            EnergyDestinations(flows: $0.flows, devices: $0.plugs?.devices ?? [],
                               conflict: $0.plugs?.conflict ?? false, expanded: expanded)
        }
        return VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 4) {
                Text(goalText("Waar gaat de energie heen?", "Where does the energy go?"))
                    .font(.headline).accessibilityAddTraits(.isHeader)
                Text(summary(model, loaded: data != nil))
                    .font(.subheadline).foregroundStyle(themeColor(theme.muted))
                    .fixedSize(horizontal: false, vertical: true)
            }
            if hasPeriods {
                Picker(goalText("Periode", "Period"), selection: $period) {
                    Text(goalText("Nu", "Now")).tag(PlugPeriod.now)
                    Text(goalText("Vandaag", "Today")).tag(PlugPeriod.day)
                    Text(goalText("Week", "Week")).tag(PlugPeriod.week)
                }
                .pickerStyle(.segmented)
                .onChange(of: period) { selected = nil }
            }
            if failed && data != nil {
                note(goalText("Bijwerken mislukt. Je ziet de laatste meting.", "Refresh failed. Showing the last reading."))
            }
            if let model {
                sources(model)
                group(goalText("In huis", "In the home"), model.home, model.homeRows, model)
                group(goalText("Voor onderweg", "For the road"), model.car, model.carRows, model)
                group(goalText("Bewaard en teruggeleverd", "Stored and sent back"), model.stored, model.storedRows, model)
                if let text = noteText(model.note) { note(text) }
            }
            if let data { note(coverage(model, plugs: data.plugs)) }
        }
        .monospacedDigit()
        .dashboardCard(theme)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dashboard.energyDestinations")
    }

    private func load() async {
        guard scenePhase == .active, let client = store.client else { return }
        let asked = period
        let connection = store.connectionRevision
        while !Task.isCancelled {
            do {
                async let flowsAnswer = client.fetchEnergyFlows(asked)
                // Without the plugs the rest of the picture still holds.
                async let plugsAnswer = try? client.plugReport(asked)
                let (flows, plugs) = try await (flowsAnswer, plugsAnswer)
                guard !Task.isCancelled, asked == period, connection == store.connectionRevision else { return }
                hasPeriods = flows.period != nil
                if asked != .day && flows.period != asked.rawValue {
                    period = .day
                    return
                }
                loaded = Loaded(connection: connection, period: asked, at: Date(), flows: flows, plugs: plugs)
                failed = false
            } catch {
                guard !Task.isCancelled else { return }
                failed = true
            }
            try? await Task.sleep(for: .seconds(asked == .now || failed ? 60 : 600))
        }
    }

    // MARK: Rows

    private func sources(_ model: EnergyDestinations) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(goalText("Komt van", "Comes from"))
                .font(.subheadline.weight(.semibold)).foregroundStyle(themeColor(theme.muted))
            GeometryReader { space in
                let total = model.sources.reduce(0) { $0 + $1.value }
                let width = max(0, space.size.width - CGFloat(max(0, model.sources.count - 1)) * 2)
                HStack(spacing: 2) {
                    ForEach(model.sources, id: \.source) { part in
                        color(part.source).frame(width: width * CGFloat(part.value / total))
                    }
                }
            }
            .frame(height: 16)
            .clipShape(RoundedRectangle(cornerRadius: 6))
            .accessibilityHidden(true)
            let layout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6)) : AnyLayout(HStackLayout(alignment: .top, spacing: 10))
            layout {
                ForEach(model.sources, id: \.source) { part in
                    VStack(alignment: .leading, spacing: 1) {
                        HStack(spacing: 5) {
                            RoundedRectangle(cornerRadius: 2).fill(color(part.source)).frame(width: 9, height: 9)
                            Text(name(part.source)).fontWeight(.medium)
                        }
                        Text(amount(part.value, model)).foregroundStyle(themeColor(theme.muted))
                    }
                    .font(.subheadline)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }

    @ViewBuilder private func group(_ title: String, _ total: Double, _ rows: [EnergyDestinations.Row],
                                    _ model: EnergyDestinations) -> some View {
        if !rows.isEmpty {
            VStack(alignment: .leading, spacing: 2) {
                HStack {
                    Text(title).fontWeight(.semibold)
                    Spacer(minLength: 8)
                    Text(amount(total, model))
                }
                .font(.subheadline).foregroundStyle(themeColor(theme.muted))
                .accessibilityElement(children: .combine)
                Divider()
                ForEach(rows) { row(for: $0, model) }
                if expanded, model.homeRows == rows,
                   rows.filter({ if case .device = $0.kind { return true } else { return false } }).count > EnergyDestinations.listLimit + 1 {
                    Button(goalText("Minder apparaten tonen", "Show fewer devices")) { expanded = false }
                        .font(.subheadline).frame(minHeight: 44)
                }
            }
        }
    }

    @ViewBuilder private func row(for row: EnergyDestinations.Row, _ model: EnergyDestinations) -> some View {
        let open = selected == row.id
        let folds: Bool = { if case .more = row.kind { return true } else { return false } }()
        Button {
            if folds { expanded = true } else { selected = open ? nil : row.id }
        } label: {
            VStack(alignment: .leading, spacing: 6) {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .firstTextBaseline) {
                        Text(name(row, model)).fontWeight(.medium).fixedSize()
                        Spacer(minLength: 8)
                        Text(value(row, model)).fixedSize()
                    }
                    VStack(alignment: .leading, spacing: 2) {
                        Text(name(row, model)).fontWeight(.medium).multilineTextAlignment(.leading)
                        Text(value(row, model))
                    }
                }
                GeometryReader { space in
                    Capsule().fill(color(row.kind))
                        .frame(width: max(3, space.size.width * CGFloat(row.value / max(model.largestValue, 0.0001))))
                }
                .frame(height: 7)
                .accessibilityHidden(true)
            }
            .padding(.vertical, 8)
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityHint(folds || open ? "" : goalText("Toon uitleg", "Show explanation"))
        if open {
            VStack(alignment: .leading, spacing: 8) {
                Text(explanation(row, model)).fixedSize(horizontal: false, vertical: true)
                if row.kind == .car {
                    Button(goalText("Bekijk laadplan", "View charging plan"), action: openCar).frame(minHeight: 44)
                } else if row.kind == .battery {
                    Button(goalText("Bekijk batterijplan", "View battery plan"), action: openPlan).frame(minHeight: 44)
                }
            }
            .font(.subheadline)
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(themeColor(theme.secondaryPanel), in: RoundedRectangle(cornerRadius: 12))
        }
    }

    private func note(_ text: String) -> some View {
        Text(text).font(.footnote).foregroundStyle(themeColor(theme.muted))
            .fixedSize(horizontal: false, vertical: true)
    }

    // MARK: Words

    private func amount(_ value: Double, _ model: EnergyDestinations) -> String {
        if model.live { return wattText(value) }
        return value.formatted(.number.precision(.fractionLength(value > 0 && value < 0.095 ? 2 : 1))) + " kWh"
    }

    private func share(_ part: Double) -> String {
        part > 0 && part < 0.01 ? "<1%" : "\(Int((part * 100).rounded()))%"
    }

    private func value(_ row: EnergyDestinations.Row, _ model: EnergyDestinations) -> String {
        let text = amount(row.value, model)
        if row.atLeast { return goalText("minstens ", "at least ") + text }
        return row.estimated || (row.kind == .rest && model.note == .loose) ? "≈ " + text : text
    }

    private func name(_ source: EnergyDestinations.Source) -> String {
        switch source {
        case .solar: return goalText("Zon", "Solar")
        case .battery: return goalText("Batterij", "Battery")
        case .grid: return goalText("Net", "Grid")
        }
    }

    private func name(_ row: EnergyDestinations.Row, _ model: EnergyDestinations) -> String {
        switch row.kind {
        case let .device(name): return name + (row.archived ? goalText(" (verwijderd)", " (removed)") : "")
        case let .more(count): return goalText("Nog \(count) apparaten", "\(count) more devices")
        case .rest:
            return model.note == .partial ? goalText("Overig en niet gemeten", "Other and not measured")
                : goalText("Overig in huis", "Other home use")
        case .home: return goalText("In huis", "In the home")
        case .car: return goalText("Auto", "Car")
        case .battery: return goalText("Batterij laden", "Charging the battery")
        case .grid: return goalText("Terug naar net", "Back to the grid")
        }
    }

    private func explanation(_ row: EnergyDestinations.Row, _ model: EnergyDestinations) -> String {
        let solar = share(row.fromSolar)
        switch row.kind {
        case .device:
            var parts = [share(model.home > 0 ? min(1, row.value / model.home) : 0) + goalText(" van het verbruik in huis.", " of home use.")]
            if let cost = row.cost, cost >= 0.005 {
                let money = cost.formatted(.currency(code: "EUR"))
                parts.append(goalText("Dat is ongeveer \(money) tegen de inkoopprijs van dat moment.",
                                      "That is about \(money) at the import price of that moment."))
            }
            if row.estimated { parts.append(goalText("Dit is deels een schatting.", "Part of this is an estimate.")) }
            if row.atLeast {
                parts.append(goalText("Een deel van deze periode is niet gemeten.", "Part of this period was not measured."))
            }
            return parts.joined(separator: " ")
        case .rest:
            return goalText("Hieronder valt alles zonder eigen meting, zoals verlichting en koken.",
                            "This is everything without its own meter, such as lighting and cooking.")
        case .home:
            return model.deviceCount == 0
                ? goalText("Met een slimme stekker zie je welk apparaat dat gebruikt.", "A smart plug shows which device uses it.")
                : goalText("Alles wat het huis gebruikt, zonder auto en batterij.", "Everything the home uses, without the car and battery.")
        case .car:
            let grid = share(row.fromGrid)
            guard row.fromBattery > 0 else {
                return goalText("\(grid) van het net en \(solar) van de zon.", "\(grid) from the grid and \(solar) from solar.")
            }
            let battery = share(row.fromBattery)
            return goalText("\(grid) van het net, \(battery) uit de batterij en \(solar) van de zon.",
                            "\(grid) from the grid, \(battery) from the battery and \(solar) from solar.")
        case .battery:
            return goalText("\(solar) van de zon. Die stroom gebruik je later.", "\(solar) from solar. You use it later.")
        case .grid:
            return goalText("\(solar) hiervan kwam van de zon.", "\(solar) of this came from solar.")
        case .more: return ""
        }
    }

    private func summary(_ model: EnergyDestinations?, loaded: Bool) -> String {
        guard let model else {
            if !loaded {
                return failed ? goalText("De energieverdeling is nu niet op te halen.", "The energy breakdown is unavailable right now.")
                    : goalText("Energie ophalen…", "Loading energy…")
            }
            switch period {
            case .now: return goalText("Er is nu geen recente meting.", "There is no recent reading.")
            case .week: return goalText("Deze week is er nog te weinig gemeten.", "Too little has been measured this week.")
            default: return goalText("Vandaag is er nog te weinig gemeten.", "Too little has been measured today.")
            }
        }
        let used = amount(model.home + model.car, model)
        let both = model.car > 0
        var text: String
        switch period {
        case .now:
            text = both ? goalText("Nu gebruiken huis en auto samen \(used).", "The home and car together use \(used) now.")
                : goalText("Nu gebruikt het huis \(used).", "The home uses \(used) now.")
        case .week:
            text = both ? goalText("Deze week gebruikten huis en auto samen tot nu toe \(used).",
                                   "The home and car together have used \(used) so far this week.")
                : goalText("Deze week gebruikte het huis tot nu toe \(used).", "The home has used \(used) so far this week.")
        default:
            text = both ? goalText("Vandaag gebruikten huis en auto samen tot nu toe \(used).",
                                   "The home and car together have used \(used) so far today.")
                : goalText("Vandaag gebruikte het huis tot nu toe \(used).", "The home has used \(used) so far today.")
        }
        if let top = model.biggest {
            text += " " + goalText("Grootste verbruiker: ", "Biggest user: ") + name(top, model) + ", " + value(top, model) + "."
        }
        return text
    }

    private func coverage(_ model: EnergyDestinations?, plugs: PlugReport?) -> String {
        guard let plugs else {
            return goalText("De apparaten zijn nu niet op te halen.", "The devices are unavailable right now.")
        }
        guard !plugs.devices.isEmpty else {
            return goalText("Met een slimme stekker zie je hier wat één apparaat gebruikt.",
                            "With a smart plug you see here what one device uses.")
        }
        guard let model else { return "" }
        var parts: [String] = []
        if model.deviceShare > 0 {
            let part = share(model.deviceShare)
            parts.append(model.deviceCount == 1
                ? goalText("1 apparaat heeft een eigen meting: \(part) van het verbruik in huis.",
                           "1 device has its own meter: \(part) of home use.")
                : goalText("\(model.deviceCount) apparaten hebben een eigen meting. Samen zijn ze \(part) van het verbruik in huis.",
                           "\(model.deviceCount) devices have their own meter. Together they are \(part) of home use."))
        }
        if !model.silent.isEmpty {
            parts.append(goalText("Geen meting van: ", "No reading from: ") + model.silent.joined(separator: ", ") + ".")
        }
        return parts.joined(separator: " ")
    }

    private func noteText(_ note: EnergyDestinations.Note?) -> String? {
        switch note {
        case .partial:
            return goalText("Sommige stekkers hebben een deel van deze periode niet gemeten. Dat deel zit in de laatste regel van het huis.",
                            "Some plugs did not measure part of this period. That part is in the last line of the home.")
        case .loose:
            return goalText("De metingen van het huis en de stekkers vallen niet overal op dezelfde tijd. Overig is daarom een benadering.",
                            "The home and plug readings do not line up everywhere. Other home use is therefore approximate.")
        case .apart:
            return goalText("Het huis en de stekkers zijn net op een ander moment gemeten. Over een paar minuten kunnen we het huis weer splitsen.",
                            "The home and the plugs were read at different moments. We can split the home again in a few minutes.")
        case .over:
            return goalText("De stekkers meten samen meer dan het hele huis. Daarom splitsen we het huis nu niet. Controleer de stekkers.",
                            "The plugs together measure more than the whole home, so the home is not split now. Check the plugs.")
        case nil: return nil
        }
    }

    // MARK: Colours

    private func color(_ source: EnergyDestinations.Source) -> Color {
        switch source {
        case .solar: return themeColor(theme.amber)
        case .battery: return themeColor(theme.accent)
        case .grid: return themeColor(theme.winter)
        }
    }

    /// Devices share one colour: where the power of a single device came from cannot be measured.
    private func color(_ kind: EnergyDestinations.Kind) -> Color {
        switch kind {
        case .device, .home: return themeColor(theme.muted)
        case .more, .rest: return themeColor(theme.muted).opacity(0.45)
        case .car: return themeColor(theme.car)
        case .battery: return themeColor(theme.accent)
        case .grid: return themeColor(theme.winter)
        }
    }
}
