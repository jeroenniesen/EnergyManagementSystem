import SwiftUI
import EMSControlCore

/// The first pane pairs savings with next steps. Detailed reports remain available below.
struct InsightsView: View {
    @Environment(NotificationRouter.self) private var router
    @Environment(\.dynamicTypeSize) private var typeSize
    @Bindable var store: InsightsStore
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.requestEMSHelp) private var requestHelp
    let notificationsStore: NotificationsStore
    let savingsRequest: Int
    let openActivity: () -> Void
    @State private var showsOpportunities = false
    @State private var showsDetail = false
    @State private var lastSavingsRequest = 0

    private var theme: EMSTheme {
        return colorScheme == .dark ? .dark : .light
    }

    var body: some View {
        NavigationStack {
            ZStack {
                background

                DuoViewport { layout in
                    ScrollViewReader { proxy in
                        Group {
                            if let table = layout.table {
                                table.arrange {
                                    ScrollView { reportOverview(includeHeader: false) }
                                } lower: {
                                    ScrollView {
                                        VStack(alignment: .leading, spacing: 16) {
                                            header
                                            reportBreakdown
                                            reportActions
                                        }
                                        .padding()
                                    }
                                }
                                .accessibilityElement(children: .contain)
                                .accessibilityIdentifier("insights.duo.tabletop")
                            } else if let columns = layout.columns {
                                ScrollView {
                                    columns.arrange {
                                        reportOverview(includeHeader: true)
                                    } trailing: {
                                        VStack(alignment: .leading, spacing: 16) {
                                            reportBreakdown
                                            reportActions
                                        }
                                        .padding()
                                    }
                                    .accessibilityElement(children: .contain)
                                    .accessibilityIdentifier("insights.duo.columns")
                                }
                            } else {
                                ScrollView {
                                    VStack(alignment: .leading, spacing: 16) {
                                        reportHeader
                                        amounts
                                        reportBreakdown
                                        reportActions
                                    }
                                    .padding()
                                }
                            }
                        }
                        .onChange(of: savingsRequest, initial: true) { _, request in
                            guard request > 0, request != lastSavingsRequest else { return }
                            lastSavingsRequest = request
                            proxy.scrollTo("savings", anchor: .top)
                        }
                    }
                }
            }
            .emsDemoBanner()
            .navigationTitle(L("Inzichten", "Insights"))
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button { router.openDay() } label: { Label("My day", systemImage: "calendar") }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button(action: openActivity) { Label("Activity", systemImage: "clock.arrow.circlepath") }
                        .accessibilityIdentifier("personal.activity")
                }
            }
            .navigationBarTitleDisplayMode(.inline)
            .sheet(isPresented: $showsOpportunities) {
                if let client = store.client {
                    OpportunitiesView(client: client)
                }
            }
            .refreshable { await store.refresh() }
            .task(id: store.client?.baseURL) {
                if store.client != nil, store.report == nil, !store.isLoading {
                    await store.refresh()
                }
            }
        }
    }

    private func reportOverview(includeHeader: Bool) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            if includeHeader { header }
            staleNotice
            amounts
        }
        .padding()
    }

    @ViewBuilder private var amounts: some View {
        WeekReviewButton()
        PlugSection(anchor: store.anchor, selectedPeriod: PlugPeriod(rawValue: store.period.rawValue))
            .id(store.anchor + store.period.rawValue)
        if store.report?.flows.hasData == true {
            bill
            if let report = store.report { actBlock(report: report) }
            sinceInstall
        } else {
            emptyReport
        }
    }

    @ViewBuilder private var reportBreakdown: some View {
        if let report = store.report, report.flows.hasData {
            MoneyWherePanel(report: report, period: store.period, theme: theme)
            expensiveMoments(report)
        }
    }

    @ViewBuilder private var reportActions: some View {
        if let report = store.report, report.flows.hasData {
            ScoreExplanationGrid(report: report, previous: store.previousReport,
                                 period: store.period, theme: theme)
            batteryCycles
            detailBlock(report: report)
        }
    }

    @ViewBuilder private var reportHeader: some View {
        header
        staleNotice
    }

    @ViewBuilder private var staleNotice: some View {
        if store.isStale {
            StaleBanner(lastUpdatedAt: store.lastUpdatedAt, theme: theme)
        }
    }

    private var bill: some View {
        BillHeroPanel(finance: store.finance, previous: store.previousFinance,
                      period: store.period, provisional: store.report?.provisional == true,
                      tibber: store.tibberBill, theme: theme)
            .id("savings")
    }

    /// Saved since install + payback range; older servers send nothing.
    @ViewBuilder private var sinceInstall: some View {
        if let since = store.sinceInstall, since.daysCounted > 0 {
            SinceInstallPanel(data: since, theme: theme)
        }
    }

    /// Battery cycles from history; older servers send nothing.
    @ViewBuilder private var batteryCycles: some View {
        if let cycles = store.batteryCycles, cycles.daysCounted > 0 {
            BatteryCyclesPanel(data: cycles, theme: theme)
        }
    }

    @ViewBuilder private var emptyReport: some View {
        if let error = store.errorMessage, store.report == nil {
            MessagePanel(text: L("Dit overzicht kon niet worden geladen. ", "Could not load this report. ") + error,
                         systemImage: "wifi.exclamationmark", theme: theme)
        } else if store.isLoading && store.report == nil {
            ProgressView()
                .frame(maxWidth: .infinity)
                .padding(28)
                .background(themeColor(theme.panel))
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        } else if let report = store.report {
            MessagePanel(text: emptyText, systemImage: "chart.bar.xaxis", theme: theme)
            actBlock(report: report)
        }
    }

    @ViewBuilder private func expensiveMoments(_ report: ReportSnapshot) -> some View {
        if let costs = report.costs, costs.hasPrices {
            MomentsPanel(costs: costs, period: store.period, theme: theme)
        }
    }

    private var emptyText: String {
        switch store.period {
        case .day: L("Nog geen energie gemeten voor deze dag.", "No energy recorded for this day yet.")
        case .week: L("Nog geen energie gemeten voor deze week.", "No energy recorded for this week yet.")
        case .month: L("Nog geen energie gemeten voor deze maand.", "No energy recorded for this month yet.")
        case .year: L("Nog geen energie gemeten voor dit jaar.", "No energy recorded for this year yet.")
        }
    }

    /// Block 4: yearly tips, then all opportunities (the web's former Kansen tab).
    @ViewBuilder
    private func actBlock(report: ReportSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Label(L("Wat je kunt doen", "What you can do"), systemImage: "lightbulb")
                .accessibilityIdentifier("insights.actions")
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))
            if store.client == nil && !(report.costs?.tips.contains { ($0.yearEur ?? 0) >= 1 } ?? false) {
                Text(L("Nog geen tips voor deze periode.", "No tips for this period yet."))
                    .foregroundStyle(.secondary)
            }
            CostTipsList(costs: report.costs, theme: theme)
            if store.client != nil {
                Button {
                    showsOpportunities = true
                } label: {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(L("Alle kansen", "All opportunities"))
                                .font(.subheadline.weight(.semibold))
                            Text(L("Simulaties op je eigen meetdata", "Simulations on your own meter data"))
                                .font(.caption)
                                .foregroundStyle(themeColor(theme.muted))
                        }
                        Spacer()
                        Image(systemName: "chevron.right")
                            .foregroundStyle(themeColor(theme.muted))
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .frame(minHeight: 44)
                .accessibilityIdentifier("insights.allOpportunities")
            }
        }
        .insightsCard(theme)
    }

    /// Block 6: energy in detail — charts, flows, how the saving is calculated, gas. Collapsed.
    @ViewBuilder
    private func detailBlock(report: ReportSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            DisclosureGroup(isExpanded: $showsDetail) {
                VStack(alignment: .leading, spacing: 12) {
                    if !report.series.isEmpty {
                        EnergyBehaviorPanel(report: report, period: store.period, theme: theme)
                    }
                    FlowReportPanel(report: report, theme: theme)
                    if let finance = store.finance {
                        FinanceInsightsPanel(finance: finance, provisional: report.provisional == true, theme: theme)
                        Button(L("Vraag om uitleg", "Ask for an explanation")) {
                            requestHelp(HelpTopic(title: L("Besparing", "Savings"),
                                                  question: L("Hoe wordt mijn besparing berekend?", "How is my saving calculated?"),
                                                  status: report.provisional == true ? "provisional" : nil,
                                                  date: store.lastUpdatedAt))
                        }
                        .buttonStyle(.bordered)
                    }
                    if let gas = report.gas, let m3 = gas.m3 {
                        GasPanel(gas: gas, m3: m3, partial: report.partial == true, theme: theme)
                    }
                }
                .padding(.top, 8)
            } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(L("Energie in detail", "Energy in detail"))
                        .font(.headline)
                        .foregroundStyle(themeColor(theme.text))
                    Text(L("Grafieken, waar elke kWh heen ging, hoe de besparing is berekend",
                           "Charts, where every kWh went, how the saving is calculated"))
                        .font(.caption)
                        .foregroundStyle(themeColor(theme.muted))
                }
            }
            .accessibilityIdentifier("insights.detail")
        }
        .insightsCard(theme)
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            ResidentPicker(title: L("Periode", "Reporting period"), selection: Binding(
                get: { store.period },
                set: { period in Task { await store.setPeriod(period) } }
            ), options: Array(InsightsPeriod.allCases), theme: theme, name: periodTitle)
            .disabled(store.client == nil)

            let periodLabel = Text(reportPeriodLabel(store.report, fallback: store.anchor))
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))
                .frame(maxWidth: .infinity)
            if typeSize.isAccessibilitySize { periodLabel }
            HStack(spacing: 12) {
                Button {
                    Task { await store.movePeriod(direction: -1) }
                } label: {
                    Image(systemName: "chevron.left")
                        .frame(width: 44, height: 44)
                        .emsControlSurface(theme, interactive: true)
                }
                .buttonStyle(.plain)
                .disabled(store.client == nil)
                .accessibilityLabel(L("Vorige periode", "Previous period"))

                if typeSize.isAccessibilitySize { Spacer() } else { periodLabel }

                Button {
                    Task { await store.movePeriod(direction: 1) }
                } label: {
                    Image(systemName: "chevron.right")
                        .frame(width: 44, height: 44)
                        .emsControlSurface(theme, interactive: true)
                }
                .buttonStyle(.plain)
                .disabled(!store.canMoveForward)
                .accessibilityLabel(L("Volgende periode", "Next period"))
            }
        }
        .padding(.horizontal, 4)
        .padding(.vertical, 4)
    }

    private var background: some View {
        LinearGradient(
            colors: [
                themeColor(theme.background),
                themeColor(theme.secondaryPanel).opacity(colorScheme == .dark ? 0.72 : 0.55),
                themeColor(theme.background)
            ],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
        .ignoresSafeArea()
    }
}

// MARK: - Language and shared styling

/// Dutch or English, following the language the app itself runs in. Used for the Insights copy
/// (with interpolated amounts) so both languages stay in this one file, like the web's localized().
private func L(_ nl: String, _ en: String) -> String {
    (Bundle.main.preferredLocalizations.first ?? "en").hasPrefix("nl") ? nl : en
}

private func reportPeriodLabel(_ report: ReportSnapshot?, fallback: String) -> String {
    if report?.period == "week", let dates = report?.weekDates, dates.count == 2 {
        let localDates = dates.compactMap { ISOTimestamp.parse($0 + "T12:00:00Z") }
        if localDates.count == 2 {
            let style = Date.FormatStyle(timeZone: .gmt).day().month(.abbreviated).year()
            return localDates.map { $0.formatted(style) }.joined(separator: " – ")
                + (report?.partial == true ? L(" · tot nu toe", " · so far") : "")
        }
    }
    return report?.label == "Today" ? String(localized: "Today") : report?.label ?? fallback
}

private func periodTitle(_ period: InsightsPeriod) -> String {
    switch period {
    case .day: L("Dag", "Day")
    case .week: L("Kalenderweek", "Calendar week")
    case .month: L("Maand", "Month")
    case .year: L("Jaar", "Year")
    }
}

private func previousName(_ period: InsightsPeriod) -> String {
    switch period {
    case .day: L("gisteren", "yesterday")
    case .week: L("vorige week", "last week")
    case .month: L("vorige maand", "last month")
    case .year: L("vorig jaar", "last year")
    }
}

private extension View {
    func insightsCard(_ theme: EMSTheme) -> some View {
        self
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .residentPanel(theme)
    }
}

// MARK: - Block 1: your bill

/// Homeowner review gap 5: saved since install, and a payback range when the price is known.
private struct SinceInstallPanel: View {
    let data: SinceInstallSnapshot
    let theme: EMSTheme

    private var title: String {
        if data.sinceInstall == true, let day = data.installDate.flatMap(Self.day) {
            return L("Bespaard sinds \(day)", "Saved since \(day)")
        }
        let day = data.since.flatMap(Self.day) ?? ""
        return L("Bespaard sinds EMS meekijkt (\(day))", "Saved since EMS started counting (\(day))")
    }

    private var hasPrice: Bool { data.purchaseKnown ?? (data.purchaseEur != nil) }

    private var paybackLine: String? {
        guard hasPrice, let p = data.payback else { return nil }
        switch p.status {
        case "too_early":
            let n = p.daysNeeded ?? 0
            return n == 1
                ? L("Over 1 dag kan EMS schatten wanneer je batterij is terugverdiend.",
                    "In 1 day EMS can estimate when the battery pays for itself.")
                : L("Over \(n) dagen kan EMS schatten wanneer je batterij is terugverdiend.",
                    "In \(n) days EMS can estimate when the battery pays for itself.")
        case "beyond_lifetime":
            return L("Met de besparing van nu verdient de batterij zich binnen 25 jaar niet terug.",
                     "At today's savings the battery does not pay for itself within 25 years.")
        case "paid_back":
            return L("Je batterij is terugverdiend.", "Your battery has paid for itself.")
        case "not_saving":
            return L("Er is nog geen besparing om een terugverdientijd mee te schatten.",
                     "There are no savings yet to estimate a payback from.")
        default:
            guard let a = p.earliestYear, let b = p.latestYear else { return nil }
            return a == b ? L("Terugverdiend rond \(a)", "Paid back around \(a)")
                : L("Terugverdiend tussen \(a) en \(b)", "Paid back between \(a) and \(b)")
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.subheadline)
                .foregroundStyle(themeColor(theme.muted))
            Text(euro(data.savedEur))
                .font(.title2.bold())
                .monospacedDigit()
                .foregroundStyle(themeColor(theme.text))
                .accessibilityIdentifier("insights.sinceInstall.saved")
            if let line = paybackLine {
                Text(line)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(themeColor(theme.text))
            }
            if !hasPrice {
                Text(L("Vul de aankoopprijs in bij Instellingen → Batterij in EMS om te zien wanneer je batterij is terugverdiend.",
                       "Enter the purchase price under Settings → Battery in EMS to see when the battery pays for itself."))
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.muted))
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .background(themeColor(theme.panel))
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    private static func day(_ iso: String) -> String? {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        guard let d = f.date(from: iso) else { return nil }
        return d.formatted(date: .long, time: .omitted)
    }
}

private struct BillHeroPanel: View {
    let finance: FinanceSnapshot?
    let previous: FinanceSnapshot?
    let period: InsightsPeriod
    let provisional: Bool
    let tibber: TibberBillSnapshot?
    let theme: EMSTheme

    var body: some View {
        if let finance, (finance.totals.daysWithData ?? 0) > 0 {
            let totals = finance.totals
            VStack(alignment: .leading, spacing: 12) {
                if let saved = totals.savedEur {
                    Label(L("Netto bespaard", "Net savings"), systemImage: "wallet.bifold")
                        .foregroundStyle(themeColor(theme.accent)).font(.headline)
                    Text(euro(saved))
                        .font(.largeTitle.bold()).monospacedDigit()
                        .accessibilityIdentifier("insights.saved")
                    if finance.partial == true || provisional {
                        Text(L("Voorlopig bedrag", "Provisional amount")).font(.footnote)
                    }
                }
                if let paid = totals.gridCostEur {
                    LabeledContent(finance.partial == true
                                   ? L("Netkosten tot nu toe", "Grid cost so far")
                                   : L("Stroom via het net", "Grid electricity"), value: euro(paid))
                        .accessibilityIdentifier("insights.bill.paid")
                    if let line = compareLine(paid: paid, partial: finance.partial == true) {
                        Text(line).font(.footnote).foregroundStyle(.secondary)
                    }
                } else {
                    Text(L("Bedragen verschijnen zodra er prijzen bij je meterdata zijn.",
                           "Amounts appear when prices are available for your readings."))
                }
                if let wear = totals.batteryCostEur {
                    LabeledContent(L("Batterijslijtage", "Battery wear"), value: euro(wear))
                }
                if finance.days.contains(where: { $0.exportBasis == "estimate" }) {
                    Text(L("Een deel van de teruglevering is geschat omdat marktprijzen ontbreken.",
                           "Some export credits are estimated because market prices are missing."))
                        .font(.footnote).foregroundStyle(.secondary)
                }
                if let tibber, tibber.hasBilledDays {
                    tibberBlock(tibber)
                }
                if let comparison = tibber?.comparison {
                    BillComparisonView(check: comparison)
                }
                if totals.savedEur != nil {
                    Divider()
                    DisclosureGroup(L("Hoe is dit berekend?", "How is this calculated?")) {
                        VStack(alignment: .leading, spacing: 10) {
                            if let baseline = totals.baselineCostEur ??
                                (period == .day && finance.days.count == 1 ? finance.days.first?.baselineCostEur : nil) {
                                LabeledContent(L("Zonder batterij", "Without a battery"),
                                               value: euro(baseline))
                            }
                            Text(L("We vergelijken je stroomkosten met hetzelfde huis zonder batterij, bij dezelfde opwek en hetzelfde verbruik. Teruglevering telt mee in de netkosten.",
                                   "We compare your costs with the same home without a battery, keeping solar and usage equal. Grid costs include export credits."))
                            if totals.batteryCostEur != nil {
                                Text(L("De slijtage is al van de besparing afgetrokken.",
                                       "The savings already account for battery wear."))
                            }
                        }
                        .font(.footnote)
                        .padding(.top, 8)
                    }
                }
            }
            .font(.subheadline)
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .residentPanel(theme, prominent: true)
        }
    }

    /// Tibber's own billed figures for the same period (same words as the web's TibberBillLine).
    @ViewBuilder private func tibberBlock(_ bill: TibberBillSnapshot) -> some View {
        Divider()
        LabeledContent(L("Volgens Tibber", "According to Tibber"),
                       value: L("\(euro(bill.netEur)) netto", "\(euro(bill.netEur)) net"))
            .accessibilityIdentifier("insights.bill.tibber")
        let n = bill.daysWithData ?? 0
        let of = bill.daysInWindow ?? n
        let through = Self.shortDay(bill.through ?? "") ?? (bill.through ?? "")
        Text(L("\(n) van \(of) \(of == 1 ? "dag" : "dagen"), t/m \(through)",
               "\(n) of \(of) \(of == 1 ? "day" : "days"), through \(through)"))
            .font(.footnote).foregroundStyle(.secondary)
        Text(L("Verbruik \(kwh(bill.importKwh)) (\(euro(bill.costEur))) · teruglevering \(kwh(bill.exportKwh)) (\(euro(bill.profitEur))). Tibbers eigen cijfers, zonder vaste kosten. Ze lopen ongeveer een dag achter.",
               "Used \(kwh(bill.importKwh)) (\(euro(bill.costEur))) · fed in \(kwh(bill.exportKwh)) (\(euro(bill.profitEur))). Tibber's own figures, without fixed fees. They run about a day behind."))
            .font(.footnote).foregroundStyle(.secondary)
    }

    private static func shortDay(_ iso: String) -> String? {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        guard let d = f.date(from: iso) else { return nil }
        return d.formatted(.dateTime.day().month(.abbreviated))
    }

    private func compareLine(paid: Double, partial: Bool) -> String? {
        guard let previous, (previous.totals.daysWithData ?? 0) > 0,
              let before = previous.totals.gridCostEur else { return nil }
        let name = previousName(period)
        if partial {
            let capitalised = name.prefix(1).uppercased() + name.dropFirst()
            return L("\(capitalised) in totaal: \(euro(before))", "\(capitalised) in total: \(euro(before))")
        }
        let diff = ((paid - before) * 100).rounded() / 100
        if diff < 0 { return L("\(euro(-diff)) minder dan \(name)", "\(euro(-diff)) less than \(name)") }
        if diff > 0 { return L("\(euro(diff)) meer dan \(name)", "\(euro(diff)) more than \(name)") }
        return L("even veel als \(name)", "the same as \(name)")
    }
}

// MARK: - Block 2: where the money went

private struct MoneyWherePanel: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    let report: ReportSnapshot
    let period: InsightsPeriod
    let theme: EMSTheme

    var body: some View {
        let rows = (report.costs?.byConsumer ?? []).filter { $0.kwh > 0.05 }
        let gas = report.gas
        if report.costs != nil || gas?.eur != nil || period == .year {
            VStack(alignment: .leading, spacing: 10) {
                Text(L("Kosten per verbruiker", "Cost by consumer"))
                    .font(.headline)
                    .foregroundStyle(themeColor(theme.text))
                if report.costs == nil && period == .year {
                    note(L("Kosten per verbruiker zie je bij dag, week of maand.",
                           "Cost per consumer is shown for a day, week or month."))
                } else if let costs = report.costs, !costs.hasPrices {
                    note(L("Nog geen prijzen voor deze periode — je ziet alleen kWh.",
                           "No prices for this period yet — only kWh are shown."))
                }
                if report.costs?.hasPrices == true {
                    if let value = report.costs?.usedEur {
                        LabeledContent(L("Waarde verbruikte stroom", "Value of electricity used"), value: euro(value))
                            .font(.subheadline)
                    }
                    CostStack(rows: rows)
                }
                ForEach(rows) { row in
                    costRow(color: color(row.key), title: name(row.key),
                            detail: row.key == "base" ? report.costs?.baseLoadW.map { "\(Int($0)) W" } ?? kwh(row.kwh) : kwh(row.kwh),
                            value: row.eur.map { euro($0) } ?? kwh(row.kwh))
                }
                if let gas, let eur = gas.eur, let m3 = gas.m3 {
                    costRow(color: theme.amber, title: L("Gas (verwarming)", "Gas (heating)"),
                            detail: "\(m3.formatted(.number.precision(.fractionLength(0...1)))) m³", value: euro(eur))
                }
                if report.costs?.hasPrices == true {
                    note(L("Deze verdeling gaat over verbruik. Zonnestroom telt als gratis, batterijstroom tegen de laadprijs. Daardoor kan het totaal afwijken van je kosten voor netstroom.",
                           "This breakdown values consumption. Solar is free and battery energy is valued at the charging price. The total can differ from your grid costs."))
                }
            }
            .insightsCard(theme)
        }
    }

    private func name(_ key: String) -> String {
        switch key {
        case "car": L("Auto laden", "Car charging")
        case "base": L("Altijd aan", "Always on")
        default: L("Overig huis", "Rest of the house")
        }
    }

    private func color(_ key: String) -> HexColor {
        switch key {
        case "car": theme.winter
        case "base": theme.accent
        default: theme.text
        }
    }

    private func costRow(color: HexColor, title: String, detail: String, value: String) -> some View {
        let stacked = typeSize > .xLarge
        let layout = stacked ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                             : AnyLayout(HStackLayout(spacing: 10))
        return layout {
            HStack(spacing: 10) {
                Circle().fill(themeColor(color)).frame(width: 10, height: 10)
                Text(title).foregroundStyle(themeColor(theme.text))
            }
            Text(detail).foregroundStyle(themeColor(theme.muted))
            if !stacked { Spacer(minLength: 8) }
            Text(value)
                .font(.subheadline.weight(.semibold))
                .monospacedDigit()
                .foregroundStyle(themeColor(theme.text))
        }
        .font(.subheadline)
        .accessibilityElement(children: .combine)
    }

    private func note(_ text: String) -> some View {
        Text(text)
            .font(.caption)
            .foregroundStyle(themeColor(theme.muted))
            .fixedSize(horizontal: false, vertical: true)
    }

    private struct CostStack: View {
        let rows: [ConsumerCost]
        @Environment(\.colorScheme) private var colorScheme

        var body: some View {
            let theme: EMSTheme = colorScheme == .dark ? .dark : .light
            let total = rows.compactMap(\.eur).reduce(0, +)
            if total > 0 {
                GeometryReader { proxy in
                    HStack(spacing: 0) {
                        ForEach(rows) { row in
                            Rectangle()
                                .fill(themeColor(row.key == "car" ? theme.winter : row.key == "base" ? theme.accent : theme.text))
                                .frame(width: proxy.size.width * (row.eur ?? 0) / total)
                        }
                    }
                }
                .frame(height: 10)
                .clipShape(Capsule())
                .accessibilityHidden(true)
            }
        }
    }
}

// MARK: - Block 3: expensive moments

private struct MomentsPanel: View {
    let costs: ReportCosts
    let period: InsightsPeriod
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(L("Dure momenten", "Expensive moments"))
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))
            if costs.expensiveMoments.isEmpty {
                Text(L("Geen dure momenten: de auto en grote verbruikers draaiden buiten de duurste uren.",
                       "No expensive moments: the car and large loads ran outside the dearest hours."))
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.muted))
            }
            ForEach(costs.expensiveMoments) { moment in
                HStack(spacing: 10) {
                    Capsule()
                        .fill(themeColor(moment.source == "car" ? theme.winter : theme.amber))
                        .frame(width: 4)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(title(moment))
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(themeColor(theme.text))
                        Text(detail(moment))
                            .font(.caption)
                            .foregroundStyle(themeColor(theme.muted))
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .accessibilityElement(children: .combine)
            }
        }
        .insightsCard(theme)
    }

    private func title(_ m: ExpensiveMoment) -> String {
        let when = momentWhen(m)
        let amount = kwh(m.kwh)
        return m.source == "car"
            ? L("\(when) · auto laadde \(amount)", "\(when) · car charged \(amount)")
            : L("\(when) · huis gebruikte \(amount) extra", "\(when) · house used \(amount) extra")
    }

    private func detail(_ m: ExpensiveMoment) -> String {
        var text = L("\(euro(m.eur)) tegen \(euro(m.eurPerKwh)) per kWh.", "\(euro(m.eur)) at \(euro(m.eurPerKwh)) per kWh.")
        if let alt = m.altStart.flatMap(parseISO) {
            var time = alt.formatted(date: .omitted, time: .shortened)
            if let start = parseISO(m.start), !Calendar.current.isDate(alt, inSameDayAs: start) {
                time = "\(alt.formatted(.dateTime.weekday(.abbreviated))) \(time)"
            }
            text += L(" Om \(time) was het \(euro(m.altEur)) geweest.", " At \(time) it would have been \(euro(m.altEur)).")
        }
        return text
    }

    private func momentWhen(_ m: ExpensiveMoment) -> String {
        guard let start = parseISO(m.start), let end = parseISO(m.end) else { return "" }
        let times = "\(start.formatted(date: .omitted, time: .shortened)) – \(end.formatted(date: .omitted, time: .shortened))"
        guard period != .day else { return times }
        return "\(start.formatted(.dateTime.weekday(.abbreviated))) \(times)"
    }
}

private func parseISO(_ text: String) -> Date? {
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime]
    if let date = formatter.date(from: text) { return date }
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return formatter.date(from: text)
}

// MARK: - Block 4: tips with a yearly amount

private struct CostTipsList: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    let costs: ReportCosts?
    let theme: EMSTheme

    var body: some View {
        let tips = (costs?.tips ?? []).filter { ($0.yearEur ?? 0) >= 1 }
        let stacked = typeSize > .xLarge
        let layout = stacked ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
                             : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 10))
        ForEach(tips) { tip in
            layout {
                VStack(alignment: .leading, spacing: 2) {
                    Text(tip.id == "car_later"
                         ? L("Auto laden in de goedkoopste uren", "Charge the car in the cheapest hours")
                         : L("Altijd aan (\(Int(tip.baseLoadW ?? 0)) W) kost je", "Always on (\(Int(tip.baseLoadW ?? 0)) W) costs you"))
                        .font(.subheadline)
                        .foregroundStyle(themeColor(theme.text))
                    Text(hint(tip))
                        .font(.caption)
                        .foregroundStyle(themeColor(theme.muted))
                        .fixedSize(horizontal: false, vertical: true)
                }
                if !stacked { Spacer(minLength: 8) }
                Text(L("≈ \(euroWhole(tip.yearEur ?? 0)) per jaar", "≈ \(euroWhole(tip.yearEur ?? 0)) a year"))
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(themeColor(theme.accent))
                    .multilineTextAlignment(stacked ? .leading : .trailing)
            }
            .accessibilityElement(children: .combine)
        }
    }

    private func hint(_ tip: CostTip) -> String {
        if tip.id == "base_load", let per10 = tip.per10wYearEur {
            return L("Elke 10 W minder scheelt \(euro(per10)) per jaar.", "Every 10 W less saves \(euro(per10)) a year.")
        }
        return L("Geschat uit de dure laadmomenten van deze periode.", "Estimated from this period's expensive charging moments.")
    }
}

// MARK: - Gas (inside "Energie in detail")

private struct GasPanel: View {
    let gas: ReportGas
    let m3: Double
    let partial: Bool
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(partial ? L("Gas (tot nu toe)", "Gas (so far)") : L("Gas", "Gas"))
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(themeColor(theme.text))
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                FlowMetric(title: "m³", value: m3.formatted(.number.precision(.fractionLength(1))), color: theme.amber, theme: theme)
                if let eur = gas.eur {
                    FlowMetric(title: L("Kosten", "Cost"), value: euro(eur), color: theme.amber, theme: theme)
                }
                if let kwhEq = gas.kwhEq {
                    FlowMetric(title: L("Energie-equivalent", "Energy equivalent"), value: kwh(kwhEq), color: theme.amber, theme: theme)
                }
                if let co2 = gas.co2Kg {
                    FlowMetric(title: "CO₂", value: "\(co2.formatted(.number.precision(.fractionLength(1)))) kg", color: theme.amber, theme: theme)
                }
            }
        }
        .padding(12)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }
}

// MARK: - Block 5: how well the system did

/// The score's name, the same as on the web (owner decision 2026-12-13).
private func scoreName(_ score: ReportScore) -> String {
    switch score.key {
    case "self_consumption": L("Eigen energie", "Own energy")
    case "best_price": L("Slim ingekocht", "Smart buying")
    case "co2": L("CO₂ vermeden", "CO₂ avoided")
    default: score.label
    }
}

/// One status word per score band, the same words as the web (scoreCopy.ts captions).
private func scoreCaption(_ score: ReportScore) -> String {
    guard let value = score.value else { return L("Nog niets gemeten", "Nothing logged yet") }
    let band = value >= 75 ? 2 : value >= 45 ? 1 : 0
    switch score.key {
    case "self_consumption":
        return [L("Ruimte voor meer zonnestroom", "Room to use more solar"),
                L("Flink deel zelf opgewekt", "A good share self-made"),
                L("Vooral je eigen zon", "Mostly your own sun")][band]
    case "co2":
        return [L("Leunt op het net", "Leaning on the grid"),
                L("Schoner dan het net", "Cleaner than the grid"),
                L("Nauwelijks fossiele stroom", "Barely any fossil power")][band]
    case "best_price":
        return [L("Op duurdere uren gekocht", "Bought at pricier hours"),
                L("Redelijk ingekocht", "Decent buying"),
                L("Op de goede momenten gekocht", "Bought at the right times")][band]
    default:
        return ""
    }
}

private func headline(for report: ReportSnapshot) -> String? {
    guard let selfSufficiency = report.flows.selfSufficiencyPct else { return nil }
    let ss = selfSufficiency.formatted(.number.precision(.fractionLength(0)))
    let soFar = report.partial == true
    if let co2 = report.scores.first(where: { $0.key == "co2" })?.value {
        let c = co2.formatted(.number.precision(.fractionLength(0)))
        return L("Je draaide \(ss)% op eigen zon + batterij en bespaarde \(c)% van de CO₂ van een huis zonder zonnepanelen\(soFar ? " tot nu toe" : "").",
                 "You ran \(ss)% on your own solar + battery and cut \(c)% of a no-solar home's CO₂\(soFar ? " so far" : "").")
    }
    return L("Je draaide \(ss)% op eigen zon + batterij\(soFar ? " tot nu toe" : "").",
             "You ran \(ss)% on your own solar + battery\(soFar ? " so far" : "").")
}

/// Homeowner review gap 6: equivalent full cycles from history against a typical rating.
private struct BatteryCyclesPanel: View {
    let data: BatteryCyclesSnapshot
    let theme: EMSTheme

    private func num(_ v: Double, _ digits: Int = 1) -> String {
        v.formatted(.number.precision(.fractionLength(0...digits)))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(L("Batterijcycli", "Battery cycles"))
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))
            Text(L("\(num(data.totalEfc)) volle cycli", "\(num(data.totalEfc)) full cycles"))
                .font(.title2.bold())
                .monospacedDigit()
                .foregroundStyle(themeColor(theme.text))
                .accessibilityIdentifier("insights.cycles.total")
            if let avg = data.avgPerDay {
                Text(L("Gemiddeld \(num(avg, 2)) per dag · laatste 30 dagen: \(num(data.last30DaysEfc))",
                       "On average \(num(avg, 2)) a day · last 30 days: \(num(data.last30DaysEfc))"))
                    .font(.subheadline)
                    .foregroundStyle(themeColor(theme.muted))
            }
            if let used = data.warrantyUsed {
                let rated = num(data.warrantyCycles, 0)
                Text(L("\(num(used * 100))% van \(rated) cycli, wat een thuisbatterij doorgaans meegaat",
                       "\(num(used * 100))% of the \(rated) cycles a home battery typically lasts"))
                    .font(.subheadline)
                    .foregroundStyle(themeColor(theme.text))
            }
            if let years = data.yearsToWarranty {
                Text(L("In dit tempo duurt het nog ongeveer \(num(years, 0)) jaar voordat die grens bereikt is.",
                       "At this pace it takes about \(num(years, 0)) more years to reach that."))
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.muted))
            }
            Text(L("Eén volle cyclus = de hele batterij één keer laden en ontladen.",
                   "One full cycle = charging and discharging the whole battery once."))
                .font(.caption)
                .foregroundStyle(themeColor(theme.muted))
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .insightsCard(theme)
    }
}

private struct ScoreExplanationGrid: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    let report: ReportSnapshot
    let previous: ReportSnapshot?
    let period: InsightsPeriod
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(L("Hoe goed je systeem werkte", "How well your system did"))
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))

            if let line = headline(for: report), !line.isEmpty {
                Text(line)
                    .font(.subheadline)
                    .foregroundStyle(themeColor(theme.text))
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("insights.report.headline")
            }

            let layout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
                : AnyLayout(HStackLayout(alignment: .center, spacing: 14))
            ForEach(report.scores) { score in
                layout {
                    if !typeSize.isAccessibilitySize {
                        InsightsScoreRing(score: score, name: scoreName(score), theme: theme)
                            .frame(width: 82)
                    }

                    VStack(alignment: .leading, spacing: 5) {
                        Text(scoreName(score))
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(themeColor(theme.text))
                        if typeSize.isAccessibilitySize, let value = score.value {
                            Text(L("\(Int(value.rounded())) van 100", "\(Int(value.rounded())) out of 100"))
                                .font(.headline.monospacedDigit())
                        }
                        Text(scoreCaption(score))
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(themeColor(theme.accent))
                        if let trend = trend(score) {
                            Text(trend)
                                .font(.caption)
                                .foregroundStyle(themeColor(theme.muted))
                        }
                        if let explanation = score.explanation {
                            Text(NSLocalizedString(explanation, comment: "Energy score explanation"))
                                .font(.footnote)
                                .foregroundStyle(themeColor(theme.muted))
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .padding(12)
                .background(themeColor(theme.secondaryPanel))
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            }
        }
        .insightsCard(theme)
    }

    /// "▲ +6 t.o.v. vorige week", the same chip as the web score cards.
    private func trend(_ score: ReportScore) -> String? {
        guard let previous, previous.flows.hasData, let value = score.value,
              let before = previous.scores.first(where: { $0.key == score.key })?.value else { return nil }
        let diff = Int((value - before).rounded())
        let name = previousName(period)
        if diff > 0 { return L("▲ +\(diff) t.o.v. \(name)", "▲ +\(diff) vs \(name)") }
        if diff < 0 { return L("▼ −\(-diff) t.o.v. \(name)", "▼ −\(-diff) vs \(name)") }
        return L("· gelijk aan \(name)", "· same as \(name)")
    }
}

private struct InsightsScoreRing: View {
    let score: ReportScore
    let name: String
    let theme: EMSTheme

    var body: some View {
        ZStack {
            Circle()
                .stroke(themeColor(theme.line), lineWidth: 8)
            Circle()
                .trim(from: 0, to: min(max((score.value ?? 0) / 100, 0), 1))
                .stroke(themeColor(color), style: StrokeStyle(lineWidth: 8, lineCap: .round))
                .rotationEffect(.degrees(-90))
            Text(score.value.map { "\($0.formatted(.number.precision(.fractionLength(0))))" } ?? "--")
                .font(.caption.weight(.bold))
                .foregroundStyle(themeColor(theme.text))
        }
        .frame(width: 66, height: 66)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(name)
        .accessibilityValue(scoreAccessibilityValue)
    }

    private var color: HexColor {
        guard let value = score.value else { return theme.muted }
        if value >= 75 { return theme.accent }
        if value >= 45 { return theme.amber }
        return theme.winter
    }

    private var scoreAccessibilityValue: String {
        guard let value = score.value else { return L("niet beschikbaar", "not available") }
        return L("\(Int(value.rounded())) van 100", "\(Int(value.rounded())) out of 100")
    }
}

private struct EnergyBehaviorPanel: View {
    @State private var selected = 0.0
    let report: ReportSnapshot
    let period: InsightsPeriod
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(report.partial == true
                 ? L("Hoe je energie zich gedroeg (tot nu toe)", "How your energy behaved (so far)")
                 : L("Hoe je energie zich gedroeg", "How your energy behaved"))
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))

            let index = min(Int(selected), report.series.count - 1)
            BehaviorChart(
                selected: index,
                title: L("Verbruikt door het huis", "Used by the home"),
                buckets: report.series,
                series: [
                    ChartSeries(label: L("Huis", "House"), color: theme.text, values: report.series.map(\.houseKwh)),
                    ChartSeries(label: L("Auto", "Car"), color: theme.winter, values: report.series.map(\.carKwh))
                ],
                theme: theme
            )

            BehaviorChart(
                selected: index,
                title: L("Zon & net", "Solar & grid"),
                buckets: report.series,
                series: [
                    ChartSeries(label: L("Zon", "Solar"), color: theme.amber, values: report.series.map(\.solarKwh)),
                    ChartSeries(label: L("Net in", "Grid in"), color: theme.winter, values: report.series.map(\.gridImportKwh)),
                    ChartSeries(label: L("Net uit", "Grid out"), color: theme.muted, values: report.series.map { -$0.gridExportKwh })
                ],
                theme: theme
            )
            if report.series.count > 1 {
                let sample = report.series[index]
                Slider(value: $selected, in: 0...Double(report.series.count - 1), step: 1)
                    .accessibilityLabel("Choose time")
                if let date = ISOTimestamp.parse(sample.start) {
                    Text(date, format: .dateTime.day().month().hour().minute()).bold()
                } else { Text(sample.start).bold() }
                if sample.samples > 0 {
                    LabeledContent("House", value: kwh(sample.houseKwh))
                    LabeledContent("Car", value: kwh(sample.carKwh))
                    LabeledContent("Solar", value: kwh(sample.solarKwh))
                    LabeledContent("Grid in", value: kwh(sample.gridImportKwh))
                    LabeledContent("Grid out", value: kwh(sample.gridExportKwh))
                } else { Text("No readings for this time") }
            }
        }
        .padding(16)
        .background(themeColor(theme.panel))
        .clipShape(RoundedRectangle(cornerRadius: 16))
    }
}

private struct ChartSeries: Identifiable {
    let label: String
    let color: HexColor
    let values: [Double]
    var id: String { label }
}

private struct BehaviorChart: View {
    let selected: Int
    let title: String
    let buckets: [ReportSeriesBucket]
    let series: [ChartSeries]
    let theme: EMSTheme

    // Per-bucket sample counts: a bucket with 0 samples is a gap (missing/future) and must NOT be
    // drawn as a zero. Mirrors the web `EnergyBehavior.tsx`.
    private var samples: [Int] { buckets.map(\.samples) }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.caption.weight(.semibold))
                .foregroundStyle(themeColor(theme.muted))

            GeometryReader { proxy in
                ZStack {
                    grid(size: proxy.size)
                    Rectangle().fill(themeColor(theme.muted))
                        .frame(width: 1, height: proxy.size.height)
                        .position(x: Double(selected) / Double(max(1, buckets.count - 1)) * proxy.size.width,
                                  y: proxy.size.height / 2)
                    ForEach(series) { item in
                        BehaviorSeriesLayer(
                            values: item.values,
                            samples: samples,
                            color: item.color,
                            domain: domain,
                            size: proxy.size
                        )
                    }
                }
            }
            .frame(height: 132)

            FlowLegend(items: series.map { ($0.label, $0.color) }, theme: theme)
        }
        .padding(12)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(title)
        .accessibilityValue(seriesAccessibilityValue)
    }

    private var seriesAccessibilityValue: String {
        guard !series.isEmpty else { return "no data available" }
        return series
            .map { item in
                // Sum sampled buckets only, so future/missing buckets don't read as data.
                let total = SeriesGeometry.segments(values: item.values, samples: samples)
                    .flatMap { $0 }
                    .reduce(0) { $0 + $1.value }
                return "\(item.label) \(total.formatted(.number.precision(.fractionLength(1)))) kWh"
            }
            .joined(separator: ", ")
    }

    private var domain: ClosedRange<Double> {
        var lo = 0.0
        var hi = 0.1
        var any = false
        for item in series {
            if let ext = SeriesGeometry.sampledExtent(values: item.values, samples: samples) {
                lo = min(lo, ext.min)
                hi = max(hi, ext.max)
                any = true
            }
        }
        guard any else { return 0 ... 1 }
        let low = min(lo, 0)
        let high = max(hi, 0.1)
        return low == high ? 0 ... 1 : low ... high
    }

    private func grid(size: CGSize) -> some View {
        ZStack {
            ForEach([0.0, 0.5, 1.0], id: \.self) { ratio in
                Path { path in
                    let y = size.height * ratio
                    path.move(to: CGPoint(x: 0, y: y))
                    path.addLine(to: CGPoint(x: size.width, y: y))
                }
                .stroke(themeColor(theme.line), style: StrokeStyle(lineWidth: 1, dash: ratio == 0.5 ? [4, 4] : []))
            }
        }
    }
}

/// One series drawn with gaps: connected runs of sampled buckets become polylines; a lone sampled
/// bucket between gaps becomes a dot. Unsampled/future buckets leave a hole (never a zero point).
private struct BehaviorSeriesLayer: View {
    let values: [Double]
    let samples: [Int]
    let color: HexColor
    let domain: ClosedRange<Double>
    let size: CGSize

    var body: some View {
        ZStack {
            linePath(SeriesGeometry.connectedRuns(values: values, samples: samples))
                .stroke(themeColor(color), style: StrokeStyle(lineWidth: 2.4, lineCap: .round, lineJoin: .round))
            ForEach(SeriesGeometry.isolatedPoints(values: values, samples: samples), id: \.index) { point in
                Circle()
                    .fill(themeColor(color))
                    .frame(width: 5, height: 5)
                    .position(position(index: point.index, value: point.value))
            }
        }
    }

    private func linePath(_ runs: [[SeriesPoint]]) -> Path {
        Path { path in
            for run in runs {
                for (offset, point) in run.enumerated() {
                    let cg = position(index: point.index, value: point.value)
                    if offset == 0 { path.move(to: cg) } else { path.addLine(to: cg) }
                }
            }
        }
    }

    private func position(index: Int, value: Double) -> CGPoint {
        let x = Double(index) / Double(max(values.count - 1, 1)) * size.width
        let span = domain.upperBound - domain.lowerBound
        let y = (1 - ((value - domain.lowerBound) / span)) * size.height
        return CGPoint(x: x, y: y)
    }
}

/// Shared amber "couldn't refresh — showing older data" banner (Insights + Activity, finding 4).
struct StaleBanner: View {
    let lastUpdatedAt: Date?
    let theme: EMSTheme

    var body: some View {
        Label(text, systemImage: "wifi.exclamationmark")
            .font(.caption.weight(.semibold))
            .foregroundStyle(themeColor(theme.warningText))
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(12)
            .background(themeColor(theme.secondaryPanel))
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .stroke(themeColor(theme.amber).opacity(0.4), lineWidth: 1)
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(text)
    }

    private var text: String {
        if let lastUpdatedAt {
            return "Couldn't refresh — showing data from \(lastUpdatedAt.formatted(date: .omitted, time: .shortened))."
        }
        return "Couldn't refresh — showing the last data received."
    }
}

private struct FlowProportions: View {
    let title: LocalizedStringKey
    let items: [(Double, HexColor)]
    var body: some View {
        Text(title).font(.subheadline.bold())
        Canvas { context, size in
            let sum = items.reduce(0.0) { $0 + max(0, $1.0) }
            guard sum > 0 else { return }
            var x = 0.0
            for (value, color) in items where value > 0 {
                let width = value / sum * size.width
                context.fill(Path(CGRect(x: x, y: 0, width: width, height: size.height)),
                             with: .color(themeColor(color)))
                x += width
            }
        }
        .frame(height: 12).clipShape(Capsule()).accessibilityHidden(true)
    }
}

/// Where every kWh came from and went to — the same seven rows as the web flow report.
private struct FlowReportPanel: View {
    let report: ReportSnapshot
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(report.partial == true
                 ? L("Waar je energie heen ging (tot nu toe)", "Where your energy went (so far)")
                 : L("Waar je energie heen ging", "Where your energy went"))
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))

            FlowProportions(title: "Energy sources", items: [
                (report.flows.solarKwh, theme.amber), (report.flows.gridImportKwh, theme.winter),
                (report.flows.batteryDischargeKwh, theme.accent)])
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                FlowMetric(title: L("Zon", "Solar"), value: kwh(report.flows.solarKwh), color: theme.amber, theme: theme)
                FlowMetric(title: L("Net", "Grid"), value: kwh(report.flows.gridImportKwh), color: theme.winter, theme: theme)
                FlowMetric(title: L("Batterij", "Battery"), value: kwh(report.flows.batteryDischargeKwh), color: theme.accent, theme: theme)
            }
            FlowProportions(title: "Energy destinations", items: [
                (report.flows.homeKwh, theme.text), (report.flows.carKwh, theme.winter),
                (report.flows.gridExportKwh, theme.muted), (report.flows.batteryChargeKwh, theme.accent)])
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                FlowMetric(title: L("Huis", "House"), value: kwh(report.flows.homeKwh), color: theme.text, theme: theme)
                FlowMetric(title: L("Auto", "Car"), value: kwh(report.flows.carKwh), color: theme.winter, theme: theme)
                FlowMetric(title: L("Teruggeleverd", "Exported"), value: kwh(report.flows.gridExportKwh), color: theme.muted, theme: theme)
                FlowMetric(title: L("Batterij geladen", "Battery charged"), value: kwh(report.flows.batteryChargeKwh), color: theme.accent, theme: theme)
            }

            if report.flows.carGuardLeakKwh > 0.05 {
                Label(L("\(kwh(report.flows.carGuardLeakKwh)) ging van de batterij naar de auto — de autobeveiliging hoort dit te voorkomen.",
                        "\(kwh(report.flows.carGuardLeakKwh)) went from the battery into the car — the car-guard should prevent this."),
                      systemImage: "exclamationmark.triangle")
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.warningText))
            }
        }
        .padding(12)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }
}

private struct FlowMetric: View {
    let title: String
    let value: String
    let color: HexColor
    let theme: EMSTheme

    var body: some View {
        HStack(spacing: 9) {
            Circle()
                .fill(themeColor(color))
                .frame(width: 9, height: 9)
            VStack(alignment: .leading, spacing: 3) {
                Text(title)
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(themeColor(theme.muted))
                Text(value)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(themeColor(theme.text))
            }
            Spacer(minLength: 0)
        }
        .padding(10)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
    }
}

private struct OpportunitiesView: View {
    let client: APIClient
    @Environment(\.dismiss) private var dismiss
    @State private var opportunities: OpportunitiesSnapshot?
    @State private var error: String?

    var body: some View {
        NavigationStack {
            List {
                if let opportunities {
                    if let message = statusMessage(for: opportunities) {
                        Text(message)
                    }
                    ForEach(opportunities.items) { opportunity in
                        VStack(alignment: .leading, spacing: 6) {
                            Text(title(for: opportunity.id))
                                .font(.headline)
                            if opportunity.kind == "setting",
                               let gain = opportunity.deltaEur, let days = opportunity.daysUsed {
                                Text(L("Ongeveer \(euro(gain)) bespaard in een simulatie van \(days) dagen.", "Approx. \(euro(gain)) saved in a simulation of \(days) days."))
                                if opportunity.confidence == "low" {
                                    Text(L("Beperkte meetgeschiedenis", "Limited meter history"))
                                        .font(.caption)
                                }
                                if let annual = opportunity.annualEur, annual >= 5 {
                                    Text(L("Ongeveer \(euroWhole(annual)) per jaar als die dagen representatief zijn.", "Approx. \(euroWhole(annual)) per year if those days are representative."))
                                        .font(.caption)
                                }
                                if let tradeOff = tradeOff(for: opportunity.tradeOff) {
                                    Text(tradeOff)
                                        .font(.caption)
                                }
                            } else if opportunity.id == "export_model_unconfirmed" {
                                Text(L("De besparing hangt af van hoe je leverancier teruggeleverde stroom vergoedt.", "Savings depend on how your energy provider pays for electricity you export."))
                            }
                        }
                        .padding(.vertical, 4)
                    }
                } else if let error {
                    Text(error)
                    Button(L("Opnieuw proberen", "Try again")) { Task { await load() } }
                } else {
                    HStack {
                        ProgressView()
                        Text(L("Kansen worden doorgerekend…", "Calculating opportunities…"))
                    }
                }

                if let webURL {
                    Link(L("Open alle kansen in EMS web", "Open all opportunities in EMS web"), destination: webURL)
                }
            }
            .navigationTitle(L("Alle kansen", "All opportunities"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(L("Klaar", "Done")) { dismiss() }
                }
            }
            .task { await load() }
            .refreshable { await load() }
        }
    }

    private var webURL: URL? {
        guard !client.isAway else { return nil }
        var components = URLComponents(url: client.baseURL, resolvingAgainstBaseURL: false)
        components?.fragment = "opportunities"
        return components?.url
    }

    private func load() async {
        error = nil
        do {
            opportunities = try await client.fetchOpportunities()
        } catch APIClientError.httpStatus(404) {
            opportunities = nil
            error = L("Deze EMS-server biedt nog geen kansen.", "This EMS server does not provide opportunities.")
        } catch {
            guard !Task.isCancelled else { return }
            opportunities = nil
            self.error = (error as? RemoteAccessFailure)?.errorDescription
                ?? String(localized: "Could not load opportunities. Try again.")
        }
    }

    private func statusMessage(for snapshot: OpportunitiesSnapshot) -> String? {
        switch snapshot.note {
        case "no_history": L("Kansen verschijnen zodra EMS meetgeschiedenis heeft.", "Opportunities will appear when EMS has meter history.")
        case "insufficient_history": L("EMS heeft meer vergelijkbare dagen meetgeschiedenis nodig.", "EMS needs more comparable days of meter history.")
        case "replay_failed": L("EMS kon de simulaties niet afronden. Probeer het later nog eens.", "EMS could not complete the simulations. Try again later.")
        case "no_gain": L("De simulaties vonden geen besparing over de afgelopen \(snapshot.windowDays) dagen.", "The simulations found no savings over the last \(snapshot.windowDays) days.")
        default: snapshot.items.isEmpty ? L("Geen kansen gevonden.", "No opportunities available.") : nil
        }
    }

    private func title(for id: String) -> String {
        switch id {
        case "export_model_unconfirmed": L("Bevestig hoe je wordt betaald voor teruglevering", "Confirm how you are paid for exporting energy")
        case "solar_confidence_up": L("Vertrouw meer op de zonverwachting", "Rely more on the solar forecast")
        case "solar_confidence_down": L("Wees voorzichtiger met de zonverwachting", "Rely less on the solar forecast")
        case "negative_price_soak": L("Laden bij negatieve prijzen", "Charge when prices are negative")
        default: id.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    private func tradeOff(for code: String?) -> String? {
        switch code {
        case "forecast_risk": L("Op dagen met minder zon dan verwacht kan de batterij 's avonds eerder leeg zijn.", "On days with less sun than forecast, the battery may run out earlier in the evening.")
        case "buys_more": L("EMS koopt mogelijk meer in op dagen dat de zon genoeg was geweest.", "EMS may buy more energy on days when solar would have been enough.")
        default: nil
        }
    }
}

private struct FinanceInsightsPanel: View {
    let finance: FinanceSnapshot
    let provisional: Bool
    let theme: EMSTheme

    var body: some View {
        if (finance.totals.daysWithData ?? 0) > 0 {
            VStack(alignment: .leading, spacing: 14) {
                if let saved = finance.totals.savedEur {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(finance.partial == true
                             ? L("Bespaard tot nu toe", "Saved so far")
                             : L("Bespaard, na batterijslijtage", "Savings after battery wear"))
                            .font(.headline)
                        Text(euro(saved))
                            .font(.title.bold())
                            .monospacedDigit()
                        Text(L("Vergeleken met hetzelfde huis zonder batterij.", "Compared with the same home without a battery."))
                            .font(.caption)
                            .foregroundStyle(themeColor(theme.muted))
                    }
                    .foregroundStyle(themeColor(theme.text))
                }

                if provisional || finance.days.contains(where: { $0.provisional == true }) {
                    Label(L("Bevat voorlopige gegevens", "Includes provisional data"), systemImage: "clock")
                        .font(.caption)
                        .foregroundStyle(themeColor(theme.muted))
                }

                DisclosureGroup(L("Hoe wordt dit berekend?", "How savings are calculated")) {
                    VStack(alignment: .leading, spacing: 10) {
                        let steps = finance.totals.billBreakdown
                        if !steps.isEmpty {
                            BillWaterfall(steps: steps, theme: theme)
                        } else {
                            LabeledContent(L("Stroomkosten", "Grid cost"), value: euro(finance.totals.gridCostEur))
                            LabeledContent(L("Batterijslijtage", "Battery wear"), value: euro(finance.totals.batteryCostEur))
                        }

                        if let caveat = priceCoverageCaveat {
                            Label(caveat, systemImage: "info.circle")
                                .font(.caption)
                                .foregroundStyle(themeColor(theme.muted))
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .padding(.top, 8)
                }

                if finance.days.count > 1 {
                    SavedBars(days: finance.days, theme: theme)
                        .id(finance.label)
                }
                if let outlook = finance.outlook, let projection = outlook.projectionEur {
                    VStack(alignment: .leading, spacing: 6) {
                        LabeledContent(finance.period == "year" ? "Year estimate" : "Month estimate",
                                       value: "≈ " + euro(projection)).font(.headline)
                        Text("At the average rate of \(outlook.daysUsed) complete days. Seasonal conditions may change this.")
                            .font(.footnote)
                    }
                    .padding()
                    .background(themeColor(theme.secondaryPanel), in: RoundedRectangle(cornerRadius: 16))
                }
            }
            .padding(16)
            .background(themeColor(theme.panel))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(themeColor(theme.line), lineWidth: 1)
            }
        }
    }

    /// Honest coverage caveat, mirroring the web FinanceSection: never imply €0 saved when prices
    /// simply weren't recorded; days without data are gaps.
    private var priceCoverageCaveat: String? {
        let withData = finance.totals.daysWithData ?? 0
        let withPrices = finance.totals.daysWithPrices ?? 0
        let gapDays = finance.totals.daysWithCoverageGap ?? 0
        let missingDays = finance.totals.daysWithoutData ?? 0
        if finance.totals.savedEur == nil {
            return L("Nog geen prijshistorie vastgelegd — de besparing kan nog niet worden berekend.", "No price history recorded yet — savings can't be computed.")
        }
        if gapDays > 0 {
            var text = L("Dekking onvolledig: \(gapDays) \(gapDays == 1 ? "dag" : "dagen") met onvolledige prijzen of meetpunten",
                         "Coverage gap: \(gapDays) day\(gapDays == 1 ? "" : "s") with incomplete prices or meter samples")
            if missingDays > 0 {
                text += L("; \(missingDays) \(missingDays == 1 ? "dag" : "dagen") zonder meterdata (getoond als gat)",
                          "; \(missingDays) day\(missingDays == 1 ? "" : "s") with no meter data (shown as gaps)")
            }
            return text + L(". Ontbrekende dagen zijn gaten, geen € 0.", ". Missing days are gaps, not €0.")
        }
        if withPrices < withData {
            return L("Prijzen bekend voor \(withPrices) van \(withData) gemeten dagen; de besparing gaat over dat deel.",
                     "Prices are known for \(withPrices) of \(withData) recorded days; savings shown for those only.")
        }
        if missingDays > 0 {
            return L("\(missingDays) \(missingDays == 1 ? "dag had" : "dagen hadden") geen meterdata — getoond als gat, geen € 0.",
                     "\(missingDays) day\(missingDays == 1 ? "" : "s") had no meter data — shown as gaps, not €0.")
        }
        return nil
    }
}

private struct BillWaterfall: View {
    let steps: [BillStep]
    let theme: EMSTheme

    var body: some View {
        let limits: [Double] = [0] + steps.flatMap { [$0.start, $0.end] }
        let minimum = limits.min() ?? 0
        let span = max((limits.max() ?? 0) - minimum, 0.01)

        VStack(alignment: .leading, spacing: 8) {
            ForEach(steps) { step in
                VStack(spacing: 4) {
                    LabeledContent(title(for: step.kind), value: euro(step.amount))
                        .font(.subheadline)
                    GeometryReader { proxy in
                        let scale = proxy.size.width / span
                        let start = (min(step.start, step.end) - minimum) * scale
                        let length = abs(step.end - step.start) * scale
                        let zero = -minimum * scale
                        ZStack(alignment: .leading) {
                            Capsule().fill(themeColor(theme.secondaryPanel))
                            Capsule().fill(themeColor(barColor(for: step)))
                                .frame(width: length)
                                .offset(x: start)
                            Rectangle().fill(themeColor(theme.muted))
                                .frame(width: 1)
                                .offset(x: min(zero, max(proxy.size.width - 1, 0)))
                        }
                    }
                    .frame(height: 8)
                    .accessibilityHidden(true)
                }
            }
        }
    }

    private func title(for kind: BillStep.Kind) -> String {
        switch kind {
        case .baseline: L("Zonder batterij", "Without a battery")
        case .solar: L("Eigen zonnestroom later gebruikt", "More solar used at home")
        case .shifted: L("Niet ingekocht in dure uren", "Less bought at expensive hours")
        case .other: L("Overige batterijbijdrage", "Other battery contribution")
        case .cost: L("Stroomkosten + slijtage", "Grid cost + battery wear")
        }
    }

    private func barColor(for step: BillStep) -> HexColor {
        switch step.kind {
        case .baseline, .cost: theme.winter
        case .solar, .shifted, .other: step.amount <= 0 ? theme.accent : theme.amber
        }
    }
}

private struct SavedBars: View {
    let days: [FinanceDay]
    let theme: EMSTheme

    @State private var selected: Double?

    var body: some View {
        let scale = max(days.compactMap(\.savedEur).map(abs).max() ?? 0, 0.01)
        let last = Double(days.count - 1)
        let index = Int(min(selected ?? last, last))
        let day = days[index]
        VStack(alignment: .leading, spacing: 8) {
            Text("Daily savings").font(.headline)
            Canvas { context, size in
                let w = size.width / CGFloat(days.count)
                let mid = size.height / 2
                context.fill(Path(CGRect(x: 0, y: mid, width: size.width, height: 1)),
                             with: .color(themeColor(theme.line)))
                for (i, sample) in days.enumerated() {
                    guard sample.hasData, let value = sample.savedEur else { continue }
                    let height = max(1, mid * abs(value) / scale)
                    let bar = CGRect(x: CGFloat(i) * w, y: value > 0 ? mid - height : mid,
                                     width: max(0.6, w * 0.83), height: height)
                    context.fill(Path(bar), with: .color(themeColor(value >= 0 ? theme.accent : theme.amber)))
                }
                context.fill(Path(CGRect(x: CGFloat(index) * w, y: 0, width: max(w, 2), height: size.height)),
                             with: .color(themeColor(theme.text).opacity(0.16)))
            }
            .frame(height: 124)
            .accessibilityLabel("Daily savings over the period")
            .accessibilityValue(savedBarsAccessibilityValue)
            Slider(value: Binding(get: { min(selected ?? last, last) }, set: { selected = $0 }),
                   in: 0...last, step: 1)
                .accessibilityLabel("Choose a day")
                .accessibilityValue(day.day + " · " + euro(day.savedEur))
            HStack {
                Text(day.day)
                if day.provisional == true { Text("Provisional").font(.caption) }
                Spacer()
                Text(euro(day.savedEur)).bold()
            }.monospacedDigit()
        }
    }

    private var savedBarsAccessibilityValue: String {
        let values = days.compactMap(\.savedEur)
        guard !values.isEmpty else { return "no data available" }
        let total = values.reduce(0, +)
        return "total \(total.formatted(.currency(code: "EUR"))) across \(values.count) days"
    }
}

private struct FlowLegend: View {
    let items: [(String, HexColor)]
    let theme: EMSTheme

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 10) { content }
            VStack(alignment: .leading, spacing: 6) { content }
        }
    }

    private var content: some View {
        ForEach(items, id: \.0) { item in
            HStack(spacing: 5) {
                Circle().fill(themeColor(item.1)).frame(width: 7, height: 7)
                Text(item.0)
                    .font(.caption2)
                    .foregroundStyle(themeColor(theme.muted))
            }
        }
    }
}

private struct MessagePanel: View {
    let text: String
    let systemImage: String
    let theme: EMSTheme

    var body: some View {
        Label(text, systemImage: systemImage)
            .font(.subheadline)
            .foregroundStyle(themeColor(theme.muted))
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
            .background(themeColor(theme.panel))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(themeColor(theme.line), lineWidth: 1)
            }
    }
}

private func kwh(_ value: Double?) -> String {
    guard let value else { return "--" }
    return "\(value.formatted(.number.precision(.fractionLength(0...1)))) kWh"
}

private func euro(_ value: Double?) -> String {
    guard let value else { return "--" }
    return value.formatted(.currency(code: "EUR"))
}

private func euroWhole(_ value: Double) -> String {
    value.formatted(.currency(code: "EUR").precision(.fractionLength(0)))
}

private struct BillComparisonView: View {
    let check: BillComparison

    var body: some View {
        DisclosureGroup {
            VStack(alignment: .leading, spacing: 10) {
                if let ems = check.ems, let tibber = check.tibber {
                    amounts("EMS", ems)
                    amounts("Tibber", tibber)
                    Text(L("Alleen variabele kosten. Verschillen kunnen komen door meetmomenten of tarieven.",
                           "Variable costs only. Meter timing or tariffs can explain differences."))
                    if check.exportDays == 0 {
                        Text(L("Nog geen dag met teruglevering bij beide bronnen.",
                               "No day with export recorded by both sources yet."))
                    }
                }
                ForEach(check.excluded.keys.sorted(), id: \.self) { key in
                    Text("\(check.excluded[key] ?? 0) · \(reason(key))")
                }
            }
            .font(.footnote).foregroundStyle(.secondary)
            .padding(.top, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("insights.compare.details")
        } label: {
            VStack(alignment: .leading, spacing: 4) {
                Text(summary).font(.subheadline.weight(.semibold))
                if check.matched > 0 {
                    Text(check.matched == 1 ? L("1 dag vergeleken", "1 day compared")
                         : L("\(check.matched) dagen vergeleken", "\(check.matched) days compared"))
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityIdentifier("insights.compare")
    }

    private var summary: String {
        guard check.matched > 0, let diff = check.differenceEur else {
            return L("Nog geen vergelijkbare dagen", "No comparable days yet")
        }
        if diff == 0 { return L("EMS en Tibber komen overeen", "EMS and Tibber agree") }
        let value = euro(abs(diff))
        return diff < 0 ? L("EMS schat \(value) lager dan Tibber", "EMS estimates \(value) less than Tibber")
                        : L("EMS schat \(value) hoger dan Tibber", "EMS estimates \(value) more than Tibber")
    }

    private func reason(_ key: String) -> String {
        switch key {
        case "open": return L("Dag loopt nog", "Day still in progress")
        case "supplier": return L("Tibber mist daggegevens", "Incomplete Tibber figures")
        case "coverage": return L("Onvoldoende metingen of prijzen", "Missing readings or prices")
        case "tariff": return L("Terugleverprijs niet bevestigd", "Unconfirmed export price")
        default: return L("Vergelijking tijdelijk niet beschikbaar", "Comparison temporarily unavailable")
        }
    }

    private func amounts(_ name: String, _ amount: BillComparison.Amounts) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            LabeledContent(name, value: euro(amount.netEur)).fontWeight(.semibold).foregroundStyle(.primary)
            LabeledContent("\(L("Afname", "Import")) · \(kwh(amount.importKwh))", value: euro(amount.costEur))
            LabeledContent("\(L("Teruglevering", "Export")) · \(kwh(amount.exportKwh))", value: euro(amount.profitEur))
        }.monospacedDigit()
    }
}
