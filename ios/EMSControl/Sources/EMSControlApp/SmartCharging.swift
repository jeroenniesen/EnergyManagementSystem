import EMSControlCore
import SwiftUI
import UniformTypeIdentifiers

private func revisionReason(_ key: String) -> String {
    switch key {
    case "limit": return goalText("Onvoldoende ruimte binnen de laad- of netlimiet.", "Insufficient charging or grid capacity.")
    case "battery": return goalText("Het laden botst met het thuisaccuplan.", "Charging conflicts with the home battery plan.")
    default: return comparisonReason(key)
    }
}

private func trialMoney(_ cents: Double) -> String {
    (cents / 100).formatted(.currency(code: "EUR"))
}

private extension CarComparison.Profile {
    var difference: Double? {
        guard scopeKnown != false, let evaluation, evaluation.compared > 0,
              let measured = evaluation.measuredCents, let plan = evaluation.plannedCents else { return nil }
        return Double(measured) - Double(plan)
    }
}

// Separate views keep the trial out of the large generic type of the car tab.
// The parent places these on opposite sides of the Duo division when available.
struct SmartChargingHero: View {
    let data: CarComparison
    let profile: CarComparison.Profile
    @Environment(\.colorScheme) private var scheme

    private var waiting: String {
        if profile.scopeKnown == false { return goalText("Vergelijking gepauzeerd", "Comparison paused") }
        if data.tracking, let summary = data.capture?.summary { return goalText(summary.nl, summary.en) }
        if data.tracking { return goalText("Proefplan vastgelegd", "Trial plan saved") }
        if ["unseen", "started", "ended"].contains(data.capture?.code ?? "") {
            return goalText("Laden al begonnen", "Charging already started")
        }
        return goalText("We leren je auto kennen", "Learning about your car")
    }

    private var explanation: String {
        if profile.scopeKnown == false {
            return goalText("We kunnen je auto en laadpaal nog niet aan dezelfde installatie koppelen.",
                            "We cannot yet match your car and charger to this installation.")
        }
        if let guide = data.capture?.guide { return goalText(guide.nl, guide.en) }
        return goalText("Alleen plannen van vóór het laden tellen mee.", "Only plans saved before charging count.")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ViewThatFits(in: .horizontal) {
                HStack { title; Spacer(); period }.fixedSize(horizontal: true, vertical: false)
                VStack(alignment: .leading) { title; period }
            }
            if let delta = profile.difference {
                Text(goalText("Simulatie", "Simulation")).font(.subheadline.weight(.semibold))
                Text(delta == 0 ? goalText("Gelijke kosten","Same cost") :
                    trialMoney(abs(delta)) + (delta > 0 ? goalText(" lager"," less") : goalText(" hoger"," more")))
                    .font(.largeTitle.bold().monospacedDigit())
                    .foregroundStyle(delta == 0 ? Color.primary : (delta > 0 ? Color.accentColor : Color.orange))
                Text(goalText("Geschatte netkosten voor huis en auto als je het EMS-plan had gevolgd.",
                              "Estimated grid costs for home and car if you had followed the EMS plan."))
                    .font(.subheadline).foregroundStyle(.secondary)
            } else {
                Text(waiting).font(.title2.bold())
                Text(explanation).font(.subheadline).foregroundStyle(.secondary)
            }
            RideScene(night: scheme == .dark, connected: true, running: false)
                .aspectRatio(640.0 / 277, contentMode: .fit).frame(maxHeight: 160)
                .frame(maxWidth: .infinity)
        }
    }

    private var title: some View {
        Text(goalText("Hoe slim laden we?", "How smart is our charging?"))
            .font(.title3.bold()).accessibilityAddTraits(.isHeader)
    }

    private var period: some View {
        Text(String(profile.days) + goalText(" dagen"," days")).font(.footnote).foregroundStyle(.secondary)
    }
}

private struct LearningStatus: View {
    let info: CarComparison.Learning
    let profile: CarComparison.Profile

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let setup = info.setup {
                Label(goalText(setup.summary.nl, setup.summary.en), systemImage: "checklist")
                    .font(.subheadline.bold())
                Text(goalText(setup.guide.nl, setup.guide.en))
            }
            if profile.scopeKnown != false, let evaluation = profile.evaluation {
                let count = evaluation.candidate?.count ?? 0
                let name = goalText("Vertrekken met beide plannen", "Departures with both plans")
                let value = String(count) + " / " + String(profile.reviewMinimum)
                ViewThatFits(in: .horizontal) {
                    HStack { Text(name); Spacer(); Text(value).bold() }.fixedSize()
                    VStack(alignment: .leading) { Text(name); Text(value).bold() }
                }.accessibilityElement(children: .combine)
            }
            if let last = info.last {
                DisclosureGroup {
                    Text(goalText("Laatste reden", "Last reason") + " · " + goalText(last.summary.nl, last.summary.en))
                    Text(goalText("Laatste 28 dagen. Een vertrek kan wel meetellen voor het oorspronkelijke plan.",
                                  "Last 28 days. A departure can still count towards the original plan."))
                        .font(.footnote).foregroundStyle(.secondary)
                } label: {
                    Text(goalText("Laadstarts zonder beide plannen", "Starts without both plans") + " · " + String(info.missed))
                        .frame(minHeight: 44)
                }
            }
            if info.nightly {
                Text(goalText("Elke nacht vol blijft aan.", "Full every night stays on."))
                    .font(.footnote).foregroundStyle(.secondary)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .accessibilityIdentifier("car.learning")
    }
}

struct SmartChargingDetails: View {
    let data: CarComparison
    let profile: CarComparison.Profile
    let stale: Bool
    let readings: () -> Void
    private enum Page { case home, departure, samples, costs, export }
    @State private var page: Page = .home

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if page != .home {
                Button { page = .home } label: {
                    Label(goalText("Terug","Back"), systemImage: "chevron.left").frame(minHeight: 44)
                }
            }
            switch page {
            case .home: overview
            case .costs: costs
            case .samples: samples
            case .departure: departures
            case .export:
                if data.exportAvailable == true, !stale {
                    TrialDownload(profile: profile)
                } else {
                    Text(goalText("Ververs de laadgegevens.", "Refresh charging data."))
                }
            }
        }
        .font(.subheadline)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("car.smartCharging")
        .onChange(of: profile.scopeKnown) { _, known in
            if known == false { page = .home }
        }
    }

    private var headline: String {
        if profile.scopeKnown == false { return goalText("Controleer je koppelingen","Check your connections") }
        if profile.review, profile.difference != nil { return goalText("Oorspronkelijk plan klaar voor beoordeling","Original plan ready for review") }
        return profile.difference == nil ? goalText("Nog aan het meten","Collecting readings") :
            goalText("Voorlopige vergelijking","Preliminary comparison")
    }

    private var diagnosis: String? {
        guard !stale else { return nil }
        switch data.diagnosis {
        case "meters": return goalText("Drie vertrekken zonder betrouwbare vergelijking. Controleer of de autometer alleen de laadpaal meet.",
                                        "Three departures without a reliable comparison. Check that the EV meter covers only the charger.")
        case "departure": return goalText("Bij drie vertrekken ontbrak een recente accustand. Controleer de autobron bij Auto en laden.",
                                           "Three departures lacked a recent battery level. Check the source in Car and charging.")
        case "short": return goalText("De laatste drie laadbeurten waren te kort om van te leren. Een volgende lading van minstens 10 procentpunt kan helpen.",
                                       "The last three top-ups were too small for learning. A future charge of at least 10 percentage points can help.")
        case "setup" where profile.difference != nil: return data.capture.map { goalText($0.guide.nl, $0.guide.en) }
        default: return nil
        }
    }

    @ViewBuilder private var overview: some View {
        HStack {
            Text(goalText("Tibber regelt het laden","Tibber controls charging"))
                .font(.footnote).foregroundStyle(.secondary)
            Spacer()
            if data.exportAvailable == true && !stale {
                Button { page = .export } label: {
                    Label(goalText("Exporteer","Export"), systemImage: "square.and.arrow.up")
                        .labelStyle(.iconOnly).frame(width: 44, height: 44)
                }.accessibilityIdentifier("car.trial.export")
            }
        }
        Text(headline).font(.headline)
        if let info = data.learning, !stale {
            LearningStatus(info: info, profile: profile)
        }
        if let diagnosis { Text(diagnosis).font(.subheadline).fixedSize(horizontal: false, vertical: true) }
        if profile.review, profile.difference != nil {
            Text(goalText("EMS neemt het laden niet automatisch over.", "EMS will not take over charging automatically."))
                .font(.footnote).foregroundStyle(.secondary)
        }
        if let report = profile.evaluation, profile.difference != nil {
            Text(goalText("Proefplan goedkoper bij ","Trial cheaper for ") + String(report.cheaper)
                 + " / " + String(report.compared) + goalText(" vertrekken"," departures")
                 + " · " + String(report.dearer) + goalText("× duurder","× more expensive"))
        }
        if profile.scopeKnown != false {
            counter(goalText("Vergelijkbare vertrekken","Comparable departures"), profile.comparable,
                    profile.reviewMinimum, .departure)
            counter(goalText("Profielmetingen","Profile readings"), profile.samples, profile.minimum, .samples)
        }
        Button {
            if profile.difference != nil { page = .costs } else { readings() }
        } label: {
            Text(profile.difference != nil ? goalText("Vergelijk de kosten","Compare costs") :
                    goalText("Bekijk meetgegevens","View readings"))
                .frame(maxWidth: .infinity, minHeight: 34)
        }.buttonStyle(.borderedProminent).buttonBorderShape(.capsule)
    }

    private func counter(_ title: String, _ count: Int, _ goal: Int, _ target: Page) -> some View {
        Button { page = target } label: {
            VStack(spacing: 9) {
                HStack {
                    Text(title).multilineTextAlignment(.leading)
                    Spacer()
                    Text(String(count) + " / " + String(goal)).monospacedDigit().bold()
                    Image(systemName: "chevron.right").font(.caption)
                }
                HStack(spacing: 4) {
                    ForEach(0..<max(0, min(30, goal)), id: \.self) { i in
                        Capsule().fill(i < count ? (target == .samples ? Color.blue : Color.accentColor)
                                      : Color.secondary.opacity(0.2)).frame(height: 7)
                    }
                }.accessibilityHidden(true)
            }.frame(minHeight: 44).contentShape(Rectangle())
        }.buttonStyle(.plain)
    }

    @ViewBuilder private var costs: some View {
        Text(goalText("Netkosten","Grid costs")).font(.headline)
        if profile.difference != nil, let r = profile.evaluation,
           let actual = r.measuredCents, let plan = r.plannedCents {
            LabeledContent(goalText("Gemeten laadpatroon","Measured charging"), value: trialMoney(Double(actual)))
            LabeledContent(goalText("EMS-proefplan","EMS trial plan"), value: trialMoney(Double(plan)))
            if let candidate = r.candidate {
                CandidateCosts(result: candidate, total: r.compared, profile: profile)
            }
            if let both = r.rolling {
                Text(goalText("Effect van bijsturen", "Effect of replanning")).font(.headline)
                Text(String(both.count) + goalText(" vertrekken met beide plannen · gelijk huisverbruik",
                                                  " departures with both plans · same household demand")).font(.footnote)
                if let measured = both.measured, let initial = both.initial, let revised = both.revised {
                    LabeledContent(goalText("Gemeten","Measured"), value: trialMoney(Double(measured)))
                    LabeledContent(goalText("Oorspronkelijk","Original"), value: trialMoney(Double(initial)))
                    LabeledContent(goalText("Bijgesteld","Revised"), value: trialMoney(Double(revised)))
                }
                if let excluded = both.excluded, !excluded.isEmpty {
                    Text(goalText("Bijsturing uitgesloten", "Replanning excluded")).font(.subheadline)
                    ForEach(excluded.keys.sorted(), id: \.self) { key in
                        Text(String(excluded[key] ?? 0) + " × " + revisionReason(key)).font(.footnote)
                    }
                }
            }
            Text(goalText("Simulatie bij gelijk laadvolume en hetzelfde overige huisverbruik, zonder ERE. Het Tibber-schema is onbekend.",
                          "Simulation for equal charge volumes and unchanged household demand, excluding ERE. The Tibber schedule is unknown."))
            Button(goalText("Welke ritten tellen mee?","Which departures count?")) { page = .departure }
        } else { Text(goalText("Nog geen kostenvergelijking","No cost comparison yet")) }
    }

    @ViewBuilder private var departures: some View {
        Text(goalText("Laatste meting vóór vertrek","Last reading before departure")).font(.headline)
        if let r = profile.evaluation {
            LabeledContent(goalText("Doel bevestigd","Target confirmed"), value: String(r.confirmed))
            LabeledContent(goalText("Meting onder doel","Reading below target"), value: String(r.below))
            LabeledContent(goalText("Onbekend","Unknown"), value: String(r.unknown))
        }
        Text(goalText("Kostenvergelijking","Cost comparison")).font(.headline)
        LabeledContent(goalText("Meegeteld","Included"), value: String(profile.comparable))
        LabeledContent(goalText("Uitgesloten","Excluded"), value: String(profile.departures - profile.comparable))
        if let reasons = profile.evaluation?.excluded {
            ForEach(reasons.keys.sorted(), id: \.self) { key in
                if let n = reasons[key], n > 0 {
                    Text(String(n) + " × " + comparisonReason(key)).font(.footnote)
                }
            }
        }
        Text(goalText("We kijken naar de laatste 15 minuten. Na een lage meting kan de auto nog hebben bijgeladen.",
                      "We use the final 15 minutes. The car may have continued charging after a low reading."))
        Button(goalText("Bekijk meetgegevens","View readings"), action: readings)
    }

    @ViewBuilder private var samples: some View {
        Text(goalText("Profielmetingen","Profile readings")).font(.headline)
        LabeledContent(goalText("Afgeronde laadbeurten","Completed sessions"), value: String(profile.sessions))
        LabeledContent(goalText("Bruikbare metingen","Usable readings"), value: String(profile.samples))
        if profile.learned, let watts = profile.activeW, let efficiency = profile.efficiencyPct {
            LabeledContent(goalText("Typisch laadvermogen","Typical charging power"),
                           value: (watts / 1000).formatted(.number.precision(.fractionLength(0...1))) + " kW")
            LabeledContent(goalText("Geschat laadverlies","Estimated charging loss"),
                           value: (100-efficiency).formatted(.number.precision(.fractionLength(0...1))) + "%")
        }
        Text(goalText("Een vergelijkbaar vertrek met minstens 10 procentpunt extra lading, voldoende actieve laadtijd en een betrouwbaar rendement.",
                      "A comparable departure with at least 10 percentage points gained, sufficient active charging and reliable efficiency."))
        Button(goalText("Bekijk meetgegevens","View readings"), action: readings)
    }
}

private struct CandidateCosts: View {
    let result: CarComparison.Candidate
    let total: Int
    let profile: CarComparison.Profile

    private func kWh(_ wh: Int) -> String {
        (Double(wh) / 1000).formatted(.number.precision(.fractionLength(0...2)))
    }

    var body: some View {
        DisclosureGroup {
            VStack(alignment: .leading, spacing: 10) {
                Text(profile.learned && result.count >= profile.reviewMinimum
                     ? goalText("Genoeg metingen voor beoordeling","Enough readings for review")
                     : goalText("Nog aan het meten","Collecting readings")).font(.headline)
                Text(goalText("Voor beoordeling","For review") + " · \(profile.minimum) " +
                     goalText("profielmetingen","profile readings") + " · \(profile.reviewMinimum) " +
                     goalText("ritten met beide plannen","trips with both plans")).font(.footnote)
                Text(goalText("Alleen dezelfde ritten, bij gelijk laadvolume. Tibber regelt het laden.",
                              "Same departures and charge volume only. Tibber still controls charging."))
                    .font(.footnote)
                if result.count > 0, let actual = result.measured, let original = result.initial, let trial = result.trial {
                    LabeledContent(goalText("Gemeten onder Tibber", "Measured under Tibber"), value: trialMoney(Double(actual)))
                    LabeledContent(goalText("Oorspronkelijk EMS-plan", "Original EMS plan"), value: trialMoney(Double(original)))
                    LabeledContent(goalText("Nieuwe simulatie", "New simulation"), value: trialMoney(Double(trial)))
                    if let sun = result.measuredSolarWh, let simulated = result.solarWh {
                        LabeledContent(goalText("Eigen zon · gemeten → nieuw","Own solar · measured → new"),
                                       value: kWh(sun) + " → " + kWh(simulated) + " kWh")
                    }
                    Text(goalText("Nieuw tegenover gemeten","New vs measured") +
                         " · \(result.cheaper)× " + goalText("goedkoper","cheaper") +
                         " · \(result.dearer)× " + goalText("duurder","dearer")).font(.footnote)
                }
                ForEach(result.excluded.keys.sorted(), id: \.self) { key in
                    Text(String(result.excluded[key] ?? 0) + " × " +
                         (key == "missing" ? goalText("Geen nieuwe simulatie","No new simulation") : revisionReason(key)))
                        .font(.footnote)
                }
            }.fixedSize(horizontal: false, vertical: true)
        } label: {
            Text(goalText("Nieuwe laadplanning","New charging plan") + " · \(result.count) / \(total)")
                .frame(minHeight: 44).fixedSize(horizontal: false, vertical: true)
        }
    }
}

private struct TrialZIP: FileDocument {
    static var readableContentTypes: [UTType] { [.zip] }
    let bytes: Data
    init(_ data: Data) { bytes = data }
    init(configuration: ReadConfiguration) throws { throw CocoaError(.fileReadUnsupportedScheme) }
    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
        FileWrapper(regularFileWithContents: bytes)
    }
}

private struct TrialDownload: View {
    let profile: CarComparison.Profile
    @Environment(DashboardStore.self) private var dashboard
    @State private var preparing = false
    @State private var saving = false
    @State private var document: TrialZIP?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(goalText("Laadgegevens","Charging data")).font(.headline)
            Text(String(profile.days) + goalText(" dagen · alles in één ZIP"," days · one ZIP file"))
            Text("CSV · " + String(profile.sessions) + goalText(" laadbeurten · "," sessions · ") +
                 String(profile.departures) + goalText(" vertrekken en beschikbare kwartieren"," departures and available intervals"))
            Text(goalText("JSON · Proefplannen en uitkomsten","JSON · Trial plans and results"))
            Text(goalText("TXT · Leeswijzer","TXT · Reading guide"))
            Text(goalText("Laadtijden en verbruik kunnen laten zien wanneer je thuis bent. Deel bewust.",
                          "Charging times and usage can reveal when you are home. Share with care."))
                .font(.footnote).foregroundStyle(.secondary)
            if failed {
                Text(goalText("Opslaan mislukt. Controleer je verbinding en toegang en probeer opnieuw.",
                              "Save failed. Check your connection and permissions and try again."))
            }
            Button { preparing = true } label: {
                Label(goalText("Bewaar ZIP","Save ZIP"), systemImage: "arrow.down.to.line")
                    .frame(maxWidth: .infinity, minHeight: 34)
            }.buttonStyle(.borderedProminent).buttonBorderShape(.capsule)
                .disabled(preparing || saving)
            if preparing { ProgressView() }
        }
        .task(id: preparing) {
            guard preparing else { return }
            defer { preparing = false }
            failed = false
            guard let client = dashboard.installationReadClient else { failed = true; return }
            let revision = dashboard.connectionRevision
            do {
                let data = try await client.fetchTrialArchive()
                guard !Task.isCancelled, revision == dashboard.connectionRevision else { return }
                document = TrialZIP(data)
                saving = true
            } catch { failed = !Task.isCancelled }
        }
        .fileExporter(isPresented: $saving, document: document, contentType: .zip,
                      defaultFilename: "EMS-laadproef") { result in
            if case .failure = result { failed = true }
            document = nil
        }
    }
}
