import SwiftUI
import WidgetKit
import ActivityKit
import EMSControlCore

private var dutch: Bool { Locale.current.language.languageCode?.identifier == "nl" }
private var scheme: String { String((Bundle.main.bundleIdentifier ?? "").dropLast(".widget".count)) }

struct ReadingEntry: TimelineEntry {
    let date: Date
    let reading: GoalReading?
    let link: GoalLink?
}

struct ReadingProvider: TimelineProvider {
    let subject: GoalSubject

    func placeholder(in context: Context) -> ReadingEntry {
        ReadingEntry(date: .now, reading: nil, link: nil)
    }

    func getSnapshot(in context: Context, completion: @escaping @Sendable (ReadingEntry) -> Void) {
        if context.isPreview {
            let now = Date()
            let preview = GoalReading.example(subject, now: now)
            completion(ReadingEntry(date: now, reading: preview, link: nil))
        } else {
            Task { completion(await entries()[0]) }
        }
    }

    func getTimeline(in context: Context, completion: @escaping @Sendable (Timeline<ReadingEntry>) -> Void) {
        Task {
            let items = await entries()
            completion(Timeline(entries: items, policy: .after(Date().addingTimeInterval(900))))
        }
    }

    private func entries() async -> [ReadingEntry] {
        let missing = [ReadingEntry(date: .now, reading: nil, link: nil)]
        guard let scope = AppGroupConfigStore().goalScope,
              let config = AppGroupConfigStore().load(), !AppGroupConfigStore().isDemoModeActive else { return missing }
        let client = APIClient(baseURL: config.baseURL, token: config.token, transport: WidgetTransport(timeout: 5))
        guard let reading = try? await client.goalReading(subject), AppGroupConfigStore().goalScope == scope,
              AppGroupConfigStore().load() == config else { return missing }
        let link = GoalLink(reading, scope: scope)
        var dates = [Date()]
        while let last = dates.last, let next = reading.nextChange(last), next.timeIntervalSince(last) < 86400 {
            dates.append(next)
        }
        return dates.map { ReadingEntry(date: $0, reading: reading, link: link) }
    }
}

struct HomeGoalWidget: Widget {
    var body: some WidgetConfiguration { goalConfiguration(.home) }
}

struct CarGoalWidget: Widget {
    var body: some WidgetConfiguration { goalConfiguration(.car) }
}

@MainActor private func goalConfiguration(_ subject: GoalSubject) -> some WidgetConfiguration {
        StaticConfiguration(kind: "EMS.Goal." + subject.rawValue, provider: ReadingProvider(subject: subject)) { entry in
            Group {
                if let reading = entry.reading {
                    ReadingView(reading: reading, date: entry.date)
                } else {
                    Label("Open EMS", systemImage: subject.symbol)
                }
            }
            .privacySensitive()
            .containerBackground(.background, for: .widget)
            .widgetURL(entry.link?.url(scheme))
        }
        .configurationDisplayName(Text(subject.title(dutch)))
        .description(Text(dutch ? "Bekijk je meting en doel." : "Check your reading and goal."))
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryRectangular, .accessoryCircular, .accessoryInline])
}

private struct ReadingView: View {
    @Environment(\.widgetFamily) var family
    let reading: GoalReading
    let date: Date
    var body: some View {
        let now = max(date, Date())
        let level = reading.level(now).map(GoalReading.pct) ?? "—"
        let name = (reading.demo ? "Demo · " : "") + reading.subject.title(dutch)
        let stamp = reading.stamp(now, nl: dutch)
        Group {
            switch family {
            case .accessoryInline:
                Text(name + " " + level + " · " + stamp)
            case .accessoryCircular:
                VStack(spacing: 0) {
                    Image(systemName: reading.subject.symbol)
                    Text(reading.demo ? "Demo" : level).font(.caption.bold()).minimumScaleFactor(0.65)
                }.widgetAccentable()
            case .accessoryRectangular:
                VStack(alignment: .leading) {
                    Label(name + " " + level, systemImage: reading.subject.symbol).bold()
                    Text(stamp).font(.caption)
                }
            default:
                VStack(alignment: .leading, spacing: 4) {
                    Label(name, systemImage: reading.subject.symbol).font(.caption.bold()).widgetAccentable()
                    Text(level).font(.title.bold()).minimumScaleFactor(0.7)
                    if let goal = reading.goalLine(now, nl: dutch) { Text(goal).font(.caption) }
                    if family == .systemMedium { Text(reading.verdict(now, nl: dutch)).font(.headline) }
                    Text(stamp).font(.caption).foregroundStyle(.secondary)
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(reading.summary(now, nl: dutch))
    }
}

private struct LiveGoalView: View {
    let context: ActivityViewContext<EMSActivity>
    var body: some View {
        let r = context.state
        let now = Date()
        let current = !context.isStale && r.hasGoal(now) && r.level(now) != nil
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Label(r.subject.title(dutch), systemImage: r.subject.symbol).bold()
                Spacer()
                Text(current ? r.level(now).map(GoalReading.pct) ?? "—" : "—").font(.title2.bold())
            }
            if current, let level = r.level(now), let target = r.target {
                ProgressView(value: level, total: max(level, target, 1)).tint(.mint)
                Text(r.goalLine(now, nl: dutch) ?? "").font(.subheadline)
                Text(r.verdict(now, nl: dutch) + (r.tibber ? " · Tibber" : ""))
            } else {
                Text(dutch ? "Open EMS voor een nieuwe meting" : "Open EMS for an update")
            }
            Text(r.stamp(now, nl: dutch)).font(.caption).foregroundStyle(.secondary)
        }.privacySensitive()
    }
}

struct GoalActivityWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: EMSActivity.self) { context in
            LiveGoalView(context: context).padding().widgetURL(context.attributes.link.url(scheme))
        } dynamicIsland: { context in
            let stale = context.isStale || !context.state.hasGoal(.now)
            let value = stale ? "—" : context.state.level(.now).map(GoalReading.pct) ?? "—"
            return DynamicIsland {
                DynamicIslandExpandedRegion(.bottom) { LiveGoalView(context: context) }
            } compactLeading: {
                Image(systemName: context.state.subject.symbol).foregroundStyle(.mint).privacySensitive()
            } compactTrailing: {
                Text(value).monospacedDigit().privacySensitive()
            } minimal: {
                Image(systemName: stale ? "clock" : context.state.subject.symbol).privacySensitive()
            }.widgetURL(context.attributes.link.url(scheme))
        }
    }
}
