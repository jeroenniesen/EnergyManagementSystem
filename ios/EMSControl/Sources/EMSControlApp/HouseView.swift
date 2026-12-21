import SwiftUI
import EMSControlCore

private let kinds = ["meter","charger","heat","battery","solar","load"]
private func caption(_ key: String) -> String {
    switch key {
    case "grid": goalText("P1-hoofdmeter", "P1 grid meter")
    case "meter": goalText("Tussenmeter", "Submeter")
    case "charger": goalText("Laadpaal", "Charger")
    case "heat": goalText("Verwarming", "Heating")
    case "battery": goalText("Thuisbatterij", "Home battery")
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
    var reviewing = false
    var dirty = false
    var busy = false
    var message = ""
    var revision = -1
    var demo: HouseSnapshot = .demo

    func select(_ id: String) {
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
            if action == .activate && session.data?.dirty(.meters) == true {
                message = goalText("Bewaar eerst de wijzigingen bij Energiemeters.", "Save Energy meters changes first.")
                return
            }
        } else if current != revision {
            snapshot = nil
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
                    session.data?.accept(["house.charger_load_balancing":.bool(car.balancing && car.scope == "grid")], for: .meters)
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
    @State private var pairing = false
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
        .sheet(isPresented: $pairing) {
            if let data = model.snapshot, model.revision == store.connectionRevision {
                PeblarEditor(home: data) { run(nil) }
            }
        }
        .task(id: store.connectionRevision) {
            pairing = false
            await model.update(store, session)
        }
    }

    private func run(_ action: HouseAction?) {
        Task { await model.update(store, session, action) }
    }

    @ViewBuilder private func peblarLink(_ config: HouseSnapshot.Peblar) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            if config.source == "environment" {
                Text(goalText("Laadpaal beheerd via de EMS-server.", "Charger managed by the EMS server."))
            } else if editable {
                Button { pairing = true } label: {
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
                        Image(uiImage: image).resizable().scaledToFit().frame(maxWidth:175,maxHeight:116)
                            .accessibilityHidden(true)
                    }
                }.padding().background(accent.opacity(0.09), in: RoundedRectangle(cornerRadius:18))
                if let client = store.installationReadClient, client.usesDeviceAuthentication,
                   let url = installationWebLink(client.baseURL, fragment: "manage/settings/house") {
                    Link(destination: url) {
                        Label(goalText("Laadpaal koppelen als beheerder", "Connect charger as admin"),
                              systemImage: "arrow.up.right.square").frame(minHeight: 44)
                    }
                } else if let config = data.peblar {
                    peblarLink(config)
                }
                ForEach(model.layout.ordered) { node in
                    treeRow(node, data)
                }
                if editable && model.layout.nodes.count < 48 {
                    Menu {
                        ForEach(kinds,id:\.self) { kind in
                            Button(caption(kind)) { model.add(kind) }
                        }
                    } label: {
                        Label(goalText("Meter of apparaat toevoegen","Add meter or device"),systemImage:"plus")
                            .frame(minHeight:44)
                    }.accessibilityIdentifier("house.add")
                }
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
                Button { model.deep = false } label: {
                    Label(goalText("Mijn huis","My home"),systemImage:"chevron.left")
                }.accessibilityIdentifier("house.back")
            }
            if model.reviewing {
                review(data)
            } else if let node = model.layout.nodes.first(where:{ $0.id == model.selected }) {
                Section {
                    if node.kind == "grid" {
                        gridConnection(data)
                    } else {
                        Label(node.title,systemImage:node.icon).font(.headline)
                    }
                    if node.kind == "charger" {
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
    let refresh: () -> Void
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
                        Button(goalText("Testen en koppelen", "Test and connect")) { submit(false) }
                            .buttonStyle(.borderedProminent)
                            .disabled(ip.isEmpty || token.isEmpty || (failure == 412 && !observe))
                        if home.peblar?.ip != nil {
                            Button(goalText("Ontkoppelen", "Disconnect"), role: .destructive) { confirm = true }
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
                    Button(goalText("Sluiten","Close")) { dismiss() }.disabled(busy)
                }
            }
            .interactiveDismissDisabled(busy)
            .onAppear { ip = home.peblar?.ip ?? "" }
            .onChange(of: ip) { failure = nil; observe = false }
            .onChange(of: token) { failure = nil; observe = false }
            .confirmationDialog(goalText("Stoppen met uitlezen? De laadinstellingen blijven gelijk.",
                                         "Stop monitoring? Charging settings stay unchanged."),
                                isPresented: $confirm, titleVisibility: .visible) {
                Button(goalText("Ontkoppelen","Disconnect"), role: .destructive) { submit(true) }
            }
        }
    }

    private func submit(_ disconnect: Bool) {
        guard !demo, !busy, let client = store.installationReadClient else { failure = 403; return }
        busy = true
        let revision = store.connectionRevision
        Task {
            defer { busy = false }
            do {
                try await client.changePeblar(home: home, disconnect: disconnect,
                    ip: ip.trimmingCharacters(in: .whitespacesAndNewlines),
                    token: token.trimmingCharacters(in: .whitespacesAndNewlines), observe: observe)
                guard revision == store.connectionRevision else { return }
                token = ""
                dismiss()
                refresh()
            } catch APIClientError.httpStatus(let status) { failure = status }
            catch { failure = 0 }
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
