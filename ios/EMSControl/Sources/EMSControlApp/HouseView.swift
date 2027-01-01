import SwiftUI
import EMSControlCore

private let kinds = ["charger","meter","battery","solar","heat","load"]
private func caption(_ key: String) -> String {
    switch key {
    case "grid": goalText("P1-hoofdmeter", "P1 grid meter")
    case "meter": goalText("Tussenmeter", "Submeter")
    case "charger": goalText("Laadpaal", "Charger")
    case "heat": goalText("Verwarming", "Heating")
    case "battery": goalText("Thuisaccu", "Home battery")
    case "solar": goalText("Zonnepanelen", "Solar panels")
    case "load": goalText("Apparaat", "Appliance")
    case "pump": goalText("Warmtepomp", "Heat pump")
    case "hybrid": goalText("Hybride warmtepomp", "Hybrid heat pump")
    case "district": goalText("Stadswarmte", "District heating")
    case "gas": goalText("Cv-ketel", "Gas boiler")
    case "electric": goalText("Elektrisch", "Electric")
    case "boiler": goalText("Boiler", "Water heater")
    case "none": goalText("Geen", "None")
    case "unknown": goalText("Onbekend", "Unknown")
    case "missing": goalText("Geen actuele meting", "No current reading")
    case "overlap": goalText("De meters tellen op tot meer dan het totaal. Meet een meter de andere al mee?", "Meter readings exceed the total. Does one include another?")
    case "duplicate": goalText("Bron al gekoppeld", "Meter already linked")
    case "scope": goalText("Kies het meetgebied", "Select the monitored area")
    case "generation": goalText("Controleer zon en batterij", "Check solar and battery")
    case "source": goalText("Controleer de bron", "Check source")
    default: key
    }
}

private func powerText(_ watts: Int?) -> String {
    guard let watts else { return "—" }
    return (Double(watts) / 1000).formatted(.number.precision(.fractionLength(0...2))) + " kW"
}

private extension HouseNode {
    var title: String { name.isEmpty ? caption(kind) : name }
    var icon: String {
        switch kind {
        case "charger": "ev.charger"
        case "heat": "fan"
        case "battery": "battery.75percent"
        case "solar": "sun.max"
        case "grid": "gauge.with.dots.needle.67percent"
        case "meter": "chart.bar"
        default: "powerplug"
        }
    }
}

@MainActor @Observable
private final class HouseEditor {
    var snapshot: HouseSnapshot?
    var layout = HouseLayout()
    var selected = "grid"
    var deep = false
    var balance = false
    var adding = false
    var reviewing = false
    var dirty = false
    var busy = false
    var message = ""
    var revision = -1
    var demo: HouseSnapshot = .demo
    var appearance = AppearanceDraft()
    var guide = InstallationJourney()
    var guiding = false
    var results: [HomeDiscovery.Device]?
    var guideError = ""

    func select(_ id: String) {
        adding = false
        selected = id
        deep = true
        balance = false
        reviewing = false
    }

    func add(_ kind: String) {
        let parent = layout.nodes.first { $0.id == selected && $0.kind == "meter" }?.id ?? "grid"
        let node = HouseNode(kind: kind, parent: parent,
                             source: ["solar","battery"].contains(kind) ? kind : "")
        layout.nodes.append(node)
        dirty = true
        message = ""
        select(node.id)
    }

    func update(_ store: DashboardStore, _ session: InstallationSession, _ action: HouseAction? = nil) async {
        let current = store.connectionRevision
        if let action {
            guard !busy, current == revision, snapshot != nil else { return }
            if action == .activate && (session.data?.dirty(.meters) == true || session.data?.dirty(.charger) == true) {
                message = goalText("Bewaar eerst de wijzigingen aan de netaansluiting of laadpaal.", "Save changes to the grid connection or charger first.")
                return
            }
        } else if current != revision {
            snapshot = nil
            appearance = AppearanceDraft()
            guide = InstallationJourney()
            guiding = false
            results = nil
            guideError = ""
            revision = current
            dirty = false
            deep = false
            reviewing = false
            layout = HouseLayout()
        }
        busy = true
        message = ""
        defer { if revision == current { busy = false } }
        do {
            var next: HouseSnapshot
            if store.demoSessionActive {
                next = demo
                if let action {
                    next.demoChange(action, to: layout)
                    if action != .preview { demo = next }
                }
            } else {
                if store.installationReadClient == nil { await store.recheckHomeConnection() }
                guard current == store.connectionRevision, let client = store.installationReadClient else {
                    throw RemoteAccessFailure.notAvailableAway
                }
                next = try await client.houseLayout(action, current: snapshot, layout: layout)
                next.editable = next.editable && !client.usesDeviceAuthentication
            }
            guard current == store.connectionRevision, current == revision, !Task.isCancelled else { return }
            store.receiveAppearance(next.appearance)
            if let progress = next.journey, progress.revision > guide.revision {
                guide = progress
                results = nil
            }
            guideError = ""
            snapshot = next
            if action == .preview {
                reviewing = true
                deep = true
                return
            }
            layout = next.layout
            selected = layout.nodes.first { $0.kind == "charger" }?.id ?? "grid"
            balance = selected != "grid"
            reviewing = false
            deep = false
            dirty = false
            if action == .activate {
                let cars = layout.nodes.filter { $0.kind == "charger" }
                if cars.count == 1, let car = cars.first {
                    session.data?.accept(["house.charger_load_balancing":.bool(car.balancing && car.scope == "grid")], for: .charger)
                }
                message = goalText("Indeling bevestigd", "Layout confirmed")
            } else if action == .draft {
                message = goalText("Concept bewaard", "Draft saved")
            }
        } catch {
            guard revision == current, current == store.connectionRevision, !Task.isCancelled else { return }
            switch error {
            case APIClientError.httpStatus(409):
                message = goalText("Elders gewijzigd. Vernieuw eerst.", "Changed elsewhere. Refresh first.")
            case APIClientError.httpStatus(422):
                message = goalText("Controleer de indeling en metingen opnieuw.", "Please check layout and readings again.")
            default:
                message = goalText("Controleer je lokale verbinding, rechten en EMS-versie.", "Check local connection, permissions and EMS version.")
            }
        }
    }
}

struct HouseView: View {
    @Environment(DashboardStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @Environment(\.colorScheme) private var scheme
    let session: InstallationSession
    @State private var model = HouseEditor()
    @State private var device: AddChoice?
    @State private var confirm: String?
    private var theme: EMSTheme { scheme == .dark ? .dark : .light }
    private var accent: Color { themeColor(theme.accent) }
    private var editable: Bool { model.snapshot?.editable == true }

    private func fuseLabel(_ data: HouseSnapshot) -> String {
        var saved = session.data
        saved?.discard(.meters)
        let key = saved?.selection(.gridFuse)?.string ?? data.fuse
        if key == "custom", let watts = saved?.value(.gridLimit) { return watts.formatted() + " W" }
        return homeFuseLabel(key)
    }

    var body: some View {
        NavigationStack {
            Group {
                if let data = model.snapshot, model.revision == store.connectionRevision {
                    DuoViewport { layout in
                        if let columns = layout.columns {
                            columns.arrange { tree(data, compact: false) } trailing: { detail(data, compact: false) }
                        } else if let table = layout.table {
                            table.arrange { tree(data, compact: false) } lower: { detail(data, compact: false) }
                        } else if model.deep {
                            detail(data, compact: true)
                        } else {
                            tree(data)
                        }
                    }
                } else if model.busy {
                    ProgressView()
                } else {
                    Text(model.message).padding()
                }
            }
            .disabled(model.busy)
            .background(themeColor(theme.background))
            .navigationTitle(goalText("Mijn huis", "My home"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button { if model.dirty { confirm = "close" } else { dismiss() } } label: {
                        Image(systemName: "xmark")
                    }.accessibilityLabel("Close")
                }
                ToolbarItem(placement: .primaryAction) {
                    Button { if model.dirty { confirm = "refresh" } else { run(nil) } } label: {
                        Image(systemName: "arrow.clockwise")
                    }.accessibilityLabel(goalText("Vernieuwen","Refresh"))
                }
            }
            .disabled(model.busy)
            .confirmationDialog(confirm == "activate" ? goalText("Indeling bevestigen? De bediening blijft gelijk.", "Confirm layout? Control stays unchanged.") :
                goalText("Wijzigingen verwerpen?", "Discard changes?"),
                isPresented: Binding(get:{ confirm != nil },set:{ if !$0 { confirm = nil } }),
                titleVisibility: .visible, presenting: confirm) { choice in
                Button(choice == "activate" ? goalText("Bevestigen","Confirm") : goalText("Verwerp","Discard"),
                       role: choice == "activate" ? nil : .destructive) {
                    if choice == "close" { dismiss() }
                    else if choice == "refresh" { run(nil) }
                    else { run(choice == "activate" ? .activate : .discard) }
                }
                Button("Cancel", role: .cancel) {}
            }
        }
        .tint(accent)
        .interactiveDismissDisabled(model.dirty || model.busy)
        .sheet(item: $device) { choice in
            if let data = model.snapshot, model.revision == store.connectionRevision {
                if choice.kind == "charger" {
                    PeblarEditor(home: data, initialIP: choice.ip) { run(nil) }
                } else {
                    EquipmentEditor(home: data, choice: choice, session: session) { run(nil) }
                }
            }
        }
        .task(id: store.connectionRevision) {
            device = nil
            model.adding = false
            await model.update(store, session)
        }
    }

    private func run(_ action: HouseAction?) {
        model.adding = false
        Task { await model.update(store, session, action) }
    }

    @ViewBuilder private func peblarLink(_ config: HouseSnapshot.Peblar) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            if config.source == "environment" {
                Text(goalText("Laadpaal beheerd via de EMS-server.", "Charger managed by the EMS server."))
            } else if editable {
                Button { device = AddChoice(kind: "charger") } label: {
                    Label(config.ip == nil ? goalText("Laadpaal koppelen", "Connect charger")
                          : goalText("Peblar beheren", "Manage Peblar"), systemImage: "ev.charger")
                        .frame(minHeight: 44)
                }.accessibilityIdentifier("house.peblar").disabled(model.dirty)
                if model.dirty {
                    Text(goalText("Bewaar eerst je indeling als concept.", "Save your layout as a draft first."))
                }
            }
            if config.ip != nil || config.state != nil {
                let active = ["connected", "charging", "unplugged"].contains(config.state ?? "")
                Text((config.ip.map { $0 + " · " } ?? "") + (active
                     ? goalText("Verbonden · alleen uitlezen", "Connected · monitoring only")
                     : goalText("Geen actuele meting. Vernieuw voor de status.", "No current reading. Refresh for status.")))
            }
        }.font(.subheadline).frame(maxWidth: .infinity, alignment: .leading)
    }

    private func tree(_ data: HouseSnapshot, compact: Bool = true) -> some View {
        ScrollView {
            VStack(spacing: 10) {
                HStack {
                    VStack(alignment:.leading,spacing:4) {
                        Text((data.power["grid"] ?? 0) < 0 ? goalText("Teruglevering","Grid export") : goalText("Netafname","Net import")).font(.subheadline)
                        Text(powerText(data.power["grid"].map { abs($0) })).font(.title2.bold()).monospacedDigit()
                        if let at = data.at.flatMap(ISOTimestamp.parse) {
                            Text(at, style: .time).font(.caption)
                        }
                    }
                    Spacer()
                    if let image = EnergyHomeView.illustration(at: Date(), sky: nil) {
                        ArtImage(image:image).frame(maxWidth:175,maxHeight:116)
                            .accessibilityHidden(true)
                    }
                }.padding().background(accent.opacity(0.09), in: RoundedRectangle(cornerRadius:18))
                if editable {
                    AppearanceSettings(home:data, editor:$model.appearance).id(store.connectionRevision)
                    HomeSetupSteps(home:data,model:model,device:$device,fuse:fuseLabel(data),
                                   refresh:{ run(nil) }, review:{ run(.preview) })
                        .disabled(model.dirty)
                        .id(store.connectionRevision)
                }
                if let client = store.installationReadClient, client.usesDeviceAuthentication,
                   let url = installationWebLink(client.baseURL, fragment: "manage/settings/house") {
                    Link(destination: url) {
                        Label(goalText("Mijn huis beheren in de browser", "Manage my home in the browser"),
                              systemImage: "arrow.up.right.square").frame(minHeight: 44)
                    }
                } else if let config = data.peblar, config.ip != nil || config.source == "environment" {
                    peblarLink(config)
                }
                ForEach(model.layout.ordered) { node in
                    treeRow(node, data)
                }
                if editable && model.layout.nodes.count < 48 {
                    Button {
                        model.deep = true
                        model.adding = true
                    } label: {
                        Label(goalText("Meter of apparaat toevoegen","Add meter or device"),systemImage:"plus")
                            .frame(minHeight:44)
                    }.accessibilityIdentifier("house.add")
                }
                PlugSection(compact: true)
                if compact { actions(data, inTree:true) }
            }
            .padding(12)
        }
    }

    private func treeRow(_ n: HouseNode, _ data: HouseSnapshot) -> some View {
        let path = model.layout.ancestors(n).reversed().map(\.title)
        let selected = model.selected == n.id && !model.reviewing
        return Button { model.select(n.id) } label: {
            HStack(spacing:7) {
                if !path.isEmpty { Image(systemName:"arrow.turn.down.right").font(.caption).foregroundStyle(.secondary) }
                Image(systemName:n.icon).foregroundStyle(accent)
                VStack(alignment:.leading,spacing:3) {
                    Text(n.title).font(.body.weight(.medium))
                    Text((n.location.isEmpty ? path.last : n.location) ?? fuseLabel(data))
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer(minLength:4)
                Text(powerText(data.power[n.source])).font(.subheadline).monospacedDigit()
                Image(systemName:"chevron.right").font(.caption).foregroundStyle(.secondary)
            }
            .frame(minHeight:44).padding(9)
            .background(selected ? accent.opacity(0.14) : themeColor(theme.panel), in: RoundedRectangle(cornerRadius:15))
        }
        .buttonStyle(.plain)
        .accessibilityLabel((path+[n.title, data.labels[n.source] ?? caption(n.kind),powerText(data.power[n.source])]).joined(separator:", "))
        .accessibilityIdentifier("house.node."+n.id)
        .padding(.leading,CGFloat(min(path.count,3))*10)
    }

    @ViewBuilder private func gridConnection(_ data: HouseSnapshot) -> some View {
        let label = LabeledContent(goalText("Hoofdzekering", "Main fuse"), value: fuseLabel(data))
        if session.data?.selection(.gridFuse)?.string != nil {
            NavigationLink {
                InstallationView(page: .meters, session: session, split: false, navigate: { _ in })
                    .navigationTitle(goalText("Netaansluiting", "Grid connection"))
            } label: { label }
            .accessibilityIdentifier("house.gridFuse")
        } else {
            label
        }
    }

    private func detail(_ data: HouseSnapshot, compact: Bool) -> some View {
        Form {
            if compact {
                Button { model.adding = false; model.deep = false } label: {
                    Label(goalText("Mijn huis","My home"),systemImage:"chevron.left")
                }.accessibilityIdentifier("house.back")
            }
            if model.adding {
                AddOptions(home: data, model: model, device: $device)
            } else if model.reviewing {
                review(data)
            } else if let node = model.layout.nodes.first(where:{ $0.id == model.selected }) {
                Section {
                    if node.kind == "grid" {
                        gridConnection(data)
                    } else {
                        Label(node.title,systemImage:node.icon).font(.headline)
                    }
                    if node.kind == "charger" {
                        if let amps = session.data?.numbers[.circuit] {
                            NavigationLink {
                                InstallationView(page: .meters, session: session, split: false, navigate: { _ in })
                                    .navigationTitle(goalText("Netaansluiting", "Grid connection"))
                            } label: {
                                LabeledContent(goalText("Opgeslagen laadgroep", "Saved charger circuit"),
                                    value: amps > 0 ? amps.formatted() + goalText(" A per fase", " A per phase") : goalText("Onbekend", "Unknown"))
                            }
                            .accessibilityIdentifier("house.chargerCircuit")
                        }
                        Picker("",selection: Binding(get:{model.balance},set:{model.balance=$0})) {
                            Text(goalText("Aansluiting","Connection")).tag(false)
                            Text("Load balancing").tag(true)
                        }.pickerStyle(.segmented)
                    }
                }.listRowBackground(themeColor(theme.panel))
                HouseFields(model:model, node:node, data:data).disabled(!editable)
            }
            Section { actions(data, inTree:false) }.listRowBackground(themeColor(theme.panel))
        }
        .scrollContentBackground(.hidden)
    }

    @ViewBuilder private func actions(_ data: HouseSnapshot, inTree: Bool) -> some View {
        if store.demoSessionActive { Text(goalText("Voorbeeldwoning","Demo home")).font(.caption) }
        if !model.message.isEmpty { Text(model.message).font(.callout) }
        if !editable { Text(goalText("Alleen lezen", "Read only")).font(.footnote) }
        if data.draft { Text(goalText("Bewaard concept","Saved draft")).font(.footnote) }
        if model.dirty && editable {
            Button(goalText("Concept bewaren","Save draft")) { run(.draft) }.accessibilityIdentifier("house.save")
        }
        if editable && (data.draft || model.dirty) {
            Button(goalText("Concept verwerpen","Discard draft"),role:.destructive) { confirm="discard" }
        }
        if !model.reviewing || inTree {
            Button(goalText("Controleer indeling","Check layout")) {
                if editable { run(.preview) } else { model.reviewing = true;model.deep = true }
            }.accessibilityIdentifier("house.check").buttonStyle(.borderedProminent)
        } else if editable && data.report.issues.isEmpty {
            Button(goalText("Indeling bevestigen","Confirm layout")) { confirm="activate" }
                .buttonStyle(.borderedProminent)
        }
    }

    @ViewBuilder private func review(_ data: HouseSnapshot) -> some View {
        Section {
            if let total = data.report.total {
                LabeledContent(goalText("Verbruik inclusief auto","Home including car"),value:powerText(total))
            }
            ForEach(Array(data.report.issues.enumerated()),id:\.offset) { _, issue in
                if let n = model.layout.nodes.first(where: { $0.id == issue.node }) {
                    Button { model.select(n.id) } label: {
                        Label(n.title + " · " + caption(issue.code),systemImage:"exclamationmark.triangle")
                    }
                }
            }
            if editable, let suggestion = data.report.suggestion,
               let car = model.layout.nodes.first(where: { $0.id == suggestion.node }),
               let parent = model.layout.nodes.first(where: { $0.id == suggestion.parent }) {
                Button(goalText("Plaats \(car.title) onder \(parent.title)", "Move \(car.title) under \(parent.title)")) {
                    model.layout.move(car, to: parent.id)
                    model.dirty = true
                    model.select(car.id)
                }
            }
            ForEach(model.layout.ordered) { n in
                let aggregate = n.kind == "grid" || n.kind == "meter"
                if let value = aggregate ? data.report.residual[n.id] : data.power[n.source],
                   n.kind != "solar", n.kind != "battery" {
                    LabeledContent((aggregate ? goalText("Overig · ","Other · ") : "") + n.title,value:powerText(value))
                    if let total = data.report.total, total > 0, value > 0 {
                        ProgressView(value:min(1,Double(value)/Double(total)))
                    }
                }
            }
            let chargers = model.layout.nodes.filter { $0.kind == "charger" }
            if chargers.contains(where: { data.power[$0.source] == 0 }) {
                Text(goalText("De auto laadt nu niet. Controleer de aansluiting opnieuw tijdens het laden.",
                              "The car is idle. Check its connection again during charging.")).font(.footnote)
            }
            if chargers.count == 1, let car = chargers.first {
                LabeledContent(goalText("Load balancing hele woning","Whole-home balancing"),
                    value:car.balancing && car.scope == "grid" ? goalText("Ja","Yes") : goalText("Nee","No"))
            }
            Text(data.report.issues.isEmpty ? goalText("De metingen passen op dit moment bij de indeling. Bevestigen wijzigt de bediening niet.","The current readings fit this layout. Confirming does not change control.") : goalText("Controleer de koppelingen of bewaar een concept.","Check connections or save a draft."))
                .font(.footnote)
        } header: { Text(goalText("Controleer je indeling","Check your layout")) }
        .listRowBackground(themeColor(theme.panel))
    }
}

private struct HouseFields: View {
    let model: HouseEditor
    let node: HouseNode
    let data: HouseSnapshot

    private func bind<T>(_ key: WritableKeyPath<HouseNode,T>) -> Binding<T> {
        Binding(get: { (model.layout.nodes.first { $0.id == node.id } ?? node)[keyPath:key] }, set: { value in
            guard let index = model.layout.nodes.firstIndex(where:{ $0.id == node.id }) else { return }
            model.layout.nodes[index][keyPath:key] = value
            if !model.layout.nodes[index].balancing { model.layout.nodes[index].scope = "" }
            model.dirty = true
            model.message = ""
        })
    }

    private func building(_ key: WritableKeyPath<HouseLayout,String>) -> Binding<String> {
        Binding(get:{ model.layout[keyPath:key] }, set:{ model.layout[keyPath:key]=$0; model.dirty=true; model.message="" })
    }

    private var sources: [String:String] {
        if ["solar","grid","battery"].contains(node.kind) { return [node.kind:caption(node.kind)] }
        var values = data.labels
        if node.kind == "charger" {
            values["ev"]="HomeWizard EV"
            values["charger"]=data.charger ?? caption("charger")
        }
        return values
    }

    private func meter(_ name: String, _ key: WritableKeyPath<HouseNode,String>) -> some View {
        let source = node[keyPath:key]
        return Picker(name,selection:bind(key)) {
            if key == \.witness || ["heat","load"].contains(node.kind) {
                Text(caption("none")).tag("")
            } else if source.isEmpty {
                Text(goalText("Kies een meetbron", "Choose a meter")).tag("")
            }
            ForEach(sources.keys.sorted(),id:\.self) { k in Text(sources[k] ?? k).tag(k) }
            if !source.isEmpty && sources[source] == nil { Text(caption("missing")).tag(source) }
        }
    }

    var body: some View {
        if node.kind == "charger" && model.balance {
            limits
        } else {
            connection
            if node.kind == "meter" || node.kind == "grid" { phaseLimits }
            if node.kind == "heat" { heating }
            Section {
                meter(goalText("Meten via","Metered by"),\.source)
                LabeledContent(goalText("Meting","Reading"),value:powerText(data.power[node.source]))
                if node.kind == "load" && node.source.isEmpty {
                    Text(goalText("Dit apparaat telt mee in het overige verbruik.", "This appliance stays in other usage.")).font(.footnote)
                }
                if node.kind == "charger" {
                    meter(goalText("Controlemeting","Cross-check"),\.witness)
                    if !node.witness.isEmpty { Text(powerText(data.power[node.witness])) }
                    Text(goalText("Alleen de hoofdmeting telt mee.","Only the primary reading counts.")).font(.footnote)
                }
            }
            if node.id != "grid" && !model.layout.nodes.contains(where: { $0.parent == node.id }) {
                Section {
                    Button(goalText("Uit indeling verwijderen","Remove from layout"), role:.destructive) {
                        model.layout.nodes.removeAll { $0.id == node.id }
                        model.dirty = true
                        model.message = ""
                        model.select("grid")
                    }
                }
            }
        }
    }

    private var connection: some View {
        Section {
            TextField(goalText("Naam","Name"),text:bind(\.name))
            TextField(goalText("Locatie","Location"),text:bind(\.location))
            if node.kind != "grid" {
                Picker(goalText("Aangesloten achter","Connected behind"),selection:Binding(
                    get:{ node.parent }, set:{ model.layout.move(node,to:$0);model.dirty=true;model.message="" })) {
                    ForEach(model.layout.parents(node)) { p in Text(p.title).tag(p.id) }
                }
            }
            Picker(goalText("Fasen","Phases"),selection:bind(\.phase)) {
                ForEach(["unknown","L1","L2","L3","L123"],id:\.self) { k in Text(caption(k)).tag(k) }
            }
        }
    }

    private var phaseLimits: some View {
        Section {
            DisclosureGroup(goalText("Bekende grenzen per fase","Known limits per phase")) {
                Text(goalText("Bevestigde grenzen tellen mee voor het laadadvies. Laat onbekende grenzen leeg.","Confirmed limits affect charging advice. Leave unknown limits blank.")).font(.footnote)
                ForEach(["L1","L2","L3"], id: \.self) { phase in
                    LabeledContent(phase + " (W)") {
                        TextField(caption("unknown"), text: Binding(get: {
                            node.limits[phase].map(String.init) ?? ""
                        }, set: { value in
                            let binding = bind(\.limits)
                            var next = binding.wrappedValue
                            if value.isEmpty { next[phase] = nil }
                            else if let w = Int(value), (1...1000000).contains(w) { next[phase] = w }
                            else { return }
                            binding.wrappedValue = next
                        })).multilineTextAlignment(.trailing).keyboardType(.numberPad)
                    }
                }
            }
        }
    }

    private var limits: some View {
        Section {
            Toggle(goalText("Dynamische load balancing","Dynamic load balancing"),isOn:bind(\.balancing))
                .accessibilityIdentifier("house.balance")
            if node.balancing {
                Picker(goalText("Bewaakt","Monitors"),selection:bind(\.scope)) {
                    Text(caption("unknown")).tag("")
                    ForEach(model.layout.ancestors(node)) { p in Text(p.title).tag(p.id) }
                }
            }
            Toggle(goalText("Groep laadpalen","Charger group"),isOn:bind(\.group))
            Toggle(goalText("Externe beheerder","External operator"),isOn:bind(\.external))
            DisclosureGroup(goalText("Bekijk een laadvoorbeeld","View a charging example")) {
                Text(goalText("Voorbeeld op L1 met een grens van 4 kW en 0,4 kW voor het huis. Dit blijft over voor de auto.",
                              "Example on L1 with a 4 kW limit and 0.4 kW home use. Remaining capacity for the car is shown below.")).font(.footnote)
                LabeledContent(goalText("Batterij in rust","Battery idle"), value:powerText(3600))
                ProgressView(value:0.9)
                LabeledContent(goalText("Batterij laadt met 2 kW","Battery charging at 2 kW"), value:powerText(1600))
                ProgressView(value:0.4)
            }
        } footer: {
            Text(goalText("Beschrijf wat de laadpaal al regelt. EMS verandert niets op de laadpaal.",
                          "Describe what your charger already controls. This does not change charger settings."))
        }
    }

    private var heating: some View {
        let choices = ["unknown","pump","hybrid","gas","district","electric","boiler","none"]
        return Section {
            Picker(caption("heat"),selection:building(\.heating)) {
                ForEach(choices,id:\.self) { k in Text(caption(k)).tag(k) }
            }
            Picker(goalText("Warm water","Hot water"),selection:building(\.water)) {
                ForEach(choices,id:\.self) { k in Text(caption(k)).tag(k) }
            }
            TextField(goalText("Comforturen","Comfort hours"),text:building(\.comfort))
        } footer: {
            Text(goalText("Zonder aparte meter blijft verwarming bij het huisverbruik. De thermostaat verandert niet.",
                          "Without a separate meter, heating stays in home use. Thermostat settings stay unchanged."))
        }
    }
}

private struct PeblarEditor: View {
    @Environment(DashboardStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    let home: HouseSnapshot
    let initialIP: String
    let refresh: () -> Void
    @State private var review: ChargerReview?
    @State private var balance = false
    @State private var ip = ""
    @State private var token = ""
    @State private var observe = false
    @State private var busy = false
    @State private var confirm = false
    @State private var failure: Int?
    private var demo: Bool { home.peblar?.source == "demo" }

    var body: some View {
        NavigationStack {
            DuoViewport(supportsColumns: false) { _ in
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        if let review {
                            ReviewCharger(review: review, balance: $balance,
                                          confirm: { submit(false, sameMeter: $0) },
                                          back: { self.review = nil; balance = false })
                        } else {
                            credentials
                        }
                    }
                    .textFieldStyle(.roundedBorder)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .padding().frame(maxWidth: 520).disabled(busy || demo)
                }.scrollDismissesKeyboard(.interactively)
            }
            .navigationTitle("Peblar Business").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(goalText("Sluiten","Close")) { dismiss() }.disabled(busy).accessibilityIdentifier("peblar.close")
                }
            }
            .interactiveDismissDisabled(busy)
            .onAppear { if ip.isEmpty { ip = initialIP.isEmpty ? home.peblar?.ip ?? "" : initialIP } }
            .onChange(of: ip) { failure = nil; observe = false }
            .onChange(of: token) { failure = nil; observe = false }
            .confirmationDialog(goalText("Stoppen met uitlezen? De laadinstellingen blijven gelijk.",
                                         "Stop monitoring? Charging settings stay unchanged."),
                                isPresented: $confirm, titleVisibility: .visible) {
                Button(goalText("Ontkoppelen","Disconnect"), role: .destructive) { submit(true) }
            }
        }
    }

    @ViewBuilder private var credentials: some View {
        Text(goalText("EMS leest via de lokale REST API. Je laadregeling, load balancing en Joulo blijven ongewijzigd.",
                      "EMS reads the local REST API. Charging, load balancing and Joulo stay unchanged."))
        TextField(goalText("Lokaal IP-adres", "Local IP address"), text: $ip)
            .keyboardType(.numbersAndPunctuation)
            .accessibilityIdentifier("peblar.ip")
        SecureField(goalText("REST API-token", "REST API token"), text: $token)
            .accessibilityIdentifier("peblar.token")
        Text(goalText("Gebruik een vertrouwd thuisnetwerk. De Peblar ontvangt het token via HTTP. Vul bij wijzigen opnieuw het token in.",
                      "Use a trusted home network. Peblar receives the token over HTTP. Re-enter it for any change."))
            .font(.footnote).foregroundStyle(.secondary)
        if let failure { Text(problem(failure)).font(.callout) }
        if failure == 412 {
            Toggle(goalText("Dit token kan ook schrijven. Ik geef EMS toestemming om het alleen voor uitlezen te gebruiken.",
                            "This token can also write. I allow EMS to use it for monitoring only."), isOn: $observe)
        }
        if busy { ProgressView() }
        Button(goalText("Instellingen ophalen", "Read settings")) { submit(false) }
            .buttonStyle(.borderedProminent)
            .disabled(ip.isEmpty || token.isEmpty || (failure == 412 && !observe))
        if home.peblar?.ip != nil {
            Button(goalText("Ontkoppelen", "Disconnect"), role: .destructive) { confirm = true }
        }
    }

    private func submit(_ disconnect: Bool, sameMeter: Bool = false) {
        guard !demo, !busy, let client = store.installationReadClient else { failure = 403; return }
        busy = true
        let revision = store.connectionRevision
        Task {
            defer { busy = false }
            do {
                let proposal = try await client.changePeblar(home: home, disconnect: disconnect,
                    ip: ip.trimmingCharacters(in: .whitespacesAndNewlines),
                    token: token.trimmingCharacters(in: .whitespacesAndNewlines), observe: observe,
                    inspect: !disconnect, review: review, balance: balance, sameMeter: sameMeter)
                guard revision == store.connectionRevision else { return }
                if let proposal { review = proposal; failure = nil; return }
                token = ""
                dismiss()
                refresh()
            } catch APIClientError.httpStatus(let status) { review = nil; balance = false; failure = status }
            catch { review = nil; balance = false; failure = 0 }
        }
    }

    private func problem(_ status: Int) -> String {
        switch status {
        case 409: goalText("Koppeling gewijzigd. Vernieuw Mijn huis.", "Connection changed. Refresh My home.")
        case 412: goalText("Kies ReadOnly op de Peblar of geef hieronder toestemming.", "Choose ReadOnly on the Peblar or consent below.")
        case 422: goalText("Vul een lokaal IPv4-adres en een token van 64 tekens in.", "Enter a local IPv4 address and a 64-character token.")
        case 502: goalText("Controleer het token en de REST API.", "Check the token and REST API.")
        case 424: goalText("De Peblar meldt een storing. Controleer de laadpaal.", "The Peblar reports a fault. Check the charger.")
        case 0, 500, 503: goalText("Verbinding met EMS mislukt. Vernieuw Mijn huis.", "Could not connect to EMS. Refresh My home.")
        case 504: goalText("Peblar onbereikbaar. Controleer het IP-adres.", "Peblar unreachable. Check the IP address.")
        default: goalText("Controleer je lokale beheerderslogin en vernieuw Mijn huis.", "Check your local admin login and refresh My home.")
        }
    }
}

private struct AddChoice: Identifiable {
    let kind: String
    var ip: String = ""
    var id: String { kind + ip }
}

private struct AddOptions: View {
    @Environment(DashboardStore.self) private var store
    let home: HouseSnapshot
    let model: HouseEditor
    @Binding var device: AddChoice?
    @State private var found: [HomeDiscovery.Device]?
    @State private var busy = false

    private var hasBattery: Bool { model.layout.nodes.contains { $0.kind == "battery" } }
    private var local: Bool { home.peblar?.source == "local" || store.demoSessionActive }

    var body: some View {
        Section {
            if !store.demoSessionActive {
                Button(goalText("Zoek op je netwerk", "Search your network")) {
                    guard let client = store.installationReadClient else { return }
                    busy = true
                    Task {
                        defer { busy = false }
                        found = (try? await client.discoverHome(home))?.devices ?? []
                    }
                }.disabled(busy || model.dirty)
                if busy { ProgressView() }
                if let found {
                    if found.isEmpty {
                        Text(goalText("Geen resultaten. Kies een categorie.", "No results. Choose a category."))
                    }
                    ForEach(found.indices, id: \.self) { i in
                        let d = found[i]
                        if d.needsLocalApi == true {
                            Text(d.brand + " · " + d.ip + goalText(" · Zet de lokale API aan in HomeWizard.", " · Enable Local API in HomeWizard."))
                        } else if d.kind == "kwh" || d.kind == "battery" || (d.kind == "charger" && local) {
                            Button(d.brand + " · " + d.ip) {
                                device = AddChoice(kind: d.kind == "kwh" ? "meter" : d.kind, ip: d.ip)
                            }.disabled(model.dirty)
                        } else {
                            Text(d.brand + " · " + d.ip + " " + d.detail)
                        }
                    }
                }
            }
            PlugSection(compact: true, adding: true).disabled(model.dirty)
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 8)], spacing: 8) {
                ForEach(kinds, id: \.self) { k in
                    category(k)
                }
            }
            .buttonStyle(.plain)
            .listRowInsets(EdgeInsets(top: 6, leading: 6, bottom: 6, trailing: 6))
        } header: {
            Text(goalText("Wat wil je toevoegen?", "What would you like to add?"))
        } footer: {
            if model.dirty {
                Text(goalText("Bewaar eerst je indeling als concept.", "Save your layout as a draft first."))
            }
        }
        Section(goalText("Alleen in de indeling", "Layout only")) {
            ForEach(["charger", "meter", "battery"], id: \.self) { kind in
                if (kind != "battery" || !hasBattery) &&
                    (kind != "charger" || !model.layout.nodes.contains { $0.kind == "charger" }) {
                    Button(caption(kind)) { model.add(kind) }
                }
            }
        }
    }

    private func category(_ k: String) -> some View {
        Button {
            if k == "charger" && local || k == "battery" || k == "meter" && !store.demoSessionActive {
                device = AddChoice(kind: k)
            } else { model.add(k) }
        } label: {
            HStack(spacing: 8) {
                Image(systemName: HouseNode(kind: k, parent: "grid").icon)
                    .foregroundStyle(.tint).frame(width: 24)
                VStack(alignment: .leading, spacing: 3) {
                    Text(caption(k)).font(.subheadline.weight(.semibold))
                    if !hint(k).isEmpty {
                        Text(hint(k)).font(.caption).foregroundStyle(.secondary)
                    }
                }
                .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, 8).padding(.vertical, 6)
            .frame(maxWidth: .infinity, minHeight: 62, alignment: .leading)
            .background(.tint.opacity(0.08), in: RoundedRectangle(cornerRadius: 14))
            .contentShape(Rectangle())
        }
        .disabled(model.dirty && ["charger","meter","battery"].contains(k))
        .accessibilityIdentifier(k == "charger" ? "house.peblar" : "house.add." + k)
    }

    private func hint(_ k: String) -> String {
        switch k {
        case "charger": local ? "Peblar Business" : ""
        case "battery": "Indevolt"
        case "meter": "HomeWizard kWh"
        default: ""
        }
    }
}

private struct ReviewCharger: View {
    let review: ChargerReview
    @Binding var balance: Bool
    let confirm: (Bool) -> Void
    let back: () -> Void
    @State private var different = false

    var body: some View {
        Button(action: back) { Label(goalText("Terug","Back"), systemImage: "chevron.left") }
        Label(goalText("Instellingen opgehaald", "Settings retrieved"), systemImage: "checkmark.circle")
            .font(.headline)
        LabeledContent(goalText("Fasen","Phases"), value: String(review.phases))
        LabeledContent(goalText("Limiet nu","Limit now"), value: (Double(review.limitMa)/1000).formatted() + " A")
        LabeledContent(goalText("Laden nu","Charging now"), value: String(review.powerW) + " W")
        Divider()
        Text(goalText("Al bekend in Mijn huis", "Already in My home")).font(.headline)
        LabeledContent(goalText("Hoofdaansluiting","Grid connection"), value: homeFuseLabel(review.fuse))
        LabeledContent(goalText("Laadgroep","Charger circuit"), value: review.circuitA.map { $0.formatted() + " A" } ?? "—")
        if review.balance {
            LabeledContent("Load balancing", value: review.scope == "grid" ? "P1" : goalText("Actief", "Enabled"))
        } else {
            Toggle(goalText("Load balancing via P1", "Load balancing via P1"), isOn: $balance)
        }
        Text(goalText("Alleen uitlezen. EMS vult de fasen in het concept aan waar mogelijk. De zekering, Tibber en Joulo blijven gelijk.",
                      "Monitoring only. EMS fills in missing phases in the draft where possible. Fuse, Tibber and Joulo stay unchanged."))
            .font(.footnote)
        if let conflict = review.conflict {
            Text(conflict == "phase" ? goalText("Controleer de fasen van je aansluiting.", "Check the phases of your connection.")
                : goalText("Controleer je indeling op dubbele laadpalen.", "Check your layout for duplicate chargers."))
        } else {
            if review.ev {
                Text(goalText("Meet HomeWizard EV deze laadpaal?", "Does HomeWizard EV measure this charger?")).bold()
                Text(review.primary == "ev"
                     ? goalText("Alleen HomeWizard telt mee. Peblar dient als controle.", "Only HomeWizard counts. Peblar is a cross-check.")
                     : goalText("Alleen Peblar telt mee. HomeWizard dient als controle.", "Only Peblar counts. HomeWizard is a cross-check."))
            }
            if different {
                Text(goalText("Niet gekoppeld. Controleer de EV-meter in Setup. EMS ondersteunt hier één laadpaal.",
                              "Not linked. Check the EV meter in Setup. EMS supports one charger here."))
            } else if review.ev {
                Button(goalText("Ja, koppelen","Yes, connect")) { confirm(true) }.buttonStyle(.borderedProminent)
                Button(goalText("Nee, dit is een andere laadpaal","No, this is another charger")) { different = true }
            } else {
                Button(goalText("Koppelen","Connect")) { confirm(false) }.buttonStyle(.borderedProminent)
            }
        }
    }
}

private struct EquipmentEditor: View {
    @Environment(DashboardStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    let home: HouseSnapshot
    let choice: AddChoice
    let session: InstallationSession
    let refresh: () -> Void
    @State private var battery: BatteryReview?
    @State private var meter: MeterReview?
    @State private var ip = ""
    @State private var name = ""
    @State private var parent = "grid"
    @State private var busy = false
    @State private var error = ""
    private var isBattery: Bool { choice.kind == "battery" }

    var body: some View {
        NavigationStack {
            DuoViewport(supportsColumns: false) { _ in
                Form {
                    if isBattery {
                        if store.demoSessionActive {
                            Text(goalText("Voorbeeldwoning", "Demo home"))
                            BatteryDetails(review: .demo, session: session, configured: false)
                        } else {
                            Section("Indevolt") {
                                TextField(goalText("Andere torens · IP-adressen, gescheiden door komma’s",
                                                   "Other towers · comma-separated IP addresses"), text: $ip)
                                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                                    .onChange(of: ip) { battery = nil }
                                Button(goalText("Torens uitlezen", "Read towers")) { Task { await read() } }
                            }
                            if let battery { BatteryDetails(review: battery, session: session, configured: ip.isEmpty) }
                        }
                    } else { meterSection }
                    if busy { ProgressView() }
                    if !error.isEmpty { Text(error) }
                    if !store.demoSessionActive, let client = store.installationReadClient,
                       let url = installationWebLink(client.baseURL, fragment: "setup") {
                        Link(isBattery ? goalText("Torens koppelen via Setup","Connect towers in Setup")
                            : goalText("P1 koppelen via Setup","Connect P1 in Setup"), destination: url)
                    }
                }.disabled(busy)
            }
            .navigationTitle(caption(choice.kind)).navigationBarTitleDisplayMode(.inline)
            .toolbar { Button(goalText("Sluiten","Close")) { dismiss() }.disabled(busy) }
            .interactiveDismissDisabled(busy)
            .task {
                ip = choice.ip
                if isBattery && !store.demoSessionActive { await read() }
            }
        }
    }

    @ViewBuilder private var meterSection: some View {
        Section("HomeWizard kWh") {
            TextField(goalText("Lokaal IP-adres","Local IP address"), text: $ip)
                .keyboardType(.numbersAndPunctuation).onChange(of: ip) { meter = nil }
            if let meter {
                LabeledContent(meter.model, value: String(meter.watts) + " W")
                TextField(goalText("Naam","Name"), text: $name)
                Picker(goalText("Aangesloten achter","Connected behind"), selection: $parent) {
                    ForEach(home.layout.nodes.filter { ["grid","meter"].contains($0.kind) }) { n in
                        Text(n.title).tag(n.id)
                    }
                }
            }
            Button(meter == nil ? goalText("Meter uitlezen","Read meter") : goalText("Aan concept toevoegen","Add to draft")) {
                Task { await read() }
            }.disabled(ip.isEmpty)
        }
    }

    private func read() async {
        guard !busy, let client = store.installationReadClient else { return }
        let revision = store.connectionRevision
        busy = true
        error = ""
        defer { busy = false }
        do {
            if isBattery {
                let addresses = ip.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
                let result = try await client.reviewBattery(home, addresses: ip.isEmpty ? nil : addresses)
                guard revision == store.connectionRevision, !Task.isCancelled else { return }
                battery = result
                return
            }
            let result = try await client.checkMeter(home, ip: ip, review: meter, name: name, parent: parent)
            guard revision == store.connectionRevision else { return }
            if let result { meter = result } else { dismiss(); refresh() }
        } catch {
            meter = nil
            self.error = isBattery ? goalText("Controleer de torens in Setup.", "Check towers in Setup.")
                : goalText("Controleer het adres, de lokale API en eerdere koppelingen.", "Check the address, local API and previous connections.")
        }
    }
}

private struct BatteryDetails: View {
    let review: BatteryReview
    let session: InstallationSession
    let configured: Bool
    @State private var usable = false
    @State private var filled = false

    private func towerName(_ role: String?) -> String {
        switch role {
        case "master": goalText("Hoofdtoren", "Main tower")
        case "slave": goalText("Extra toren", "Additional tower")
        case "none": goalText("Zelfstandig", "Standalone")
        default: "—"
        }
    }

    private func value(_ number: Double?, _ unit: String) -> String {
        number.map { $0.formatted() + " " + unit } ?? "—"
    }

    var body: some View {
        Section("Indevolt") {
            ForEach(review.towers.indices, id: \.self) { i in
                let t = review.towers[i]
                NavigationLink {
                    TowerDetails(tower: t, title: towerName(t.role))
                } label: {
                    VStack(alignment: .leading) {
                        Text(t.ip + " · " + towerName(t.role)).accessibilityIdentifier("house.tower")
                        Text(value(t.capacityKwh,"kWh") + " · " + value(t.socPct,"%")).font(.caption)
                    }
                }
            }
        }
        Section(goalText("Nu in EMS","Currently in EMS")) {
            LabeledContent(goalText("Bruikbaar","Usable"), value: value(review.ems.usableKwh,"kWh"))
            LabeledContent(goalText("Laden","Charge"), value: value(review.ems.maxChargeW,"W"))
            LabeledContent(goalText("Ontladen","Discharge"), value: value(review.ems.maxDischargeW,"W"))
            LabeledContent("Reserve", value: value(review.ems.minReserveSoc,"%"))
            if let total = review.totalKwh {
                LabeledContent(goalText("Nominale capaciteit","Rated capacity"), value: value(total,"kWh"))
                Text(goalText("Alleen overnemen als alles bruikbaar is. Controleer en bewaar bij Thuisaccu. Vermogen en reserve blijven gelijk.",
                              "Only use if fully usable. Review and save under Home battery. Limits and reserve stay unchanged.")).font(.footnote)
                if configured && total != review.ems.usableKwh {
                    Toggle(goalText("Alle torens gecontroleerd en de volledige capaciteit is bruikbaar.",
                                    "All towers checked and the full capacity is usable."), isOn: $usable)
                    Button(goalText("Capaciteit invullen","Fill in capacity")) {
                        session.data?.edit(.capacity, text: String(total), winter: false)
                        filled = true
                    }.disabled(!usable || session.data?.canEdit(.capacity, winter: false) != true || session.data?.dirty(.battery) == true)
                    if filled {
                        NavigationLink(goalText("Controleren","Review")) {
                            InstallationView(page: .battery, session: session, split: false, navigate: { _ in })
                        }
                    }
                }
            } else {
                Text(goalText("Geen betrouwbaar totaal. Controleer de verbinding en rol van elke toren.",
                              "No reliable total. Check each tower’s connection and role."))
            }
        }
    }
}

/// Keep the selected tower and its limits together even on a short tabletop pane.
private struct TowerDetails: View {
    let tower: BatteryReview.Tower
    let title: String

    private func reading(_ name: String, _ amount: Double?, _ unit: String) -> some View {
        LabeledContent(name, value: amount.map { $0.formatted() + " " + unit } ?? "—")
            .frame(minHeight: 36)
    }

    var body: some View {
        DuoViewport(supportsColumns: false) { _ in
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    reading(goalText("AC-laadlimiet","AC charge limit"), tower.acLimitW, "W")
                        .accessibilityIdentifier("tower.acLimit")
                    reading(goalText("Maximaal laden","Maximum charge"), tower.chargeW, "W")
                    reading(goalText("Nominaal uitgangsvermogen","Rated output"), tower.outputW, "W")
                    Divider()
                    reading(goalText("Nominale capaciteit","Rated capacity"), tower.capacityKwh, "kWh")
                    reading(goalText("Laadniveau","Battery level"), tower.socPct, "%")
                    reading(goalText("Back-upreserve","Backup reserve"), tower.backupSoc, "%")
                    LabeledContent(goalText("Meter verbonden","Meter connected"), value: tower.meterConnected.map {
                        $0 ? goalText("Ja","Yes") : goalText("Nee","No")
                    } ?? "—")
                }.padding().frame(maxWidth: 520)
            }
        }
        .navigationTitle(title + " · " + tower.ip)
        .navigationBarTitleDisplayMode(.inline)
    }
}

// Progress belongs to the editor so a fold or a switch to an equipment sheet
// cannot reset a pending selection. Only the step and device types leave it.
private struct HomeSetupSteps: View {
    @Environment(DashboardStore.self) private var store
    let home: HouseSnapshot
    let model: HouseEditor
    @Binding var device: AddChoice?
    let fuse: String
    let refresh: () -> Void
    let review: () -> Void

    private var kinds: [String] { ["p1","kwh","battery","charger"] }
    private var steps: [String] { ["choose","find","verify","review","complete"] }
    private var index: Int { steps.firstIndex(of:model.guide.step) ?? 0 }
    private var title: String {
        switch index {
        case 0: goalText("Wat heb je in huis?","What’s in your home?")
        case 1: goalText("Apparaten verbinden","Connect devices")
        case 2: goalText("Controleer de metingen","Check readings")
        default: goalText("Klopt je indeling?","Check your layout")
        }
    }
    private func name(_ kind:String) -> String {
        switch kind {
        case "p1": "HomeWizard P1"
        case "kwh": "HomeWizard kWh"
        case "battery": caption("battery") + " · Indevolt"
        default: caption("charger") + " · Peblar Business"
        }
    }

    var body: some View {
        VStack(alignment:.leading,spacing:12) {
            if !model.guiding {
                Button {
                    if index == 4 { model.guide.step = "choose" }
                    model.guiding = true
                } label: {
                    Label(model.guide.revision > 0 && index < 4 ?
                          goalText("Installatie hervatten","Resume installation") :
                          goalText("Begeleid instellen","Guided setup"),systemImage:"list.bullet.clipboard")
                        .frame(maxWidth:.infinity,alignment:.leading).frame(minHeight:44)
                }.accessibilityIdentifier("house.guide")
            } else if index == 4 {
                Text(goalText("Bekijk je metingen op Vandaag bij Wegwijs of Eerste week.","View your readings on Today under Guide or First week."))
                Button(goalText("Sluiten","Close")) { model.guiding = false }
            } else {
                HStack {
                    Text(goalText("Stap ","Step ") + "\(index+1)/4").font(.caption)
                    Spacer()
                    Button(goalText("Bewaar voor later","Save for later")) { advance(index, pause:true) }
                        .frame(minHeight:44)
                }
                ProgressView(value:Double(index+1),total:4)
                Text(title).font(.headline)
                switch index {
                case 0: choices
                case 1: discovery
                default: readings
                }
                if model.guide.kinds.contains("charger") {
                    Text(goalText("Gebruik je Tibber? Tibber blijft laden. Vermogensbewaking en Joulo blijven gelijk.",
                                  "Using Tibber? It keeps managing charging. Load balancing and Joulo stay unchanged."))
                        .font(.footnote).foregroundStyle(.secondary)
                }
                if !model.guideError.isEmpty {
                    Text(model.guideError).font(.callout)
                    if index == 1, let client = store.installationReadClient,
                       let url = installationWebLink(client.baseURL,fragment:"manage/settings/house") {
                        Link(goalText("Zoeken als beheerder in de browser ↗","Search as admin in the browser ↗"),destination:url)
                            .frame(minHeight:44)
                    } else {
                        Button(goalText("Vernieuwen","Refresh"),action:refresh)
                    }
                }
                HStack {
                    if index > 0 { Button(goalText("Terug","Back")) { advance(index-1) }.frame(minHeight:44) }
                    Spacer()
                    Button(index == 3 ? goalText("Naar mijn eerste week","Start my first week") :
                            goalText("Verder","Continue")) { advance(index+1) }
                        .buttonStyle(.borderedProminent).accessibilityIdentifier("house.continue")
                }
            }
        }.padding(12).background(.tint.opacity(0.06),in:RoundedRectangle(cornerRadius:16))
    }

    private var choices: some View {
        VStack(alignment:.leading) {
            Text(goalText("Begin bij je netmeter. Andere apparaten zijn optioneel. Je huidige koppelingen blijven bestaan.",
                          "Start with P1. Other devices are optional. Existing links stay in place.")).font(.subheadline)
            ForEach(kinds,id:\.self) { kind in
                Toggle(name(kind),isOn:Binding(get:{model.guide.kinds.contains(kind)},set:{ enabled in
                    model.guide.kinds.removeAll { $0 == kind }
                    if enabled { model.guide.kinds.append(kind) }
                    model.results = nil
                })).disabled(kind == "p1").frame(minHeight:44)
            }
        }
    }

    @ViewBuilder private func connection(_ kind:String, address:String = "") -> some View {
        if kind == "p1" {
            if let client = store.installationReadClient,
               let url = installationWebLink(client.baseURL,fragment:"setup") {
                Link("HomeWizard P1 · Setup ↗",destination:url).frame(minHeight:44)
            } else { Text(name(kind)) }
        } else {
            Button(name(kind) + (address.isEmpty ? "" : " · " + address)) {
                device = AddChoice(kind:kind == "kwh" ? "meter" : kind,ip:address)
            }.frame(minHeight:44)
        }
    }

    private var discovery: some View {
        VStack(alignment:.leading,spacing:8) {
            Text(goalText("Zoeken in je thuisnetwerk verandert niets. Kies daarna per apparaat wat je wilt koppelen.",
                          "Searching the home network makes no changes. Choose what to connect.")).font(.subheadline)
            if !store.demoSessionActive {
                Button(goalText("Zoek apparaten","Find devices")) { search() }.buttonStyle(.bordered)
            }
            if let results = model.results {
                ForEach(results.indices,id:\.self) { i in
                    let d = results[i]
                    if d.needsLocalApi == true {
                        Text(d.ip + goalText(" · Zet de lokale API aan in HomeWizard."," · Enable Local API in HomeWizard."))
                    } else { connection(d.kind,address:d.ip) }
                }
                ForEach(model.guide.kinds.filter { kind in !results.contains { $0.kind == kind } },id:\.self) { kind in
                    Text(name(kind)+goalText(" · Niet gevonden"," · Not found")).font(.footnote)
                }
            }
            Button(goalText("Handmatig toevoegen","Add manually")) {
                model.adding = true
                model.deep = true
            }.frame(minHeight:44)
        }
    }

    private var readings: some View {
        VStack(alignment:.leading,spacing:8) {
            if index == 2 {
                Text(goalText("Open een apparaat om de uitgelezen instellingen te controleren.",
                              "Open a device to review its readings.")).font(.subheadline)
                ForEach(model.guide.kinds,id:\.self) { kind in
                    let type = kind == "p1" ? "grid" : kind == "kwh" ? "meter" : kind
                    let nodes = model.layout.nodes.filter { $0.kind == type }
                    if nodes.isEmpty {
                        connection(kind)
                    } else {
                        ForEach(nodes, id: \.id) { node in
                            Button { model.select(node.id) } label: {
                                HStack {
                                    Text(node.title)
                                    Spacer()
                                    if let power = home.power[node.source] {
                                        Text(power.formatted() + " W")
                                    } else {
                                        Text(goalText("Geen meting","No reading"))
                                    }
                                    Image(systemName:"chevron.right")
                                }.frame(minHeight:44)
                            }
                        }
                    }
                }
                if let at = home.at.flatMap(ISOTimestamp.parse) {
                    Text(at.formatted(date:.abbreviated,time:.shortened)).font(.caption)
                }
                Button(goalText("Hoofdaansluiting","Grid connection") + " · " + fuse) { model.select("grid") }
                Text(goalText("Controleer de hoofdzekering bij je netbeheerder.","Check your main fuse with the grid operator.")).font(.footnote)
            } else {
                Text(goalText("Controleer de indeling hieronder. Afronden activeert geen indeling of bediening.",
                              "Review the layout below. Finishing does not activate a layout or control."))
                Button(goalText("Controleer indeling","Check layout"),action:review)
            }
            Button(goalText("Metingen vernieuwen","Refresh readings"),action:refresh).frame(minHeight:44)
        }
    }

    private func search() {
        guard let client = store.installationReadClient,!model.busy else { return }
        model.busy = true
        model.guideError = ""
        model.results = nil
        let revision = store.connectionRevision
        Task {
            defer { if revision == model.revision { model.busy = false } }
            do {
                let found = try await client.discoverHome(home)
                guard revision == store.connectionRevision else { return }
                model.results = found.devices.filter { model.guide.kinds.contains($0.kind) }
            } catch {
                if revision == store.connectionRevision {
                    model.guideError = goalText("Zoeken mislukt. Meld je thuis aan als beheerder of voeg handmatig toe.",
                                                "Search failed. Sign in at home as admin or add manually.")
                }
            }
        }
    }

    private func advance(_ next:Int,pause:Bool = false) {
        guard !model.busy,steps.indices.contains(next) else { return }
        var update = model.guide
        update.step = steps[next]
        if store.demoSessionActive {
            update.revision += 1
            model.guide = update
            model.guiding = !pause
            return
        }
        guard let client = store.installationReadClient else { return }
        let revision = store.connectionRevision
        model.busy = true
        model.guideError = ""
        Task {
            defer { if revision == model.revision { model.busy = false } }
            do {
                let result = try await client.saveJourney(home,progress:update)
                guard revision == store.connectionRevision else { return }
                model.guide = result
                model.guiding = !pause
                if next == 4 { await store.refresh() }
            } catch {
                guard revision == store.connectionRevision else { return }
                if case APIClientError.httpStatus(409) = error {
                    model.guideError = goalText("Er is nieuwere voortgang. Vernieuw om die te openen.",
                                                "Newer progress is available. Refresh to open it.")
                } else if case APIClientError.httpStatus(424) = error {
                    model.guideError = goalText("Geen recente live netmeting. Controleer je P1-meter.",
                                                "No recent live reading. Check your P1 meter.")
                } else {
                    model.guideError = goalText("Niet bewaard. Vernieuw de gegevens en probeer opnieuw.",
                                                "Not saved. Refresh and retry.")
                }
            }
        }
    }
}
