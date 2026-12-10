import SwiftUI
import EMSControlCore

struct InsightsView: View {
    @Bindable var store: InsightsStore
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.requestEMSHelp) private var requestHelp
    let notificationsStore: NotificationsStore
    let savingsRequest: Int
    @State private var showsOpportunities = false
    @State private var lastSavingsRequest = 0

    private var theme: EMSTheme {
        colorScheme == .dark ? .dark : .light
    }

    var body: some View {
        NavigationStack {
            ZStack {
                background

                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 16) {
                            header
                            HStack {
                                Button("This week") {
                                    proxy.scrollTo("week", anchor: .top)
                                    Task { await notificationsStore.loadDigest(week: "current") }
                                }
                                if store.client != nil {
                                    Spacer()
                                    Button("Opportunities") { showsOpportunities = true }
                                }
                            }
                            .buttonStyle(.bordered)

                            if store.isStale {
                                StaleBanner(lastUpdatedAt: store.lastUpdatedAt, theme: theme)
                            }

                            VStack(alignment: .leading, spacing: 12) {
                                if let finance = store.finance {
                                    FinanceInsightsPanel(finance: finance, provisional: store.report?.provisional == true, theme: theme)
                                    Button("Ask for an explanation") {
                                        requestHelp(HelpTopic(title: String(localized: "Savings"),
                                                              question: String(localized: "How is my saving calculated?"),
                                                              status: store.report?.provisional == true ? "provisional" : nil,
                                                              date: store.lastUpdatedAt))
                                    }
                                }
                                if store.period == .day, let label = store.report?.label,
                                   let snapshot = dashboardStore.snapshot, label == snapshot.report.label,
                                   !dashboardStore.failureState.showUnreachableBanner,
                                   let estimate = snapshot.savings.todayEur {
                                    LabeledContent("Expected today (plan)", value: euro(estimate))
                                        .font(.subheadline)
                                        .accessibilityIdentifier("insights.plan.estimate")
                                }
                            }
                            .id("savings")

                            WeekDigestPanel(store: notificationsStore, theme: theme).id("week")

                            if let error = store.errorMessage, store.report == nil {
                                MessagePanel(text: "Could not load this report. \(error)", systemImage: "wifi.exclamationmark", theme: theme)
                            } else if store.isLoading && store.report == nil {
                                ProgressView()
                                    .frame(maxWidth: .infinity)
                                    .padding(28)
                                    .background(themeColor(theme.panel))
                                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                            } else if let report = store.report, !report.flows.hasData {
                                MessagePanel(text: "No energy recorded for this \(store.period.rawValue) yet.", systemImage: "chart.bar.xaxis", theme: theme)
                            } else if let report = store.report {
                                if let line = headline(for: report), !line.isEmpty {
                                    Text(line)
                                        .font(.title3.weight(.semibold))
                                        .foregroundStyle(themeColor(theme.text))
                                        .fixedSize(horizontal: false, vertical: true)
                                        .accessibilityIdentifier("insights.report.headline")
                                        .padding(16)
                                        .background(themeColor(theme.panel))
                                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                                }

                                ScoreExplanationGrid(scores: report.scores, theme: theme)

                                if !report.series.isEmpty {
                                    EnergyBehaviorPanel(report: report, period: store.period, theme: theme)
                                }

                                FlowReportPanel(report: report, theme: theme)
                            }

                        }
                        .padding()
                    }
                    .onChange(of: savingsRequest, initial: true) { _, request in
                        guard request > 0, request != lastSavingsRequest else { return }
                        lastSavingsRequest = request
                        // Finance starts immediately below the period controls.
                        proxy.scrollTo("savings", anchor: .top)
                    }
                }
            }
            .emsDemoBanner()
            .navigationTitle("Insights")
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

    private var header: some View {
        VStack(alignment: .leading, spacing: 12) {
            Picker("Reporting period", selection: Binding(
                get: { store.period },
                set: { period in Task { await store.setPeriod(period) } }
            )) {
                ForEach(InsightsPeriod.allCases, id: \.self) { period in
                    Text(period.title).tag(period)
                }
            }
            .pickerStyle(.segmented)
            .disabled(store.client == nil)

            HStack(spacing: 12) {
                Button {
                    Task { await store.movePeriod(direction: -1) }
                } label: {
                    Image(systemName: "chevron.left")
                        .frame(width: 34, height: 34)
                }
                .buttonStyle(.bordered)
                .disabled(store.client == nil)
                .accessibilityLabel("Previous period")

                Text(store.report?.label ?? store.anchor)
                    .font(.headline)
                    .foregroundStyle(themeColor(theme.text))
                    .frame(maxWidth: .infinity)

                Button {
                    Task { await store.movePeriod(direction: 1) }
                } label: {
                    Image(systemName: "chevron.right")
                        .frame(width: 34, height: 34)
                }
                .buttonStyle(.bordered)
                .disabled(!store.canMoveForward)
                .accessibilityLabel("Next period")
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

private struct ScoreExplanationGrid: View {
    let scores: [ReportScore]
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Scores")
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))

            ForEach(scores) { score in
                HStack(alignment: .center, spacing: 14) {
                    InsightsScoreRing(score: score, theme: theme)
                        .frame(width: 82)

                    VStack(alignment: .leading, spacing: 5) {
                        Text(score.label)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(themeColor(theme.text))
                        if let raw = rawText(score) {
                            Text(raw)
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(themeColor(theme.accent))
                        }
                        Text(score.explanation ?? "No explanation available yet.")
                            .font(.caption)
                            .foregroundStyle(themeColor(theme.muted))
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(12)
                .background(themeColor(theme.secondaryPanel))
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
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

private struct InsightsScoreRing: View {
    let score: ReportScore
    let theme: EMSTheme

    var body: some View {
        ZStack {
            Circle()
                .stroke(themeColor(theme.line), lineWidth: 8)
            Circle()
                .trim(from: 0, to: min(max((score.value ?? 0) / 100, 0), 1))
                .stroke(themeColor(color), style: StrokeStyle(lineWidth: 8, lineCap: .round))
                .rotationEffect(.degrees(-90))
            Text(score.value.map { "\($0.formatted(.number.precision(.fractionLength(0))))%" } ?? "--")
                .font(.caption.weight(.bold))
                .foregroundStyle(themeColor(theme.text))
        }
        .frame(width: 66, height: 66)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(score.label)
        .accessibilityValue(scoreAccessibilityValue)
    }

    private var color: HexColor {
        guard let value = score.value else { return theme.muted }
        if value >= 75 { return theme.accent }
        if value >= 45 { return theme.amber }
        return theme.winter
    }

    private var scoreAccessibilityValue: String {
        guard let value = score.value else { return "not available" }
        return "\(Int(value)) out of 100"
    }
}

private struct EnergyBehaviorPanel: View {
    let report: ReportSnapshot
    let period: InsightsPeriod
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("How your energy behaved\(report.partial == true ? " so far" : "")")
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))

            BehaviorChart(
                title: "Used by the home",
                buckets: report.series,
                series: [
                    ChartSeries(label: "House", color: theme.text, values: report.series.map(\.houseKwh)),
                    ChartSeries(label: "Car", color: theme.winter, values: report.series.map(\.carKwh))
                ],
                theme: theme
            )

            BehaviorChart(
                title: "Solar & grid",
                buckets: report.series,
                series: [
                    ChartSeries(label: "Solar", color: theme.amber, values: report.series.map(\.solarKwh)),
                    ChartSeries(label: "Grid in", color: theme.winter, values: report.series.map(\.gridImportKwh)),
                    ChartSeries(label: "Grid out", color: theme.muted, values: report.series.map { -$0.gridExportKwh })
                ],
                theme: theme
            )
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

private struct ChartSeries: Identifiable {
    let label: String
    let color: HexColor
    let values: [Double]
    var id: String { label }
}

private struct BehaviorChart: View {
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
            .foregroundStyle(themeColor(theme.amber))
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

private struct FlowReportPanel: View {
    let report: ReportSnapshot
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Where your energy went\(report.partial == true ? " so far" : "")")
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))

            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                FlowMetric(title: "Solar", value: kwh(report.flows.solarKwh), color: theme.amber, theme: theme)
                FlowMetric(title: "Grid", value: kwh(report.flows.gridImportKwh), color: theme.winter, theme: theme)
                FlowMetric(title: "Battery", value: kwh(report.flows.batteryDischargeKwh), color: theme.accent, theme: theme)
                FlowMetric(title: "House", value: kwh(report.flows.homeKwh), color: theme.text, theme: theme)
                FlowMetric(title: "Car", value: kwh(report.flows.carKwh), color: theme.winter, theme: theme)
                FlowMetric(title: "Exported", value: kwh(report.flows.gridExportKwh), color: theme.muted, theme: theme)
            }

            if report.flows.carGuardLeakKwh > 0.05 {
                Label("\(kwh(report.flows.carGuardLeakKwh)) went from the battery into the car.", systemImage: "exclamationmark.triangle")
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.amber))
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
                                Text("Approx. \(euro(gain)) saved in a simulation of \(days) days.")
                                if opportunity.confidence == "low" {
                                    Text("Limited meter history")
                                        .font(.caption)
                                }
                                if let annual = opportunity.annualEur, annual >= 5 {
                                    Text("Approx. \(euro(annual)) per year if those days are representative.")
                                        .font(.caption)
                                }
                                if let tradeOff = tradeOff(for: opportunity.tradeOff) {
                                    Text(tradeOff)
                                        .font(.caption)
                                }
                            } else if opportunity.id == "export_model_unconfirmed" {
                                Text("Savings depend on how your energy provider pays for electricity you export.")
                            }
                        }
                        .padding(.vertical, 4)
                    }
                } else if let error {
                    Text(error)
                    Button("Try again") { Task { await load() } }
                } else {
                    HStack {
                        ProgressView()
                        Text("Calculating opportunities…")
                    }
                }

                if let webURL {
                    Link("Open Opportunities in EMS web", destination: webURL)
                }
            }
            .navigationTitle("Opportunities")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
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
            error = "This EMS server does not provide opportunities."
        } catch {
            guard !Task.isCancelled else { return }
            opportunities = nil
            self.error = (error as? RemoteAccessFailure)?.errorDescription
                ?? String(localized: "Could not load opportunities. Try again.")
        }
    }

    private func statusMessage(for snapshot: OpportunitiesSnapshot) -> String? {
        switch snapshot.note {
        case "no_history": "Opportunities will appear when EMS has meter history."
        case "insufficient_history": "EMS needs more comparable days of meter history."
        case "replay_failed": "EMS could not complete the simulations. Try again later."
        case "no_gain": "The simulations found no savings over the last \(snapshot.windowDays) days."
        default: snapshot.items.isEmpty ? "No opportunities available." : nil
        }
    }

    private func title(for id: String) -> String {
        switch id {
        case "export_model_unconfirmed": "Confirm how you are paid for exporting energy"
        case "solar_confidence_up": "Rely more on the solar forecast"
        case "solar_confidence_down": "Rely less on the solar forecast"
        case "negative_price_soak": "Charge when prices are negative"
        default: id.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    private func tradeOff(for code: String?) -> String? {
        switch code {
        case "forecast_risk": "On days with less sun than forecast, the battery may run out earlier in the evening."
        case "buys_more": "EMS may buy more energy on days when solar would have been enough."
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
                        Text(finance.partial == true ? "Saved so far" : "Savings after battery wear")
                            .font(.headline)
                        Text(euro(saved))
                            .font(.title.bold())
                            .monospacedDigit()
                        Text("Compared with the same home without a battery.")
                            .font(.caption)
                            .foregroundStyle(themeColor(theme.muted))
                    }
                    .foregroundStyle(themeColor(theme.text))
                }

                if provisional || finance.days.contains(where: { $0.provisional == true }) {
                    Label("Includes provisional data", systemImage: "clock")
                        .font(.caption)
                        .foregroundStyle(themeColor(theme.muted))
                }

                DisclosureGroup("How savings are calculated") {
                    VStack(alignment: .leading, spacing: 10) {
                        let steps = finance.totals.billBreakdown
                        if !steps.isEmpty {
                            BillWaterfall(steps: steps, theme: theme)
                        } else {
                            LabeledContent("Grid cost", value: euro(finance.totals.gridCostEur))
                            LabeledContent("Battery wear", value: euro(finance.totals.batteryCostEur))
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
            return "No price history recorded yet — savings can't be computed."
        }
        if gapDays > 0 {
            var text = "Coverage gap: \(gapDays) day\(gapDays == 1 ? "" : "s") with incomplete prices or meter samples"
            if missingDays > 0 {
                text += "; \(missingDays) day\(missingDays == 1 ? "" : "s") with no meter data (shown as gaps)"
            }
            return text + ". Missing days are gaps, not €0."
        }
        if withPrices < withData {
            return "Prices are known for \(withPrices) of \(withData) recorded days; savings shown for those only."
        }
        if missingDays > 0 {
            return "\(missingDays) day\(missingDays == 1 ? "" : "s") had no meter data — shown as gaps, not €0."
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
        case .baseline: "Without a battery"
        case .solar: "More solar used at home"
        case .shifted: "Less bought at expensive hours"
        case .other: "Other battery contribution"
        case .cost: "Grid cost + battery wear"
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

    var body: some View {
        GeometryReader { proxy in
            HStack(alignment: .center, spacing: 3) {
                ForEach(days) { day in
                    if day.hasData, let value = day.savedEur {
                        RoundedRectangle(cornerRadius: 3, style: .continuous)
                            .fill(themeColor(value >= 0 ? theme.accent : theme.amber))
                            .frame(height: max(4, proxy.size.height * normalized(abs(value))))
                            .frame(maxHeight: .infinity, alignment: value >= 0 ? .bottom : .top)
                    } else {
                        // No price data for this day: reserve the column, draw no bar (not a €0 bar).
                        Color.clear.frame(maxHeight: .infinity)
                    }
                }
            }
        }
        .frame(height: 86)
        .padding(.top, 4)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Daily savings over the period")
        .accessibilityValue(savedBarsAccessibilityValue)
    }

    private func normalized(_ value: Double) -> Double {
        let maxValue = max(days.compactMap(\.savedEur).map(abs).max() ?? 0, 0.01)
        return min(max(value / maxValue, 0), 1)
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

private func headline(for report: ReportSnapshot) -> String? {
    guard let selfSufficiency = report.flows.selfSufficiencyPct else { return nil }
    let co2 = report.scores.first { $0.key == "co2" }?.value
    let suffix = report.partial == true ? " so far" : ""
    if let co2 {
        return "You ran \(selfSufficiency.formatted(.number.precision(.fractionLength(0))))% on your own solar + battery and cut \(co2.formatted(.number.precision(.fractionLength(0))))% of a no-solar home's CO2\(suffix)."
    }
    return "You ran \(selfSufficiency.formatted(.number.precision(.fractionLength(0))))% on your own solar + battery\(suffix)."
}

private func rawText(_ score: ReportScore) -> String? {
    guard let raw = score.raw else { return nil }
    if score.unit == "kg" {
        return "\(raw.formatted(.number.precision(.fractionLength(1)))) kg CO2"
    }
    if score.unit == "EUR/kWh" || score.unit == "€/kWh" {
        return "\(raw.formatted(.currency(code: "EUR"))) / kWh avg import"
    }
    if let unit = score.unit, unit != "%" {
        return "\(raw.formatted(.number.precision(.fractionLength(1)))) \(unit)"
    }
    return nil
}

private func kwh(_ value: Double?) -> String {
    guard let value else { return "--" }
    return "\(value.formatted(.number.precision(.fractionLength(0...1)))) kWh"
}

private func euro(_ value: Double?) -> String {
    guard let value else { return "--" }
    return value.formatted(.currency(code: "EUR"))
}
