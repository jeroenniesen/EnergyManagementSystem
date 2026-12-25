import SwiftUI
import WatchConnectivity

@main
struct EMSWatch: App {
    var body: some Scene {
        WindowGroup { WristView() }
    }
}

@MainActor
final class Phone: NSObject, WCSessionDelegate, ObservableObject {
    @Published var readings: [GoalReading] = []
    @Published var busy = true
    private var generation = 0
    private var active = false

    func setActive(_ visible: Bool) {
        active = visible
        generation += 1
        readings = []
        if visible { refresh() } else { busy = false }
    }

    func refresh() {
        guard active else { return }
        generation += 1
        let request = generation
        busy = true
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(12))
            guard let self, self.busy, self.generation == request else { return }
            self.generation += 1
            self.readings = []
            self.busy = false
        }
        let session = WCSession.default
        if session.activationState != .activated {
            session.delegate = self
            session.activate()
            return
        }
        guard session.isReachable else { readings = []; busy = false; return }
        // WatchConnectivity calls both handlers on its own queue. Explicit
        // Sendable closures prevent inherited MainActor isolation at entry.
        session.sendMessageData(Data([1])) { @Sendable [weak self] data in
            Task { @MainActor in self?.accept(data, request) }
        } errorHandler: { @Sendable [weak self] _ in
            Task { @MainActor in self?.accept(Data(), request) }
        }
    }

    private func accept(_ data: Data, _ request: Int) {
        guard active, request == generation else { return }
        readings = (try? JSONDecoder().decode([GoalReading].self, from: data)) ?? []
        busy = false
    }

    nonisolated func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState,
                             error: Error?) {
        Task { @MainActor in
            if state == .activated { self.refresh() } else { self.busy = false }
        }
    }

    nonisolated func sessionReachabilityDidChange(_ session: WCSession) {
        Task { @MainActor in self.refresh() }
    }
}

private struct WristView: View {
    @Environment(\.scenePhase) private var phase
    @Environment(\.locale) private var locale
    @StateObject private var phone = Phone()
    @State private var selected: GoalReading.ID?
    private var nl: Bool { locale.language.languageCode?.identifier == "nl" }

    var body: some View {
        NavigationStack {
            TimelineView(.periodic(from: .now, by: 1)) { context in
                ScrollView {
                    if phone.readings.isEmpty {
                        if phone.busy { ProgressView() }
                        else {
                            Text(nl ? "Ontgrendel je iPhone en open EMS." : "Unlock your iPhone and open EMS.")
                            Button(nl ? "Opnieuw" : "Retry") { phone.refresh() }
                        }
                    } else if let selected {
                        if let r = phone.readings.first(where: { $0.id == selected }) {
                            dial(r, context.date)
                            if r.tibber { Text(nl ? "Tibber regelt het laden" : "Charging by Tibber").font(.caption) }
                        } else { Text(nl ? "Doel gewijzigd" : "Goal changed") }
                        Button(nl ? "Terug" : "Back") { self.selected = nil }
                    } else {
                        ForEach(phone.readings) { r in
                            Button { selected = r.id } label: { dial(r, context.date) }.buttonStyle(.plain)
                        }
                    }
                }
            }
            .navigationTitle("EMS")
        }
        .privacySensitive()
        .onChange(of: phase, initial: true) { _, value in
            selected = nil
            phone.setActive(value == .active)
        }
        .task(id: phase) {
            guard phase == .active else { return }
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(60)) } catch { return }
                phone.refresh()
            }
        }
    }

    private func dial(_ r: GoalReading, _ now: Date) -> some View {
        VStack(spacing: 4) {
            Label((r.demo ? "Demo · " : "") + r.subject.title(nl), systemImage: r.subject.symbol).foregroundStyle(.mint)
            if let level = r.level(now) {
                Gauge(value: level, in: 0...100) { EmptyView() } currentValueLabel: {
                    Text(GoalReading.pct(level)).minimumScaleFactor(0.55)
                }.gaugeStyle(.accessoryCircularCapacity).tint(.mint)
            }
            Text(r.verdict(now, nl: nl)).font(.headline)
            if let goal = r.goalLine(now, nl: nl) { Text(goal).font(.caption) }
            Text(r.stamp(now, nl: nl)).font(.caption2).foregroundStyle(.secondary)
        }.frame(maxWidth: .infinity).padding(.bottom, 8)
    }
}

extension GoalReading: Identifiable {
    public var id: String { identity }
}
