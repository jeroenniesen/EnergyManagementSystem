import SwiftUI
import EMSControlCore

struct ChatView: View {
    @Environment(NotificationRouter.self) private var router
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(\.colorScheme) private var colorScheme

    let store: ChatStore
    var topic: HelpTopic? = nil
    @Environment(\.dismiss) private var dismiss

    @State private var input = ""
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var selectedQuestion: FAQItem.ID?
    @State private var showSessionDetails = false
    @FocusState private var composing: Bool
    @Environment(\.dynamicTypeSize) private var typeSize

    private var theme: EMSTheme {
        colorScheme == .dark ? .dark : .light
    }

    private var sessionContext: ChatScreenSessionContext {
        if let client = dashboardStore.client {
            return .live(client)
        }
        if dashboardStore.demoSessionActive {
            return .demo
        }
        return .disconnected
    }

    private var sessionSignature: String {
        switch sessionContext {
        case .live(let client):
            "live:\(client.baseURL.absoluteString)|\(client.token ?? "")"
        case .demo:
            "demo"
        case .disconnected:
            "disconnected"
        }
    }

    var body: some View {
        NavigationStack {
            ZStack {
                themeColor(theme.background)
                    .ignoresSafeArea()

                DuoViewport { layout in
                    let table = layout.table
                    let columns = layout.columns
                    let panes = columns.map { AnyLayout(HStackLayout(alignment: .top, spacing: $0.gap)) }
                        ?? AnyLayout(VStackLayout(spacing: table?.gap ?? 0))
                    let split = columns != nil || table != nil
                    panes {
                        if split {
                            ScrollView {
                                VStack(alignment: .leading, spacing: 16) { guidance(split: true) }
                                    .padding(16)
                            }
                            .frame(width: columns?.leading, height: table?.top)
                            .clipped()
                            .accessibilityElement(children: .contain)
                            .accessibilityIdentifier("chat.guidance")
                        }
                        conversationPane(includingGuidance: !split)
                            .frame(width: columns?.trailing, height: table?.bottom)
                    }
                }
            }
            .emsDemoBanner()
            .navigationTitle(goalText("Assistent", "Assistant"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if composing {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button("Done") { composing = false }
                            .accessibilityIdentifier("chat.dismissKeyboard")
                    }
                }
                if topic != nil {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Close", systemImage: "xmark") { dismiss() }.labelStyle(.iconOnly)
                            .accessibilityIdentifier("chat.close")
                    }
                }
            }
            .onChange(of: router.assistantDay?.day, initial: true) { _, day in
                if day != nil && topic == nil { selectedQuestion = "app.week" }
            }
            .onChange(of: sessionSignature) { _, _ in
                input = ""
                selectedQuestion = nil
                composing = false
                showSessionDetails = false
            }
            .task(id: sessionSignature) {
                await synchronizeStore()
            }
        }
    }

    private func conversationPane(includingGuidance: Bool) -> some View {
        VStack(spacing: 0) {
            ScrollViewReader { reader in
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        if includingGuidance {
                            guidance(split: false)
                        } else if let selected = activeQuestion {
                            VStack(alignment: .leading, spacing: 10) {
                                Text(display(selected.question)).font(.headline)
                                answer(selected)
                            }
                        }
                        if let error = store.lastError, !error.isEmpty {
                            statusCard(title: "Chat unavailable", detail: error, accent: theme.error)
                        }
                        if !store.messages.isEmpty {
                            Text("Conversation").font(.headline).accessibilityAddTraits(.isHeader)
                            ForEach(store.messages) { message in
                                ChatBubble(message: message, theme: theme, demo: store.isDemoMode)
                                    .id(message.id)
                            }
                        } else if !includingGuidance && activeQuestion == nil {
                            Label("Select a question to see the answer.", systemImage: "text.bubble")
                                .foregroundStyle(themeColor(theme.muted))
                        }
                        if store.isBusy { ProgressView("Preparing answer…") }
                        if !store.canSendFreeform {
                            Text(LocalizedStringKey(disabledReason)).font(.footnote)
                            Link("EMS support", destination: AppLinks.supportURL())
                                .frame(minHeight: 44)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(16)
                }
                .scrollDismissesKeyboard(.interactively)
                .onChange(of: store.messages.last?.id) { _, id in
                    if let id { reader.scrollTo(id, anchor: .bottom) }
                }
                .onChange(of: selectedQuestion) { _, id in
                    if let id { reader.scrollTo(id, anchor: .center) }
                }
            }
            if store.canSendFreeform { composerCard }
        }
        .clipped()
    }

    // Built-in answers explain how the app works and never claim to know the current plan.
    // The installation's own answers remain available even when free-form chat is turned off.
    private var questions: [FAQItem] {
        let local = [
            FAQItem(key: "app.flow", question: String(localized: "How do I read the power flows?"),
                    answer: String(localized: "To grid means exporting electricity. From grid means buying it. Charging stores energy in the battery. Discharging supplies power.")),
            FAQItem(key: "app.savings", question: String(localized: "How is my saving calculated?"),
                    answer: String(localized: "EMS compares the same home with and without a battery, keeping solar and usage equal. Savings include battery wear. Open Insights for the amounts.")),
            FAQItem(key: "app.charging", question: String(localized: "Who starts the car charger?"),
                    answer: goalText("Bij Auto zie je wie het laden regelt. Een proefplan verandert je laadschema niet.",
                                     "Check Car to see who controls charging. A trial plan leaves your schedule unchanged.")),
            FAQItem(key: "app.wash", question: String(localized: "How do I use the wash tip?"),
                    answer: String(localized: "Check whether your appliance asks for a start or finish time. Set the timer yourself. EMS never starts your appliance."))
        ]
        let keys = Set(store.faqItems.map(\.key))
        var contextual: [FAQItem] = []
        if let day = router.assistantDay, let saved = day.savedEur, let baseline = day.baselineCostEur,
           let grid = day.gridCostEur, let wear = day.batteryCostEur {
            func money(_ n: Double) -> String { n.formatted(.currency(code: "EUR")) }
            let provisional = day.provisional == true ? goalText(" (voorlopig)", " (provisional)") : ""
            let parts = [goalText("Zonder batterij ", "Without the battery ") + money(baseline),
                         goalText("netkosten ", "grid costs ") + money(grid),
                         goalText("slijtage ", "wear ") + money(wear)]
            let answer = day.day + " · " + money(saved) + provisional + "\n" + parts.joined(separator: " − ")
            contextual.append(FAQItem(key: "app.week", question: goalText("Waar komt mijn besparing vandaan?",
                                                                        "Where do my savings come from?"),
                                      answer: answer))
        } else if let day = router.assistantDay {
            contextual.append(FAQItem(key: "app.week", question: goalText("Mijn week", "My week"),
                                      answer: day.day + goalText(" · Geen volledige berekening beschikbaar.",
                                                                 " · No complete calculation available.")))
        }
        let answers = store.faqItems.map { item in
            FAQItem(key: item.key, question: goalText(item.questionNl ?? item.question, item.question),
                    answer: goalText(item.answerNl ?? item.answer, item.answer))
        }
        return contextual + answers + local.filter { !keys.contains($0.key) }
    }

    private var activeQuestion: FAQItem? {
        questions.first { $0.id == selectedQuestion }
    }

    private func display(_ value: String) -> String {
        store.isDemoMode ? NSLocalizedString(value, comment: "Demo FAQ") : value
    }

    @ViewBuilder private func guidance(split: Bool) -> some View {
        let items = questions
        let related = topic.flatMap { topic in items.first { display($0.question) == topic.question } }
        if let topic {
            VStack(alignment: .leading, spacing: 10) {
                Label("About this screen", systemImage: "info.circle")
                    .font(.subheadline.bold()).foregroundStyle(themeColor(theme.accent))
                Text(topic.title).font(.title2.bold())
                if let status = topic.status {
                    LabeledContent("Status", value: topic.statusLabel(status))
                }
                if let date = topic.date {
                    LabeledContent("Context time", value: date.formatted(date: .abbreviated, time: .shortened))
                }
                if let related {
                    Text(display(related.answer))
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("chat.context.answer")
                } else if !store.canSendFreeform {
                    Text(topic.question).font(.subheadline.weight(.medium))
                }
                if store.canSendFreeform {
                    Button {
                        if input.isEmpty { input = topic.question }
                        composing = true
                    } label: {
                        Label(input.isEmpty ? topic.question : String(localized: "Edit your question"), systemImage: "square.and.pencil")
                            .font(.subheadline.bold())
                            .multilineTextAlignment(.leading)
                            .padding(.horizontal, 12).padding(.vertical, 8)
                            .frame(maxWidth: .infinity, minHeight: 44)
                            .emsControlSurface(theme, interactive: true)
                    }
                    .disabled(store.isBusy)
                    .accessibilityIdentifier("chat.useQuestion")
                    Text("Review your question before sending. The screen name and any status and time are included.")
                        .font(.footnote).foregroundStyle(themeColor(theme.muted))
                }
            }
            .font(.subheadline)
            .padding(16)
            .residentPanel(theme, prominent: true)
        } else {
            VStack(alignment: .leading, spacing: 6) {
                Text("What would you like to know?").font(.title2.bold())
                Button { router.openDay() } label: {
                    Label(router.assistantDay != nil ? goalText("Terug naar mijn week", "Back to my week")
                          : goalText("Waarom kiest EMS hiervoor?", "Why did EMS choose this?"), systemImage: "calendar")
                        .multilineTextAlignment(.leading).frame(minHeight: 44)
                }.accessibilityIdentifier("assistant.openDay")
                if store.isDemoMode {
                    Text("Demo chat stays in memory for this session only.")
                        .font(.footnote).foregroundStyle(themeColor(theme.muted))
                } else {
                    DisclosureGroup(isExpanded: $showSessionDetails) {
                        Text(store.canSendFreeform ? LocalizedStringKey("Questions enabled") : "FAQ only")
                        LabeledContent("Mode", value: modeLabel)
                        LabeledContent("Answer language", value: languageLabel)
                    } label: {
                        Label(headerTitle, systemImage: "house")
                            .font(.subheadline.bold()).frame(minHeight: 44)
                    }
                    .font(.footnote)
                }
            }
        }

        VStack(alignment: .leading, spacing: 8) {
            Text("Quick answers").font(.headline).accessibilityAddTraits(.isHeader)
            VStack(spacing: 0) {
                let visible = items.filter { $0.id != related?.id }
                ForEach(visible) { item in
                    let selected = selectedQuestion == item.id
                    if item.id != visible.first?.id { Divider().padding(.leading, 14) }
                    Button {
                        withAnimation(EMSMotion.disclosure(reduceMotion)) {
                            selectedQuestion = selected ? nil : item.id
                        }
                        composing = false
                    } label: {
                        HStack(spacing: 12) {
                            Text(display(item.question))
                                .font(.subheadline.weight(.semibold))
                                .multilineTextAlignment(.leading)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Image(systemName: "chevron.right")
                                .rotationEffect(.degrees(selected ? 90 : 0))
                                .font(.footnote.weight(.semibold)).accessibilityHidden(true)
                        }
                        .foregroundStyle(themeColor(selected ? theme.accent : theme.text))
                        .padding(.horizontal, 14).padding(.vertical, 12)
                        .frame(minHeight: 50)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                    .accessibilityIdentifier("chat.faq." + item.key)
                    if selected && !split {
                        answer(item).padding(.horizontal, 14).padding(.bottom, 14).transition(.opacity)
                    }
                }
            }
            .residentPanel(theme)
        }
    }

    private func answer(_ item: FAQItem) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(display(item.answer))
                .font(.body)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("chat.answer")
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .residentPanel(theme, prominent: true)
        .id(item.id)
    }

    private var composerCard: some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField(typeSize.isAccessibilitySize ? LocalizedStringKey("Question") : "Ask a question",
                      text: $input, axis: .vertical)
                .focused($composing)
                .lineLimit(1...3)
                .accessibilityIdentifier("chat.question.field")
                .textInputAutocapitalization(.sentences)
                .disabled(store.isBusy)
                .padding(.leading, 14)
                .frame(minHeight: 44)
            Button {
                let question = input
                input = ""
                let example = store.isDemoMode ? questions.first { display($0.question) == question }?.answer : nil
                Task { await store.send(question: question, context: topic?.promptContext, demoAnswer: example) }
            } label: {
                Image(systemName: "arrow.up.circle.fill")
                    .font(.title)
                    .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
                    .frame(width: 44, height: 44)
            }
            .accessibilityLabel("Send question")
            .accessibilityIdentifier("chat.send")
            .disabled(store.isBusy || input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
        .padding(5)
        .emsControlSurface(theme)
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
    }

    private var headerTitle: String {
        switch sessionContext {
        case .live:
            dashboardStore.snapshot?.serverName ?? String(localized: "Connected EMS")
        case .demo:
            "Demo EMS"
        case .disconnected:
            String(localized: "Connect to your EMS")
        }
    }

    private var modeLabel: String {
        store.explainerStatus?.mode.replacingOccurrences(of: "_", with: " ").capitalized ?? String(localized: "Unavailable")
    }

    private var languageLabel: String {
        guard let language = store.explainerStatus?.language else { return String(localized: "Unavailable") }
        switch language.lowercased() {
        case "nl":
            return String(localized: "Dutch")
        case "en":
            return String(localized: "English")
        default:
            return language.uppercased()
        }
    }

    private var disabledReason: String {
        switch sessionContext {
        case .disconnected:
            return "Connect to a server or open Demo mode to ask free-form questions."
        case .demo:
            return ""
        case .live:
            return "Free-form chat follows the server explainer state and is currently disabled."
        }
    }

    private func statusCard(title: LocalizedStringKey, detail: String, accent: HexColor) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(themeColor(theme.text))
            Text(detail)
                .font(.footnote)
                .foregroundStyle(themeColor(theme.muted))
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(themeColor(theme.panel))
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay {
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(themeColor(accent), lineWidth: 1)
        }
    }

    private func synchronizeStore() async {
        switch sessionContext {
        case .live(let client):
            await store.updateSession(client: client, mode: .live)
        case .demo:
            await store.updateSession(client: nil, mode: .demo)
        case .disconnected:
            await store.updateSession(client: nil, mode: .disconnected)
        }
    }
}

private struct ChatBubble: View {
    let message: ChatMessage
    let theme: EMSTheme
    let demo: Bool

    var body: some View {
        HStack {
            if message.role == .user { Spacer(minLength: 22) }
            VStack(alignment: .leading, spacing: 6) {
                Text(demo && message.role == .assistant
                     ? NSLocalizedString(message.text, comment: "Demo answer") : message.text)
                    .font(.body).textSelection(.enabled)
                if let source = message.source, let time = message.receivedAt {
                    Text("Source: \(source) · Answered \(time.formatted(date: .omitted, time: .shortened))")
                        .font(.caption)
                        .foregroundStyle(themeColor(theme.muted))
                }
            }
            .foregroundStyle(themeColor(message.role == .user ? theme.background : theme.text))
            .padding(14)
            .frame(maxWidth: .infinity, alignment: message.role == .user ? .trailing : .leading)
            .background(themeColor(message.role == .user ? theme.accent : theme.secondaryPanel))
            .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .stroke(themeColor(message.role == .user ? theme.accent : theme.line), lineWidth: 1)
            }
            if message.role == .assistant { Spacer(minLength: 22) }
        }
    }
}

private enum ChatScreenSessionContext {
    case disconnected
    case demo
    case live(APIClient)
}

struct HelpTopic: Identifiable {
    let title: String
    let question: String
    let status: String?
    let date: Date?
    var id: String { title }

    func statusLabel(_ status: String) -> String {
        switch status {
        case "complete": String(localized: "Complete")
        case "data_stale": String(localized: "Waiting for fresh plan data")
        case "paused_safely": String(localized: "Battery plan paused")
        case "behind_target": String(localized: "Battery behind target")
        case "on_track": String(localized: "Battery plan is on track")
        case "needs_topup": String(localized: "Grid top-up planned")
        case "provisional": String(localized: "Provisional")
        default: status.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    var promptContext: String {
        [title, status, date?.ISO8601Format()].compactMap { $0 }.joined(separator: " · ")
    }
}

private struct RequestEMSHelpKey: EnvironmentKey {
    static let defaultValue: @MainActor (HelpTopic) -> Void = { _ in }
}

extension EnvironmentValues {
    var requestEMSHelp: @MainActor (HelpTopic) -> Void {
        get { self[RequestEMSHelpKey.self] }
        set { self[RequestEMSHelpKey.self] = newValue }
    }
}
